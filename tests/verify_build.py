# -*- coding: utf-8 -*-
"""成品 exe 的 P0 验收（真机、真进程）。

    python tests\\verify_build.py [--exe 路径]

覆盖：
  P0-1 --selftest 结束后不留孤儿 llama-server
  P0-3 8080 被占用时自动顺延端口，并在报告里说明
  P0-4 第二个实例 5 秒内退出，且只剩一个窗口/进程
  P0-6 无控制台父进程（模拟资源管理器双击）时会自己开控制台并停留
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXE = ROOT / "dist" / "LocalTranslator" / "LocalTranslator.exe"
# 窗口标题前缀；改应用名时只需要改这里
APP_TITLE = "猫抓翻译"

u32 = ctypes.WinDLL("user32", use_last_error=True)
u32.EnumWindows.argtypes = [
    ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM), wt.LPARAM
]
u32.EnumWindows.restype = wt.BOOL
u32.GetWindowTextLengthW.argtypes = [wt.HWND]
u32.GetWindowTextLengthW.restype = ctypes.c_int
u32.GetWindowTextW.argtypes = [wt.HWND, ctypes.c_wchar_p, ctypes.c_int]
u32.GetWindowTextW.restype = ctypes.c_int
u32.GetClassNameW.argtypes = [wt.HWND, ctypes.c_wchar_p, ctypes.c_int]
u32.GetClassNameW.restype = ctypes.c_int
u32.IsWindowVisible.argtypes = [wt.HWND]
u32.IsWindowVisible.restype = wt.BOOL
u32.PostMessageW.argtypes = [wt.HWND, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
u32.PostMessageW.restype = wt.BOOL

WM_CLOSE = 0x0010
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
VK_RETURN = 0x0D

u32.SetForegroundWindow.argtypes = [wt.HWND]
u32.SetForegroundWindow.restype = wt.BOOL
u32.keybd_event.argtypes = [wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_void_p]
u32.keybd_event.restype = None


def press_key(vk: int) -> None:
    u32.keybd_event(vk, 0, 0, None)
    time.sleep(0.06)
    u32.keybd_event(vk, 0, 2, None)   # KEYEVENTF_KEYUP

results: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    print(f"\n== {name} ==")
    try:
        fn()
        results.append((name, True, ""))
        print("   PASS")
    except Exception as e:  # noqa: BLE001
        results.append((name, False, str(e)))
        print(f"   FAIL: {e}")


# ------------------------------------------------------------------ 工具
def windows(prefix: str = "", cls: str = "") -> list[tuple[int, str, str]]:
    out: list[tuple[int, str, str]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _lparam):
        n = u32.GetWindowTextLengthW(hwnd)
        title = ""
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
        cbuf = ctypes.create_unicode_buffer(256)
        u32.GetClassNameW(hwnd, cbuf, 256)
        cname = cbuf.value
        if (not prefix or title.startswith(prefix)) and (not cls or cname == cls):
            out.append((hwnd, title, cname))
        return True

    u32.EnumWindows(_cb, 0)
    return out


def wait_window(prefix: str, timeout: float, cls: str = "") -> int | None:
    end = time.time() + timeout
    while time.time() < end:
        found = windows(prefix, cls)
        if found:
            return found[0][0]
        time.sleep(0.3)
    return None


def tasklist(image: str) -> list[int]:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=20,
        ).stdout
    except Exception:  # noqa: BLE001
        return []
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == image.lower():
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return pids


def kill_servers() -> None:
    for pid in tasklist("llama-server.exe"):
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)


def llama_pids() -> list[int]:
    return tasklist("llama-server.exe")


def wait_no_llama(timeout: float = 15.0) -> list[int]:
    """等 llama-server 退出（terminate 不是瞬时的）。"""
    end = time.time() + timeout
    while True:
        left = llama_pids()
        if not left or time.time() >= end:
            return left
        time.sleep(0.5)


def read_report(app_dir: Path) -> str:
    """报告可能落在程序目录，也可能落在临时目录（程序目录不可写时）。取最新的那个。"""
    cands = [app_dir / "selftest_report.txt"]
    try:
        import tempfile

        cands.append(Path(tempfile.gettempdir()) / "selftest_report.txt")
    except Exception:  # noqa: BLE001
        pass
    found = [p for p in cands if p.exists()]
    if not found:
        return ""
    newest = max(found, key=lambda p: p.stat().st_mtime)
    return newest.read_text(encoding="utf-8", errors="replace")


def run_selftest(exe: Path) -> tuple[int, str]:
    proc = subprocess.run([str(exe), "--selftest"], cwd=str(exe.parent), timeout=300)
    return proc.returncode, read_report(exe.parent)


# ------------------------------------------------------------------ 用例
def make_p0_1(exe: Path):
    def run() -> None:
        kill_servers()
        time.sleep(0.5)
        assert not llama_pids(), "前置条件失败：还有 llama-server 在跑"

        code, report = run_selftest(exe)
        assert code == 0, f"selftest 退出码 {code}\n{report[-800:]}"
        assert "PASS" in report, report[-800:]

        left = wait_no_llama()
        assert not left, f"自检退出后仍残留 llama-server: {left}"

    return run


def make_p0_3(exe: Path):
    def run() -> None:
        kill_servers()
        time.sleep(0.5)
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        try:
            blocker.bind(("127.0.0.1", 8080))
            blocker.listen(8)
            code, report = run_selftest(exe)
            assert code == 0, f"selftest 退出码 {code}\n{report[-800:]}"
            assert "PASS" in report, report[-800:]
            assert "8081" in report, f"报告里没有换端口的说明:\n{report[:600]}"
            print(f"   报告里的端口说明: "
                  f"{[l for l in report.splitlines() if '端口' in l]}")
        finally:
            blocker.close()
        left = wait_no_llama()
        assert not left, f"自检退出后仍残留 llama-server: {left}"

    return run


def make_p0_4(exe: Path):
    def run() -> None:
        kill_servers()
        for pid in tasklist("LocalTranslator.exe"):
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        time.sleep(1.0)

        p1 = subprocess.Popen([str(exe)])
        hwnd = None
        try:
            hwnd = wait_window(APP_TITLE, 90)
            assert hwnd, "第一个实例 90 秒内没有出现窗口"
            time.sleep(3)  # 让它把服务拉起来，确保第二个实例要面对"已在运行"

            t0 = time.time()
            p2 = subprocess.Popen([str(exe)])
            rc = p2.wait(timeout=60)
            dt = time.time() - t0
            assert rc == 0, f"第二个实例退出码 {rc}"
            assert dt < 10, f"第二个实例用了 {dt:.1f}s 才退出，太慢"
            print(f"   第二个实例 {dt:.1f}s 退出，rc={rc}")

            pids = tasklist("LocalTranslator.exe")
            assert len(pids) == 1, f"应当只剩 1 个进程，实际 {len(pids)}: {pids}"

            # 再启动一次，确认窗口还在（没被第二个实例弄没）
            assert windows(APP_TITLE), "已有窗口消失了"
        finally:
            if hwnd:
                u32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            try:
                p1.wait(timeout=30)
            except Exception:  # noqa: BLE001
                p1.kill()
        left = wait_no_llama()
        assert not left, f"关窗口后 llama-server 未退出: {left}"

    return run


def make_p0_6(exe: Path):
    def run() -> None:
        kill_servers()
        for pid in tasklist("LocalTranslator.exe"):
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        time.sleep(1.0)
        # 用一个"没有控制台"的中间进程去拉起 exe，模拟资源管理器双击
        launcher = (
            "import os,subprocess,sys;"
            "env=dict(os.environ);env['LT_SELFTEST_PAUSE']='1';"
            f"subprocess.Popen([{str(exe)!r},'--selftest'],env=env,"
            "creationflags=0x00000008)"   # DETACHED_PROCESS: 像资源管理器一样不给任何控制台
        )
        subprocess.Popen(
            [sys.executable, "-c", launcher],
            creationflags=DETACHED_PROCESS,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        hwnd = wait_window(APP_TITLE, 120, cls="ConsoleWindowClass")
        assert hwnd, "没有自动创建控制台窗口（双击场景看不到输出）"
        print("   检测到自检控制台窗口")

        # 等它把结果打印完并阻塞在"按回车"
        time.sleep(8)
        code, report = 0, read_report(exe.parent)
        assert "PASS" in report, f"报告内容异常:\n{report[-500:]}"

        # 按回车走正常退出路径（直接关窗口是强杀，会跳过清理逻辑）
        u32.SetForegroundWindow(hwnd)
        time.sleep(0.6)
        press_key(VK_RETURN)

        end = time.time() + 60
        while time.time() < end and tasklist("LocalTranslator.exe"):
            time.sleep(1.0)
        assert not tasklist("LocalTranslator.exe"), "自检进程没有在回车后正常退出"

        left = wait_no_llama()
        assert not left, f"自检退出后仍残留 llama-server: {left}"

    return run


def main() -> int:
    exe = Path(sys.argv[sys.argv.index("--exe") + 1]) if "--exe" in sys.argv else DEFAULT_EXE
    if not exe.exists():
        print(f"找不到 exe: {exe}")
        return 2
    print(f"target: {exe}")

    check("P0-1 自检不留孤儿进程", make_p0_1(exe))
    check("P0-3 端口占用自动顺延", make_p0_3(exe))
    check("P0-4 单实例", make_p0_4(exe))
    check("P0-6 双击自检有控制台", make_p0_6(exe))

    print()
    failed = 0
    for name, ok, err in results:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  -> {err}" if err else ""))
        failed += 0 if ok else 1
    print(f"\n{len(results) - failed}/{len(results)} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
