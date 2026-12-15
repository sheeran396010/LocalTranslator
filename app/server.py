# -*- coding: utf-8 -*-
"""推理服务管理：需要时自动拉起 llama-server，退出时收拾干净。

端口策略：
  1. 首选 8080；只有 /health 正常且 /props 的模型与当前翻译模型一致时才复用
  2. 否则 8080 空闲就用 8080
  3. 8080 被别的程序占用时，自动往 8081、8082… 顺延（最多试 20 个）
  4. 全被占用则返回首选端口，并在 ensure() 里给出明确的失败原因
  5. 语音服务使用 8182 起的独立区间，不和翻译服务端口重叠
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from contextlib import nullcontext
from pathlib import Path

import paths
import translate

CREATE_NO_WINDOW = 0x08000000
PORT_TRIES = 20


class ServerHandle:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.owned = False  # True 表示由我们启动，退出时需要关掉
        # 同一句柄的启动请求必须串行：主窗口启动与语音页启动可能同时发生
        self.lock = threading.RLock()

    def stop(self) -> None:
        with self.lock:
            proc, owned = self.proc, self.owned
            self.proc = None
            self.owned = False
            if owned and proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)          # 等进程真正退出，显存/内存才释放
                except Exception:  # noqa: BLE001
                    try:
                        proc.kill()
                        proc.wait(timeout=2)
                    except Exception:  # noqa: BLE001
                        pass


def _port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """端口是否已被占用。

    不用 SO_REUSEADDR：Windows 上带这个选项可以绑到已占用的端口，起不到探测作用。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return True
        return False


def llama_props(base: str, timeout: float = 1.0) -> dict | None:
    """读取 llama-server 的 /props；不可用或格式不符时返回 None。"""
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/props", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def model_matches(props: dict | None, expected: Path) -> bool:
    """用 /props 的 model_path（或 model 字段）核对模型文件名。"""
    if not props:
        return False
    raw = props.get("model_path") or props.get("model")
    if not raw:
        return False
    try:
        return Path(str(raw)).name == expected.name
    except Exception:  # noqa: BLE001
        return False


def is_translation_service(base: str, timeout: float = 1.0) -> bool:
    """端口上是否是本应用当前翻译模型的 llama-server。"""
    if not translate.health(base, timeout=timeout):
        return False
    expected = paths.find_model()
    if expected is None:
        return False
    return model_matches(llama_props(base, timeout=timeout), expected)


def resolve_port(preferred: int = paths.DEFAULT_PORT, tries: int = PORT_TRIES) -> tuple[int, str]:
    """选一个可用端口。返回 (port, 说明)。说明为空表示用的就是首选端口。"""
    base = f"http://127.0.0.1:{preferred}"
    if is_translation_service(base, timeout=1.5):
        return preferred, "已在运行"

    if not _port_in_use(preferred):
        return preferred, ""

    # 8080 被占：先看后面的端口上有没有上次遗留、还能响应的 llama-server 可以复用
    for port in range(preferred + 1, preferred + tries + 1):
        alt = f"http://127.0.0.1:{port}"
        if is_translation_service(alt, timeout=0.8):
            return port, f"端口 {preferred} 已被其它程序占用，沿用已在运行的 {port}"
        if not _port_in_use(port):
            return port, f"端口 {preferred} 已被其它程序占用，改用 {port}"
    return preferred, f"端口 {preferred}~{preferred + tries} 均被占用"


def ensure(
    base: str,
    port: int,
    timeout: float = 90.0,
    handle: ServerHandle | None = None,
    cancel=None,
) -> tuple[bool, str]:
    """确保服务可用。返回 (ok, 说明)。"""
    lock = handle.lock if handle is not None else nullcontext()
    with lock:
        if cancel is not None and cancel.is_set():
            return False, "已取消"
        if is_translation_service(base, timeout=1.5):
            return True, "已在运行"

        exe = paths.find_server()
        if exe is None:
            return False, "找不到 llama-server.exe（runtime 目录缺失）"
        model = paths.find_model()
        if model is None:
            return False, "找不到 .gguf 模型（models 目录缺失）"

        # 端口被别的程序占着：再多拉一个进程只会立刻退出，先把原因说清楚
        if _port_in_use(port):
            return False, f"端口 {port} 已被其它程序占用（不是当前翻译模型服务），请关闭该程序或更换端口"

        args = [
            str(exe), "-m", str(model), "-ngl", "99", "-c", "4096",
            "--host", "127.0.0.1", "--port", str(port), "-np", "1",
        ]
        kwargs: dict = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": str(exe.parent),
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = CREATE_NO_WINDOW

        try:
            proc = subprocess.Popen(args, **kwargs)
        except Exception as e:  # noqa: BLE001
            return False, f"启动失败: {e}"

        if handle is not None:
            handle.proc = proc
            handle.owned = True

        deadline = time.time() + timeout
        while time.time() < deadline:
            if cancel is not None and cancel.is_set():
                if handle is not None:
                    handle.stop()
                else:
                    try:
                        proc.terminate()
                    except Exception:  # noqa: BLE001
                        pass
                return False, "已取消"
            if proc.poll() is not None:
                if handle is not None:
                    handle.stop()
                return False, (
                    f"服务进程提前退出 (code={proc.returncode})"
                    "，常见原因是显存不足或模型文件损坏"
                )
            if translate.health(base, timeout=1.0):
                return True, f"已启动 ({model.name})"
            time.sleep(0.4)
        if handle is not None:
            handle.stop()
        else:
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        return False, "启动超时（90s），模型可能过大或磁盘读取过慢"
