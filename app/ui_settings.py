# -*- coding: utf-8 -*-
"""设置页：浮窗外观、全局快捷键（可自定义）、历史条数等。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    PushButton,
    Slider,
    StrongBodyLabel,
    SwitchButton,
)

from PySide6.QtWidgets import QDoubleSpinBox, QSpinBox as SpinBox

# qfluentwidgets 的 SpinBox 在当前主题下数值不渲染，改用 Qt 原生 + 深色样式
SPIN_QSS = """
QSpinBox, QDoubleSpinBox {
    background:#2b2b2b; color:#e8e8e8; border:1px solid #3a3a3a;
    border-radius:6px; padding:2px 6px;
}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
    width:16px; background:#333333; border:none;
}
"""

import hotkeys as hotkeys_mod
import settings as settings_mod

# 动作 -> 界面文案
ACTION_LABELS = {
    "capture": "框选翻译",
    "live": "开 / 关实时翻译",
    "pause": "暂停 / 继续实时",
    "stop": "退出实时翻译",
}


def pretty_combo(combo: str) -> str:
    if not combo:
        return "未设置"
    parts = hotkeys_mod.normalize_combo(combo).split("+")
    names = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "windows": "Win"}
    out = []
    for p in parts:
        if p in names:
            out.append(names[p])
        elif len(p) == 1:
            out.append(p.upper())
        else:
            out.append(p.capitalize())
    return "+".join(out)


class HotkeyEdit(PushButton):
    """点一下开始录制，再按组合键完成；Delete/Backspace 清空，Esc 取消。"""

    combo_changed = Signal(str)
    recording = Signal(bool)
    rejected = Signal(str)

    _SPECIAL = {
        Qt.Key_Space: "space",
        Qt.Key_Tab: "tab",
        Qt.Key_Return: "enter",
        Qt.Key_Enter: "enter",
        Qt.Key_Backspace: "backspace",
        Qt.Key_Delete: "delete",
        Qt.Key_Insert: "insert",
        Qt.Key_Home: "home",
        Qt.Key_End: "end",
        Qt.Key_PageUp: "pageup",
        Qt.Key_PageDown: "pagedown",
        Qt.Key_Up: "up",
        Qt.Key_Down: "down",
        Qt.Key_Left: "left",
        Qt.Key_Right: "right",
        Qt.Key_Escape: "esc",
    }

    def __init__(self, combo: str = "", parent=None):
        super().__init__(parent)
        self._combo = hotkeys_mod.normalize_combo(combo)
        self._is_recording = False
        self.setMinimumWidth(150)
        self.setFixedHeight(30)
        self.clicked.connect(self._start)
        self._refresh_text()

    def combo(self) -> str:
        return self._combo

    def set_combo(self, combo: str) -> None:
        self._combo = hotkeys_mod.normalize_combo(combo)
        self._refresh_text()

    def _refresh_text(self) -> None:
        self.setText(pretty_combo(self._combo))

    # ---------- 录制 ----------
    def _start(self) -> None:
        if self._is_recording:
            return
        self._is_recording = True
        self.setText("…")
        self.setFocus(Qt.OtherFocusReason)
        self.grabKeyboard()
        self.recording.emit(True)

    def _finish(self, combo: str | None) -> None:
        self._is_recording = False
        self.releaseKeyboard()
        self.recording.emit(False)
        if combo is None:
            self._refresh_text()
            return
        if combo == self._combo:
            self._refresh_text()
            return
        self._combo = combo
        self._refresh_text()
        self.combo_changed.emit(combo)

    def _key_name(self, ev) -> str | None:
        key = ev.key()
        if Qt.Key_A <= key <= Qt.Key_Z:
            return chr(key).lower()
        if Qt.Key_0 <= key <= Qt.Key_9:
            return chr(key)
        if Qt.Key_F1 <= key <= Qt.Key_F24:
            return f"f{key - Qt.Key_F1 + 1}"
        return self._SPECIAL.get(key)

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if not self._is_recording:
            super().keyPressEvent(ev)
            return
        ev.accept()
        if ev.key() == Qt.Key_Escape:
            self._finish(None)
            return
        if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self._finish("")
            return

        mods = ev.modifiers()
        parts = []
        if mods & Qt.ControlModifier:
            parts.append("ctrl")
        if mods & Qt.AltModifier:
            parts.append("alt")
        if mods & Qt.ShiftModifier:
            parts.append("shift")
        if mods & Qt.MetaModifier:
            parts.append("windows")

        key = self._key_name(ev)
        if key is None or key in ("ctrl", "alt", "shift", "windows"):
            return
        combo = hotkeys_mod.normalize_combo("+".join(parts + [key]))
        if not hotkeys_mod.is_valid_combo(combo):
            self._finish(None)
            self.rejected.emit("需要至少一个 Ctrl / Alt / Shift / Win")
            return
        self._finish(combo)

    def keyReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._is_recording:
            ev.accept()
            return
        super().keyReleaseEvent(ev)

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        if self._is_recording:
            self._finish(None)
        super().focusOutEvent(ev)


class _Row(QWidget):
    """一行：左标题 + 右控件。"""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 4, 0, 4)
        h.setSpacing(12)
        self.label = CaptionLabel(title, self)
        self.label.setMinimumWidth(150)
        h.addWidget(self.label, 0, Qt.AlignVCenter)
        h.addStretch(1)
        self.body = h

    def add(self, widget, width: int | None = None) -> None:
        if width:
            widget.setFixedWidth(width)
        self.body.addWidget(widget, 0, Qt.AlignVCenter)


class SettingsPage(QWidget):
    hotkeys_changed = Signal(dict)
    recording_changed = Signal(bool)

    def __init__(self, cfg: settings_mod.Settings, parent=None):
        super().__init__(parent)
        self.setObjectName("settingsPage")
        self.cfg = cfg
        self._syncing = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 18, 26, 16)
        outer.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # 滚动区默认用主题里的"内容底色"（比页面深），去掉才能和其它页一致
        scroll.setObjectName("settingsScroll")
        scroll.setStyleSheet(
            "QScrollArea#settingsScroll { background: transparent; border: none; }"
        )
        scroll.viewport().setStyleSheet("background: transparent;")
        outer.addWidget(scroll, 1)

        host = QWidget()
        host.setObjectName("settingsHost")
        host.setStyleSheet("#settingsHost { background: transparent; }")
        scroll.setWidget(host)
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(6)

        # ---------- 浮窗 ----------
        v.addWidget(self._section("浮窗"))
        row = _Row("译文字号", host)
        self.slider_font = Slider(Qt.Horizontal, host)
        self.slider_font.setRange(*settings_mod.FONT_RANGE)
        self.slider_font.setFixedWidth(220)
        row.add(self.slider_font)
        self.val_font = CaptionLabel("", host)
        self.val_font.setFixedWidth(56)
        row.add(self.val_font)
        v.addWidget(row)

        row = _Row("悬浮窗透明度", host)
        self.slider_opacity = Slider(Qt.Horizontal, host)
        self.slider_opacity.setRange(*settings_mod.OPACITY_RANGE)
        self.slider_opacity.setFixedWidth(220)
        row.add(self.slider_opacity)
        self.val_opacity = CaptionLabel("", host)
        self.val_opacity.setFixedWidth(56)
        row.add(self.val_opacity)
        v.addWidget(row)

        row = _Row("单次浮窗自动关闭", host)
        self.spin_autoclose = SpinBox(host)
        self.spin_autoclose.setRange(*settings_mod.AUTOCLOSE_RANGE)
        self.spin_autoclose.setMinimumWidth(120)
        self.spin_autoclose.setStyleSheet(SPIN_QSS)
        row.add(self.spin_autoclose)
        row.add(CaptionLabel("秒（0 = 不自动关）", host))
        v.addWidget(row)

        # ---------- 快捷键 ----------
        v.addSpacing(14)
        v.addWidget(self._section("快捷键"))
        self.hotkey_edits: dict[str, HotkeyEdit] = {}
        for action in ("capture", "live", "pause", "stop"):
            row = _Row(ACTION_LABELS.get(action, action), host)
            edit = HotkeyEdit("", host)
            edit.recording.connect(self.recording_changed)
            edit.combo_changed.connect(lambda combo, a=action: self._on_combo(a, combo))
            edit.rejected.connect(self._on_rejected)
            self.hotkey_edits[action] = edit
            row.add(edit)
            reset = PushButton("恢复默认", host)
            reset.setFixedWidth(90)
            reset.clicked.connect(lambda _c=False, a=action: self._reset_one(a))
            row.add(reset)
            v.addWidget(row)

        row = _Row("", host)
        self.btn_reset_all = PushButton("全部恢复默认", host)
        self.btn_reset_all.clicked.connect(self._reset_all)
        row.add(self.btn_reset_all)
        v.addWidget(row)

        # ---------- 性能 ----------
        v.addSpacing(14)
        v.addWidget(self._section("性能"))
        row = _Row("实时抓取间隔", host)
        self.spin_interval = SpinBox(host)
        self.spin_interval.setRange(*settings_mod.LIVE_INTERVAL_RANGE)
        self.spin_interval.setSingleStep(50)
        self.spin_interval.setSuffix(" ms")
        self.spin_interval.setMinimumWidth(140)
        self.spin_interval.setStyleSheet(SPIN_QSS)
        row.add(self.spin_interval)
        v.addWidget(row)

        row = _Row("OCR 线程数", host)
        self.combo_threads = ComboBox(host)
        self.combo_threads.setFixedWidth(150)
        for value, label in ((0, "自动"), (2, "2 线程"), (4, "4 线程"), (6, "6 线程"), (8, "8 线程")):
            self.combo_threads.addItem(label, userData=value)
        row.add(self.combo_threads)
        v.addWidget(row)

        # ---------- 语音翻译 ----------
        v.addSpacing(14)
        v.addWidget(self._section("语音翻译"))
        row = _Row("说话人检测", host)
        self.switch_speaker = SwitchButton(host)
        self.switch_speaker.setOnText("开")
        self.switch_speaker.setOffText("关")
        row.add(self.switch_speaker)
        v.addWidget(row)

        row = _Row("VAD 阈值", host)
        self.spin_vad_thr = QDoubleSpinBox(host)
        self.spin_vad_thr.setRange(*settings_mod.VAD_THRESHOLD_RANGE)
        self.spin_vad_thr.setSingleStep(0.05)
        self.spin_vad_thr.setDecimals(2)
        self.spin_vad_thr.setMinimumWidth(120)
        self.spin_vad_thr.setStyleSheet(SPIN_QSS)
        row.add(self.spin_vad_thr)
        v.addWidget(row)

        row = _Row("静音断句", host)
        self.spin_vad_sil = SpinBox(host)
        self.spin_vad_sil.setRange(*settings_mod.VAD_MIN_SILENCE_RANGE)
        self.spin_vad_sil.setSingleStep(50)
        self.spin_vad_sil.setSuffix(" ms")
        self.spin_vad_sil.setMinimumWidth(140)
        self.spin_vad_sil.setStyleSheet(SPIN_QSS)
        row.add(self.spin_vad_sil)
        v.addWidget(row)

        row = _Row("最长语音段", host)
        self.spin_vad_max = SpinBox(host)
        self.spin_vad_max.setRange(*settings_mod.VAD_MAX_SPEECH_RANGE)
        self.spin_vad_max.setSingleStep(1)
        self.spin_vad_max.setSuffix(" s")
        self.spin_vad_max.setMinimumWidth(140)
        self.spin_vad_max.setStyleSheet(SPIN_QSS)
        row.add(self.spin_vad_max)
        v.addWidget(row)

        # ---------- 其他 ----------
        v.addSpacing(14)
        v.addWidget(self._section("其他"))
        row = _Row("历史最多保留", host)
        self.spin_history = SpinBox(host)
        self.spin_history.setRange(*settings_mod.HISTORY_RANGE)
        self.spin_history.setSingleStep(50)
        self.spin_history.setMinimumWidth(120)
        self.spin_history.setStyleSheet(SPIN_QSS)
        row.add(self.spin_history)
        row.add(CaptionLabel("条", host))
        v.addWidget(row)

        row = _Row("", host)
        self.btn_reset_settings = PushButton("恢复默认设置", host)
        self.btn_reset_settings.clicked.connect(self._reset_settings)
        row.add(self.btn_reset_settings)
        v.addWidget(row)
        v.addStretch(1)

        # 绑定
        self.slider_font.valueChanged.connect(self._on_font)
        self.slider_opacity.valueChanged.connect(self._on_opacity)
        self.spin_autoclose.valueChanged.connect(self._on_autoclose)
        self.spin_history.valueChanged.connect(self._on_history)
        self.combo_threads.currentIndexChanged.connect(lambda _i: self._on_threads())
        self.spin_interval.valueChanged.connect(self._on_interval)
        self.switch_speaker.checkedChanged.connect(self._on_speaker)
        self.spin_vad_thr.valueChanged.connect(self._on_vad_threshold)
        self.spin_vad_sil.valueChanged.connect(self._on_vad_silence)
        self.spin_vad_max.valueChanged.connect(self._on_vad_max)

        self.reload()

    # ---------- 构建 ----------
    @staticmethod
    def _section(title: str) -> QWidget:
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 6, 0, 0)
        v.setSpacing(2)
        v.addWidget(StrongBodyLabel(title, box))
        return box

    # ---------- 同步 ----------
    def reload(self) -> None:
        cfg = self.cfg
        self._syncing = True
        try:
            self.slider_font.setValue(int(cfg.get("font_size")))
            self.val_font.setText(f"{int(cfg.get('font_size'))} px")
            self.slider_opacity.setValue(int(cfg.get("opacity")))
            self.val_opacity.setText(f"{int(cfg.get('opacity'))}%")
            self.spin_autoclose.setValue(int(cfg.get("autoclose_sec")))
            self.spin_history.setValue(int(cfg.get("history_max")))
            self.spin_interval.setValue(int(cfg.get("live_interval_ms")))
            self.switch_speaker.setChecked(bool(cfg.get("speaker_split")))
            self.spin_vad_thr.setValue(float(cfg.get("vad_threshold")))
            self.spin_vad_sil.setValue(int(cfg.get("vad_min_silence_ms")))
            self.spin_vad_max.setValue(int(cfg.get("vad_max_speech_s")))
            want = int(cfg.get("ocr_threads"))
            for i in range(self.combo_threads.count()):
                if self.combo_threads.itemData(i) == want:
                    self.combo_threads.setCurrentIndex(i)
                    break
            mapping = cfg.hotkeys()
            for action, edit in self.hotkey_edits.items():
                edit.set_combo(mapping.get(action, ""))
        finally:
            self._syncing = False

    # ---------- 事件 ----------
    def _on_font(self, value: int) -> None:
        self.val_font.setText(f"{value} px")
        if not self._syncing:
            self.cfg.set("font_size", int(value))

    def _on_opacity(self, value: int) -> None:
        self.val_opacity.setText(f"{value}%")
        if not self._syncing:
            self.cfg.set("opacity", int(value))

    def _on_autoclose(self, value: int) -> None:
        if not self._syncing:
            self.cfg.set("autoclose_sec", int(value))

    def _on_history(self, value: int) -> None:
        if not self._syncing:
            self.cfg.set("history_max", int(value))

    def _on_interval(self, value: int) -> None:
        if not self._syncing:
            self.cfg.set("live_interval_ms", int(value))

    def _on_speaker(self, checked: bool) -> None:
        if not self._syncing:
            self.cfg.set("speaker_split", bool(checked))

    def _on_vad_threshold(self, value: float) -> None:
        if not self._syncing:
            self.cfg.set("vad_threshold", round(float(value), 2))

    def _on_vad_silence(self, value: int) -> None:
        if not self._syncing:
            self.cfg.set("vad_min_silence_ms", int(value))

    def _on_vad_max(self, value: int) -> None:
        if not self._syncing:
            self.cfg.set("vad_max_speech_s", int(value))

    def _on_threads(self) -> None:
        if self._syncing:
            return
        value = self.combo_threads.currentData()
        self.cfg.set("ocr_threads", int(value) if value is not None else 4)

    def _on_combo(self, action: str, combo: str) -> None:
        if self._syncing:
            return
        mapping = self.cfg.hotkeys()
        for other, value in mapping.items():
            if other != action and value and value == combo:
                self._on_rejected(f"该组合键已用于「{ACTION_LABELS.get(other, other)}」")
                self.hotkey_edits[action].set_combo(mapping.get(action, ""))
                return
        self.cfg.set_hotkey(action, combo)
        self.hotkeys_changed.emit(self.cfg.hotkeys())

    def _on_rejected(self, reason: str) -> None:
        try:
            from qfluentwidgets import InfoBar, InfoBarPosition

            InfoBar.warning(
                title="快捷键未生效", content=reason, parent=self,
                position=InfoBarPosition.TOP_RIGHT, duration=2200,
            )
        except Exception:  # noqa: BLE001
            pass

    def _reset_one(self, action: str) -> None:
        default = settings_mod.DEFAULT_HOTKEYS.get(action, "")
        self.hotkey_edits[action].set_combo(default)
        self.cfg.set_hotkey(action, default)
        self.hotkeys_changed.emit(self.cfg.hotkeys())

    def _reset_all(self) -> None:
        self.cfg.reset_hotkeys()
        self.reload()
        self.hotkeys_changed.emit(self.cfg.hotkeys())

    def _reset_settings(self) -> None:
        self.cfg.reset_defaults()
        self.reload()
        self.hotkeys_changed.emit(self.cfg.hotkeys())
