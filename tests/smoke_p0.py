# -*- coding: utf-8 -*-
"""P0 回归测试（源码级，不用真机截图）。

    .venv\\Scripts\\python.exe tests\\smoke_p0.py

覆盖：
  P0-2 用户可见文案里不再出现开发机路径
  P0-3 8080 被占用时自动顺延端口
  P0-4 单实例互斥体第二次抢占失败
  P0-5 快捷键失败能被界面消化（不再用 keyboard 钩子）
"""
from __future__ import annotations

import os
import socket
import sys
import tempfile
import traceback
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
sys.path.insert(0, str(APP))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import translate  # noqa: E402
import server  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        fn()
        results.append((name, True, ""))
    except Exception as e:  # noqa: BLE001
        results.append((name, False, f"{e}"))
        traceback.print_exc()


# ---------------------------------------------------------------- P0-2
def test_no_dev_paths() -> None:
    import urllib.error

    original_post = translate._post
    original_health = translate.health

    def boom(*_a, **_k):
        raise urllib.error.URLError("connection refused")

    translate._post = boom
    try:
        try:
            translate.translate("hello", "zh")
        except translate.TranslateError as e:
            msg = str(e)
            assert "serve.ps1" not in msg, msg
            assert "E:\\" not in msg, msg
            assert "runtime" in msg, msg
        else:
            raise AssertionError("translate() 没有抛错")
    finally:
        translate._post = original_post

    translate.health = lambda *_a, **_k: False
    try:
        try:
            translate.translate_paragraphs(["hello"], "zh")
        except translate.TranslateError as e:
            msg = str(e)
            assert "serve.ps1" not in msg, msg
            assert "E:\\" not in msg, msg
            assert "runtime" in msg, msg
        else:
            raise AssertionError("translate_paragraphs() 没有抛错")
    finally:
        translate.health = original_health

    # 路径模块也不该再带死路径
    import paths

    src = Path(paths.__file__).read_text(encoding="utf-8")
    assert "E:\\Ai" not in src, "paths.py 仍写死 E:\\Ai"
    assert "E:\\Sheeran" not in src, "paths.py 仍写死 E:\\Sheeran"


# ---------------------------------------------------------------- P0-3
def test_port_fallback() -> None:
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
    try:
        blocker.bind(("127.0.0.1", 8080))
        blocker.listen(8)
        port, note = server.resolve_port(8080, tries=5)
        assert port != 8080, f"8080 已被占，却仍返回 {port}"
        assert 8081 <= port <= 8085, port
        assert "8080" in note, note
        print(f"     -> 选中端口 {port}，说明: {note}")
    finally:
        blocker.close()


# ---------------------------------------------------------------- P0-4
def test_single_instance() -> None:
    import ui_main

    first = ui_main._acquire_single_instance()
    assert first is True, "首次抢占应当成功"
    # 第二次抢占在本进程内也应返回 False（命名互斥体已存在）
    original_focus = ui_main._focus_running_window
    ui_main._focus_running_window = lambda *_a, **_k: None
    try:
        second = ui_main._acquire_single_instance()
    finally:
        ui_main._focus_running_window = original_focus
    assert second is False, "第二次抢占应当失败"


# ---------------------------------------------------------------- P0-5
def test_hotkey_failure_visible() -> None:
    """快捷键失败必须能被界面消化（1.6 起用 RegisterHotKey，不再是键盘钩子）。"""
    from PySide6.QtWidgets import QApplication

    import hotkeys as hk
    import ui_main

    app = QApplication.instance() or QApplication(sys.argv)
    tmp = Path(tempfile.mkdtemp()) / "settings.json"
    cfg = ui_main.settings_mod.Settings(tmp)

    win = ui_main.MainWindow(cfg, "http://127.0.0.1:1", 1, "")
    try:
        # 失败回调要能吃下 dict 和 list 两种形状（历史上两种都出现过）
        win._on_hotkeys_failed({"capture": "已被其它程序占用"})
        win._on_hotkeys_failed(["capture", "live"])

        # 非法组合键必须被识别成失败，而不是静默忽略
        mgr = hk.HotkeyManager(win)
        mgr.attach(win)
        try:
            problems = mgr.apply({"capture": "q"})      # 单键不合法
            assert problems == ["capture"], problems
        finally:
            mgr.stop()
        print("     -> 非法组合键与失败回调均被正确处理")
    finally:
        win.close()
        app.processEvents()


def main() -> int:
    check("P0-2 无开发机路径", test_no_dev_paths)
    check("P0-3 端口自动顺延", test_port_fallback)
    check("P0-4 单实例互斥", test_single_instance)
    check("P0-5 快捷键失败提示", test_hotkey_failure_visible)

    print()
    failed = 0
    for name, ok, err in results:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  -> {err}" if err else ""))
        failed += 0 if ok else 1
    print(f"\n{len(results) - failed}/{len(results)} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
