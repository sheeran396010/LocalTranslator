# -*- coding: utf-8 -*-
"""全局快捷键：用 Win32 RegisterHotKey + 原生事件过滤，不装键盘钩子。

为什么不用 keyboard 库：它依赖 SetWindowsHookEx，很多安全软件会直接拦截，
表现是"注册成功但按键毫无反应"，而且没法检测。RegisterHotKey 是系统级注册，
不装钩子，失败时还能拿到明确错误码（例如 1409 = 已被其它程序占用）。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal
from PySide6.QtWidgets import QApplication

WM_HOTKEY = 0x0312

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

ERROR_HOTKEY_ALREADY_REGISTERED = 1409

MOD_ORDER = ("ctrl", "alt", "shift", "windows")
_MOD_FLAGS = {
    "ctrl": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "windows": MOD_WIN,
}
_MOD_ALIASES = {
    "ctrl": "ctrl", "control": "ctrl",
    "alt": "alt", "option": "alt",
    "shift": "shift",
    "win": "windows", "windows": "windows", "meta": "windows", "super": "windows",
}

_VK = {
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "pause": 0x13, "caps lock": 0x14, "print screen": 0x2C,
}


def normalize_combo(combo: str) -> str:
    """统一成 ctrl+alt+shift+windows+<key> 的顺序。"""
    if not combo:
        return ""
    parts = [p.strip().lower() for p in str(combo).split("+") if p.strip()]
    mods, keys = [], []
    for p in parts:
        if p in _MOD_ALIASES:
            m = _MOD_ALIASES[p]
            if m not in mods:
                mods.append(m)
        else:
            keys.append(p)
    mods.sort(key=lambda m: MOD_ORDER.index(m) if m in MOD_ORDER else 99)
    return "+".join(mods + keys)


def split_combo(combo: str) -> tuple[list[str], str]:
    parts = [p for p in normalize_combo(combo).split("+") if p]
    mods = [p for p in parts if p in MOD_ORDER]
    keys = [p for p in parts if p not in MOD_ORDER]
    return mods, (keys[0] if keys else "")


def vk_for(key: str) -> int | None:
    if len(key) == 1 and (key.isalnum()):
        return ord(key.upper())
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return 0x70 + int(key[1:]) - 1
    return _VK.get(key)


def is_valid_combo(combo: str) -> bool:
    """必须至少一个修饰键 + 一个可识别的普通键。"""
    mods, key = split_combo(combo)
    return bool(mods) and bool(key) and vk_for(key) is not None


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, manager: "HotkeyManager"):
        super().__init__()
        self._manager = manager

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        try:
            if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    self._manager._dispatch(int(msg.wParam))
        except Exception:  # noqa: BLE001
            pass
        return False, 0


class HotkeyManager(QObject):
    """把 action -> 组合键 的映射注册成系统热键。"""

    triggered = Signal(str)          # action
    failed = Signal(dict)            # {action: 说明}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ids: dict[int, str] = {}
        self._next_id = 0x4C54
        self._hwnd: int | None = None
        self._u32 = ctypes.WinDLL("user32", use_last_error=True)
        self._u32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self._u32.RegisterHotKey.restype = wintypes.BOOL
        self._u32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self._u32.UnregisterHotKey.restype = wintypes.BOOL
        self._filter = _HotkeyFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.installNativeEventFilter(self._filter)

    def attach(self, widget) -> None:
        """指定接收 WM_HOTKEY 的窗口（通常是主窗口）。"""
        try:
            self._hwnd = int(widget.winId())
        except Exception:  # noqa: BLE001
            self._hwnd = None

    def _dispatch(self, hotkey_id: int) -> None:
        action = self._ids.get(hotkey_id)
        if action:
            self.triggered.emit(action)

    def apply(self, mapping: dict[str, str]) -> list[str]:
        """重新注册全部热键。返回注册失败的 action 列表。"""
        self._unregister_all()
        if self._hwnd is None:
            self.failed.emit({a: "窗口尚未就绪" for a in mapping})
            return list(mapping.keys())

        problems: dict[str, str] = {}
        for action, combo in (mapping or {}).items():
            combo = normalize_combo(combo)
            if not combo:
                continue
            if not is_valid_combo(combo):
                problems[action] = "组合键无效"
                continue
            mods, key = split_combo(combo)
            flags = MOD_NOREPEAT
            for m in mods:
                flags |= _MOD_FLAGS.get(m, 0)
            vk = vk_for(key)
            hotkey_id = self._next_id
            self._next_id += 1
            ok = self._u32.RegisterHotKey(self._hwnd, hotkey_id, flags, vk)
            if ok:
                self._ids[hotkey_id] = action
            else:
                code = ctypes.get_last_error()
                if code == ERROR_HOTKEY_ALREADY_REGISTERED:
                    problems[action] = "已被其它程序占用"
                else:
                    problems[action] = f"注册失败（code={code}）"

        if problems:
            self.failed.emit(problems)
        return list(problems)

    def _unregister_all(self) -> None:
        for hotkey_id in list(self._ids):
            try:
                self._u32.UnregisterHotKey(self._hwnd, hotkey_id)
            except Exception:  # noqa: BLE001
                pass
        self._ids.clear()

    def stop(self) -> None:
        """只注销热键，保留事件过滤器（录制快捷键时要能随时恢复）。"""
        self._unregister_all()
