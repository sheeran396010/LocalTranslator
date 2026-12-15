# -*- coding: utf-8 -*-
"""语音转文字：拉起 ASR 版 llama-server，调用 /v1/audio/transcriptions。

翻译模型（Hy-MT3）和语音模型（Cohere Transcribe 2.0）是两个不同的 GGUF，
而且 ASR 还要 `--mmproj`，所以单独占一个端口、单独一个进程。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid

import http_client
import paths
import server
import translate
from cancel import Cancelled

CREATE_NO_WINDOW = 0x08000000
ASR_PORT_PREFERRED = 8182
ASR_PORT_TRIES = 20

# Cohere Transcribe 2.0 支持的语言（不再提供自动判断，一律按所选语言设置）
ASR_LANGS: list[tuple[str, str]] = [
    ("zh", "中文"),
    ("en", "English"),
    ("ja", "日本語"),
    ("ko", "한국어"),
    ("es", "Español"),
    ("fr", "Français"),
    ("de", "Deutsch"),
    ("it", "Italiano"),
    ("pt", "Português"),
    ("nl", "Nederlands"),
    ("pl", "Polski"),
    ("vi", "Tiếng Việt"),
    ("ar", "العربية"),
    ("el", "Ελληνικά"),
]

# 模型在实际使用中接受的语言代码（不含 auto）
LANG_CODES = tuple(code for code, _ in ASR_LANGS)


class AsrError(RuntimeError):
    pass


class AsrServer:
    """ASR 专用的 llama-server 进程句柄。"""

    def __init__(self) -> None:
        self.handle = server.ServerHandle()
        self.port: int | None = None
        self.base: str = ""

    def stop(self) -> None:
        self.handle.stop()
        self.port = None
        self.base = ""

    def ensure(self, preferred: int = ASR_PORT_PREFERRED,
               timeout: float = 120.0, cancel=None) -> tuple[bool, str]:
        """拉起语音服务。cancel 是 threading.Event：置位后在最近一次轮询退出并杀进程。"""
        with self.handle.lock:
            if cancel is not None and cancel.is_set():
                return False, "已取消"
            decoder, mmproj = paths.find_asr_models()
            if decoder is None or mmproj is None:
                return False, "找不到语音模型：models\\asr 下需要 decoder 与 mmproj 两个 .gguf"
            exe = paths.find_server()
            if exe is None:
                return False, "找不到 llama-server.exe（runtime 目录缺失）"

            if self.base and self._service_ok(self.base, decoder):
                return True, "已在运行"
            if self.port is not None or self.base:
                # 残留的端口记录指向了错误的服务，先清掉再重新选
                self.port, self.base = None, ""

            port, note = self._resolve_port(preferred, decoder)
            base = f"http://127.0.0.1:{port}"
            self.port, self.base = port, base
            if self._service_ok(base, decoder):
                return True, "已在运行"
            if server._port_in_use(port):
                self.port, self.base = None, ""
                return False, f"端口 {port} 已被其它程序占用（{note}）"

            args = [
                str(exe), "-m", str(decoder), "--mmproj", str(mmproj),
                "-ngl", "99", "-c", "8192",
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
                self.port, self.base = None, ""
                return False, f"启动失败: {e}"
            self.handle.proc = proc
            self.handle.owned = True

            deadline = time.time() + timeout
            while time.time() < deadline:
                if cancel is not None and cancel.is_set():
                    self.handle.stop()
                    self.port, self.base = None, ""
                    return False, "已取消"
                if proc.poll() is not None:
                    self.handle.stop()
                    self.port, self.base = None, ""
                    return False, (
                        f"服务进程提前退出 (code={proc.returncode})"
                        "，常见原因是显存不足或模型文件损坏"
                    )
                try:
                    if translate.health(base, timeout=1.0, cancel=cancel):
                        return True, f"已启动 ({decoder.name})"
                except Cancelled:
                    self.handle.stop()
                    self.port, self.base = None, ""
                    return False, "已取消"
                time.sleep(0.4)
            self.handle.stop()
            self.port, self.base = None, ""
            return False, "启动超时（120s），模型可能过大或磁盘读取过慢"

    @staticmethod
    def _service_ok(base: str, decoder) -> bool:
        """端口上是否是当前 ASR 解码模型（而不是翻译服务）。"""
        try:
            if not translate.health(base, timeout=1.5):
                return False
            return server.model_matches(server.llama_props(base, timeout=1.5), decoder)
        except Exception:  # noqa: BLE001
            return False

    def _resolve_port(self, preferred: int, decoder) -> tuple[int, str]:
        """语音服务单独的端口区间（8182 起），与翻译服务 8080 起不重叠。"""
        if self._service_ok(f"http://127.0.0.1:{preferred}", decoder):
            return preferred, "已在运行"
        if not server._port_in_use(preferred):
            return preferred, ""
        for port in range(preferred + 1, preferred + ASR_PORT_TRIES + 1):
            base = f"http://127.0.0.1:{port}"
            if self._service_ok(base, decoder):
                return port, f"端口 {preferred} 已被占用，沿用已在运行的 {port}"
            if not server._port_in_use(port):
                return port, f"端口 {preferred} 已被占用，改用 {port}"
        return preferred, f"端口 {preferred}~{preferred + ASR_PORT_TRIES} 均被占用"


def _multipart(fields: dict[str, str], filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "----lta" + uuid.uuid4().hex
    out: list[bytes] = []
    for key, value in fields.items():
        out.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n"
            f"{value}\r\n".encode("utf-8")
        )
    out.append(
        (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
         f"filename=\"{filename}\"\r\nContent-Type: audio/wav\r\n\r\n").encode("utf-8")
        + content + b"\r\n"
    )
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


def transcribe(base: str, wav: bytes, language: str | None = None,
               prompt: str = "", timeout: float = 600.0, cancel=None) -> str:
    """把 16k 单声道 WAV 发给 llama-server，返回转写文本。"""
    fields: dict[str, str] = {}
    if language:
        fields["language"] = language
    if prompt and prompt.strip():
        fields["prompt"] = prompt.strip()
    body, ctype = _multipart(fields, "audio.wav", wav)
    try:
        data = http_client.request(
            "POST", f"{base.rstrip('/')}/v1/audio/transcriptions",
            body=body,
            headers={"Content-Type": ctype},
            timeout=timeout,
            cancel=cancel,
        )
        raw = data.decode("utf-8", "ignore")
    except Cancelled:
        raise
    except http_client.HttpStatusError as e:
        detail = e.body.decode("utf-8", "ignore")[:300]
        raise AsrError(f"转写失败: HTTP {e.status} {detail}") from e
    except Exception as e:  # noqa: BLE001
        raise AsrError(f"转写失败: {e}") from e
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return raw.strip()
    return str(data.get("text") or "").strip()
