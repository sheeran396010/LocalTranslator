# -*- coding: utf-8 -*-
"""本地截图翻译 · 入口

    LocalTranslator.exe              -> 启动 Fluent 界面
    LocalTranslator.exe --selftest   -> 无界面全链路自检

界面实现在 ui_main.py（只在 GUI 模式导入，自检不加载 Qt/Fluent 依赖）。
"""
from __future__ import annotations

import os
import sys
import time

import langs
import layout
import ocr
import paths
import server
import translate

DEFAULT_PORT = paths.DEFAULT_PORT

# 自检自己开出来的控制台（不是挂到父进程的那种）退出前要等一下，否则窗口一闪就没
_allocated_console = False

_TRACE_PATH: str | None = None


def _trace(msg: str) -> None:
    """LT_TRACE=1 时把进度写进 %TEMP%\\lt_trace.log（排查自检静默失败用）。"""
    global _TRACE_PATH
    if not os.environ.get("LT_TRACE"):
        return
    try:
        if _TRACE_PATH is None:
            import tempfile

            _TRACE_PATH = os.path.join(tempfile.gettempdir(), "lt_trace.log")
        with open(_TRACE_PATH, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:  # noqa: BLE001
        pass


class _ConsoleWriter:
    """直接走 WriteConsoleW 写 UTF-16，绕开控制台代码页（936 下中文会乱码）。"""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        ]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.WriteConsoleW.argtypes = [
            wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.WriteConsoleW.restype = wintypes.BOOL
        self._k32 = k32

        GENERIC_WRITE = 0x40000000
        FILE_SHARE_RW = 0x00000001 | 0x00000002
        OPEN_EXISTING = 3
        handle = k32.CreateFileW(
            "CONOUT$", GENERIC_WRITE, FILE_SHARE_RW, None, OPEN_EXISTING, 0, None
        )
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise OSError("打不开 CONOUT$")
        self._h = handle

    def write(self, text: str) -> int:
        if not text:
            return 0
        import ctypes
        from ctypes import wintypes

        data = text.replace("\n", "\r\n")
        written = wintypes.DWORD(0)
        self._k32.WriteConsoleW(self._h, data, len(data), ctypes.byref(written), None)
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return True


def _stdout_usable() -> bool:
    """当前进程有没有"能正确输出中文"的 stdout。

    打包成 --windowed 后 PyInstaller 给的 stdout 往往是 None 或者用系统代码页
    （cp936）编码的壳子——后者写中文到管道会变成乱码，也必须接管。
    """
    if sys.stdout is None:
        return False
    enc = (getattr(sys.stdout, "encoding", "") or "").lower().replace("-", "").replace("_", "")
    if enc not in ("utf8", "utf8sig"):
        return False
    try:
        sys.stdout.write("")
        sys.stdout.flush()
        return sys.stdout.fileno() >= 0
    except Exception:  # noqa: BLE001
        return False


def _ensure_console() -> bool:
    """确保 --selftest 有地方可打印。

    顺序：已被父进程重定向到文件/管道 -> 沿用它；
          能挂到调用方控制台 -> 挂上去；
          都不行（资源管理器双击）-> 自己开一个控制台。

    返回 True 表示"新建"了控制台，结束时需要停顿让用户看清。
    """
    global _allocated_console

    if sys.platform != "win32":
        return False
    if _stdout_usable():
        _trace("console: 沿用现有 stdout")
        return False  # 已经有可用的输出流（控制台版或重定向），不用管

    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetStdHandle.argtypes = [wintypes.DWORD]
    k32.GetStdHandle.restype = ctypes.c_void_p
    k32.GetFileType.argtypes = [ctypes.c_void_p]
    k32.GetFileType.restype = wintypes.DWORD

    # 1) stdout 已被重定向到文件或管道（--windowed 下 Python 不接管，但句柄还在）
    try:
        handle = k32.GetStdHandle(-11)
        if handle and handle != ctypes.c_void_p(-1).value:
            ftype = k32.GetFileType(handle)
            if ftype in (1, 3):          # FILE_TYPE_DISK / FILE_TYPE_PIPE
                import msvcrt

                fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
                sys.stdout = open(
                    fd, "w", encoding="utf-8", buffering=1, errors="replace", closefd=False
                )
                sys.stderr = sys.stdout
                _trace(f"console: 接管被重定向的句柄 ftype={ftype}")
                return False
    except Exception:  # noqa: BLE001
        pass

    # 2) 控制台：先挂父进程的，挂不上就自己开一个；已经挂着的话直接用
    allocated = False
    try:
        if not k32.AttachConsole(-1):
            allocated = bool(k32.AllocConsole())
    except Exception:  # noqa: BLE001
        pass
    try:
        sys.stdout = sys.stderr = _ConsoleWriter()
        _trace(f"console: 控制台写出器 allocated={allocated}")
    except Exception as e:  # noqa: BLE001
        _trace(f"console: 控制台写出器失败 {e}")
        return False

    if allocated:
        _allocated_console = True
        try:
            k32.SetConsoleTitleW(f"{paths.APP_NAME} · 自检")
        except Exception:  # noqa: BLE001
            pass
    return allocated


def _parent_image_name() -> str:
    """父进程的 exe 文件名（小写）。拿不到返回空串。"""
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32FirstW.restype = wintypes.BOOL
        k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32NextW.restype = wintypes.BOOL

        TH32CS_SNAPPROCESS = 0x00000002
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == ctypes.c_void_p(-1).value:
            return ""

        me = os.getpid()
        parent_pid = 0
        names: dict[int, str] = {}
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            names[pid] = (entry.szExeFile or "").lower()
            if pid == me:
                parent_pid = int(entry.th32ParentProcessID)
            ok = bool(k32.Process32NextW(snap, ctypes.byref(entry)))
        k32.CloseHandle(snap)
        return names.get(parent_pid, "")
    except Exception:  # noqa: BLE001
        return ""


# 从这些进程启动时说明是脚本/命令行在等我们，绝不能停下来等按键
_SCRIPT_HOSTS = {
    "python.exe", "pythonw.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
    "conhost.exe", "windowsterminal.exe", "bash.exe", "wsl.exe", "wt.exe",
}


def _should_pause() -> bool:
    """只有"用户双击"这种没人等我们的情形才停顿；被脚本调用时立即返回。

    LT_SELFTEST_PAUSE=1/0 可强制打开/关闭，自动化测试用。
    """
    force = os.environ.get("LT_SELFTEST_PAUSE", "").strip()
    if force == "1":
        return True
    if force == "0":
        return False
    parent = _parent_image_name()
    if parent in _SCRIPT_HOSTS:
        return False
    return True


def _pause_if_allocated() -> None:
    """双击运行时自检完停一下，不然窗口关了用户什么也看不到。"""
    if not _allocated_console:
        return
    if not _should_pause():
        return
    try:
        print("")
        print("自检结束，按任意键关闭此窗口…")
        import msvcrt

        msvcrt.getch()
    except Exception:  # noqa: BLE001
        pass


def run_selftest() -> int:
    """验证 打包/模型/服务/OCR/翻译 全链路（含多语种）。"""
    import tempfile

    _trace("selftest: 开始")
    _ensure_console()
    _trace("selftest: 控制台就绪")

    report: list[str] = []

    def say(msg: str = "") -> None:
        report.append(msg)
        try:
            print(msg)
        except Exception:  # noqa: BLE001
            pass

    say("=== 环境 ===")
    for line in paths.describe().splitlines():
        say("  " + line)

    port, note = server.resolve_port(DEFAULT_PORT)
    _trace(f"selftest: 端口 {port} {note}")
    base = f"http://127.0.0.1:{port}"
    if note and note != "已在运行":
        say(f"=== 端口 === {note}")

    # 自检自己拉起的服务必须自己收掉，否则退出后 llama-server 会一直挂在后台
    handle = server.ServerHandle()
    try:
        ok, msg = server.ensure(base, port, handle=handle)
        _trace(f"selftest: 服务 {ok} {msg}")
        say(f"=== 服务 === {ok} {msg}")
        if not ok:
            say("FAIL: 推理服务不可用")
            _write_report(report)
            return 1

        say("=== OCR 预热 ===")
        t = time.perf_counter()
        ocr.warmup()
        _trace("selftest: OCR 预热完成")
        say(f"  {((time.perf_counter() - t) * 1000):.0f} ms")

        from PIL import Image, ImageDraw, ImageFont

        def font(size: int):
            for p in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/segoeui.ttf"):
                try:
                    return ImageFont.truetype(p, size)
                except Exception:  # noqa: BLE001
                    continue
            return ImageFont.load_default()

        samples = [
            ("中文", "人工智能正在改变世界，本地推理让隐私更安全。"),
            ("英文", "All inference runs on this machine."),
            ("西班牙语", "La inferencia local protege tu privacidad."),
            ("俄语", "Локальный вывод защищает вашу конфиденциальность."),
        ]

        failures = 0
        for i, (tag, text) in enumerate(samples):
            img = Image.new("RGB", (860, 70), "white")
            d = ImageDraw.Draw(img)
            d.text((20, 18), text, font=font(20), fill="black")
            try:
                img.save(os.path.join(tempfile.gettempdir(), f"lt_selftest_{i}.png"))
            except Exception:  # noqa: BLE001
                pass

            _trace(f"selftest: 样本 {tag} 开始")
            t0 = time.perf_counter()
            lines, src_lang = ocr.recognize_auto(img)
            t1 = time.perf_counter()
            paras = layout.merge_paragraphs(lines)
            pairs = translate.translate_paragraphs(paras, None, base)
            t2 = time.perf_counter()

            say("")
            say(f"--- 样本: {tag} ---")
            say(f"  OCR : {len(lines)} 行 / 判为 {langs.label(src_lang)} / {(t1 - t0) * 1000:.0f} ms")
            for l in lines:
                say(f"        conf={l.score:.3f} {l.text}")
            say(f"  翻译: {(t2 - t1) * 1000:.0f} ms")
            for p in pairs:
                say(f"        {langs.label(p['src_lang'])} -> {langs.label(p['tgt_lang'])}: {p['dst']}")
            if not pairs or not all(p["dst"].strip() for p in pairs):
                failures += 1
            _trace(f"selftest: 样本 {tag} 完成")

        say("")
        say(f"结果: {'PASS' if failures == 0 else 'FAIL'}（{len(samples) - failures}/{len(samples)} 个样本正常）")
        _write_report(report)
        return 0 if failures == 0 else 2
    except Exception:  # noqa: BLE001
        # 自检中途炸掉也要留一份带 traceback 的报告，否则 --windowed 下什么线索都没有
        import traceback

        _trace("selftest: 异常 " + traceback.format_exc().replace("\n", " | "))

        say("")
        say("自检异常中断：")
        for line in traceback.format_exc().splitlines():
            say("  " + line)
        _write_report(report)
        return 3
    finally:
        # owned 为 True 才真的会停；复用别人已在跑的服务不会被动掉
        handle.stop()


def _write_report(report: list[str]) -> None:
    """把自检结果落盘。任何情况下都不许抛异常打断自检。"""
    text = "\n".join(report)

    targets: list = []
    try:
        targets.append(paths.app_dir() / "selftest_report.txt")
    except Exception:  # noqa: BLE001
        pass
    try:
        # gettempdir() 在 TMP/TEMP 不可用时会抛异常，不能无条件调用
        import tempfile
        from pathlib import Path

        targets.append(Path(tempfile.gettempdir()) / "selftest_report.txt")
    except Exception:  # noqa: BLE001
        pass

    for out in targets:
        try:
            out.write_text(text, encoding="utf-8")
        except Exception:  # noqa: BLE001
            continue
        try:
            print(f"report -> {out}")
        except Exception:  # noqa: BLE001
            pass
        return

    try:
        print("（自检报告写入失败：程序目录与临时目录都不可写）")
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    if "--selftest" in sys.argv:
        _trace("main: 进入 --selftest")
        try:
            code = run_selftest()
        except BaseException:  # noqa: BLE001
            # 自检不该弹 PyInstaller 的崩溃框：把 traceback 打到控制台/报告里再退出
            import traceback

            tb = traceback.format_exc()
            _trace("main: 未捕获异常 " + tb.replace("\n", " | "))
            try:
                print("自检失败，未捕获异常：")
                print(tb)
            except Exception:  # noqa: BLE001
                pass
            _write_report(["自检失败，未捕获异常：", *tb.splitlines()])
            return 1
        _trace(f"main: 自检返回 {code}")
        _pause_if_allocated()
        return code
    import ui_main

    return ui_main.run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
