# -*- coding: utf-8 -*-
"""语音翻译页：采集电脑声音 → 本地语音识别 → 本地翻译 → 结果显示在浮窗里。

界面上只有功能标签（语言选择、开始/停止翻译），不放操作提示文字。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    PrimaryPushButton,
)

import asr
import langs
import speech
from float_panel import ResultPanel
from ui_capture import PILL_STYLE

# 浮窗显示节流：每条结果至少停留这么久再替换；积压时只保留最新一条
# （过期中间译文直接跳过，不排队慢慢播放；上一句仍由 _prev_text 提供）
MIN_SHOW_INTERVAL = 0.7
MAX_QUEUED_LINES = 1

# 识别语言：语音模型（Cohere Transcribe 2.0）支持的语言，挑常用的放出来
# 不做自动判断：识别就按这里选的来（模型不支持俄语；俄语只在"目标语言"里可选）
SOURCE_LANGS: list[tuple[str, str]] = [
    ("zh", "中文"),
    ("en", "English"),
    ("ja", "日本語"),
    ("fr", "Français"),
    ("es", "Español"),
    ("de", "Deutsch"),
    ("ko", "한국어"),
]


class _Startup(QThread):
    done = Signal(bool, str)

    def __init__(self, ensure_translate, asr_server: asr.AsrServer, cancel=None):
        super().__init__()
        self.ensure_translate = ensure_translate
        self.server = asr_server
        self.cancel = cancel

    def _canceled(self) -> bool:
        return self.cancel is not None and self.cancel.is_set()

    def run(self) -> None:  # noqa: D401
        try:
            if self._canceled():
                self.done.emit(False, "已取消")
                return
            if self.ensure_translate is not None:
                ok, msg = self.ensure_translate(self.cancel)
                if not ok:
                    self.done.emit(False, msg)
                    return
            if self._canceled():
                self.done.emit(False, "已取消")
                return
            ok2, msg2 = self.server.ensure(cancel=self.cancel)
        except Exception as e:  # noqa: BLE001
            ok2, msg2 = False, str(e)
        self.done.emit(ok2, msg2)


class AsrPage(QWidget):
    def __init__(self, cfg, parent=None, translate_base: str = "", ensure_translate=None):
        super().__init__(parent)
        self.cfg = cfg
        self.translate_base = translate_base
        self.ensure_translate = ensure_translate
        self.setObjectName("asrPage")

        self._server = asr.AsrServer()
        self._worker: speech.SpeechWorker | None = None
        self._retired: list[speech.SpeechWorker] = []
        self._startup: _Startup | None = None
        self._panel: ResultPanel | None = None
        self._prev_text = ""          # 浮窗里的"上一句"（都放正文，不用上方小字）
        self._lines: list[tuple[str, str]] = []   # 等着显示的段（节流队列）
        self._last_show = 0.0
        self._cancel = None           # threading.Event：取消正在进行的模型加载
        self._state = "idle"          # idle | starting | stopping | translating
        self._syncing_lang = False

        v = QVBoxLayout(self)
        v.setContentsMargins(26, 18, 26, 16)
        v.setSpacing(12)

        # 顶栏：识别语言 + 目标语言 + 状态
        top = QHBoxLayout()
        top.setSpacing(10)
        self.src_label = CaptionLabel("识别语言", self)
        self.combo_src = ComboBox(self)
        self.combo_src.setMinimumWidth(140)
        self.tgt_label = CaptionLabel("目标语言", self)
        self.combo_tgt = ComboBox(self)
        self.combo_tgt.setMinimumWidth(140)
        top.addWidget(self.src_label)
        top.addWidget(self.combo_src)
        top.addSpacing(8)
        top.addWidget(self.tgt_label)
        top.addWidget(self.combo_tgt)
        top.addStretch(1)
        # 语音模型在点击「开始翻译」后才加载，初始状态不能显示「就绪」
        self.pill = CaptionLabel("● 未加载", self)
        self.pill.setStyleSheet(PILL_STYLE["wait"])
        top.addWidget(self.pill, 0, Qt.AlignVCenter)
        v.addLayout(top)

        # 操作行
        row = QHBoxLayout()
        row.setSpacing(10)
        self.btn_start = PrimaryPushButton(FIF.MICROPHONE, "开始翻译", self)
        self.btn_start.setMinimumHeight(40)
        row.addWidget(self.btn_start, 1)
        v.addLayout(row)
        v.addStretch(1)

        for code, name in SOURCE_LANGS:
            self.combo_src.addItem(name, userData=code)
        for code, name in langs.LANGS:
            self.combo_tgt.addItem(name, userData=code)

        self._select(self.combo_src, str(cfg.get("asr_language") or "zh"), "zh")
        self._select(self.combo_tgt, str(cfg.get("speech_target") or "zh"), "zh")

        self.combo_src.currentIndexChanged.connect(self._on_language)
        self.combo_tgt.currentIndexChanged.connect(self._on_language)
        self.btn_start.clicked.connect(self._toggle)

        self._poll = QTimer(self)
        self._poll.setInterval(300)
        self._poll.timeout.connect(self._on_poll)

        self._pace = QTimer(self)
        self._pace.setInterval(200)
        self._pace.timeout.connect(self._pump_lines)

    # ---------- 基础 ----------
    @staticmethod
    def _select(combo: ComboBox, code: str, default: str) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == code:
                combo.setCurrentIndex(i)
                return
        for i in range(combo.count()):
            if combo.itemData(i) == default:
                combo.setCurrentIndex(i)
                return

    def _set_pill(self, state: str, text: str) -> None:
        self.pill.setText(text)
        self.pill.setStyleSheet(PILL_STYLE.get(state, PILL_STYLE["wait"]))

    def _busy(self) -> bool:
        return self._state != "idle"

    def _set_controls_enabled(self, enabled: bool) -> None:
        self.combo_src.setEnabled(enabled)
        self.combo_tgt.setEnabled(enabled)

    def _notify(self, title: str, content: str) -> None:
        try:
            InfoBar.error(title=title, content=content, parent=self,
                          position=InfoBarPosition.TOP_RIGHT, duration=4000)
        except Exception:  # noqa: BLE001
            pass

    def _on_language(self) -> None:
        if self._syncing_lang or self._busy():
            return
        self.cfg.set("asr_language", str(self.combo_src.currentData() or "zh"))
        self.cfg.set("speech_target", str(self.combo_tgt.currentData() or "zh"))

    def reload_languages(self) -> None:
        """设置被外部重置（例如“恢复默认设置”）后同步两个下拉框。"""
        self._syncing_lang = True
        try:
            self._select(self.combo_src, str(self.cfg.get("asr_language") or "zh"), "zh")
            self._select(self.combo_tgt, str(self.cfg.get("speech_target") or "zh"), "zh")
        finally:
            self._syncing_lang = False

    def _pair_text(self, src: str) -> str:
        source = str(self.combo_src.currentData() or "zh")
        source_text = langs.NAME.get(source, source)
        target_text = langs.NAME.get(str(self.combo_tgt.currentData() or "zh"), "")
        return f"{source_text} → {target_text}"

    # ---------- 开始 / 停止 ----------
    def _toggle(self) -> None:
        if self._state == "idle":
            self._begin()
        elif self._state == "starting":
            self._cancel_start()
        elif self._state == "translating":
            self._stop_all()

    def _begin(self) -> None:
        # 上一次启动线程还没完全退出时不要叠一个（QThread 析构会崩）
        if self._startup is not None and self._startup.isRunning():
            return
        self._state = "starting"
        self._cancel = threading.Event()
        self._set_controls_enabled(False)
        self.btn_start.setEnabled(True)       # 加载中也可点「停止翻译」取消
        self.btn_start.setText("停止翻译")
        self._set_pill("wait", "● 加载模型")
        self._startup = _Startup(self.ensure_translate, self._server, self._cancel)
        self._startup.done.connect(self._on_server)
        self._startup.start()

    def _cancel_start(self) -> None:
        """加载模型时点「停止翻译」：让启动线程尽快退出并卸载语音模型。"""
        if self._startup is None or not self._startup.isRunning():
            # 启动线程已经结束：直接收尾，别卡在「停止中」
            self._server.stop()
            self._state = "idle"
            self._cancel = None
            self._close_panel_quiet()
            self._reset_idle()
            return
        self._state = "stopping"
        if self._cancel is not None:
            self._cancel.set()
        self.btn_start.setEnabled(False)
        self.btn_start.setText("停止中…")
        self._set_pill("wait", "● 停止中")

    def _close_panel_quiet(self) -> None:
        panel, self._panel = self._panel, None
        if panel is not None:
            panel.blockSignals(True)
            panel.close()

    def _reset_idle(self) -> None:
        self._set_controls_enabled(True)
        self.btn_start.setEnabled(True)
        self.btn_start.setText("开始翻译")
        # 空闲时 ASR 模型已卸载（或尚未加载），不能显示「就绪」
        self._set_pill("wait", "● 未加载")

    def _on_server(self, ok: bool, msg: str) -> None:
        try:
            self._handle_server_result(ok, msg)
        except Exception as e:  # noqa: BLE001
            # 任何启动阶段的异常都要把状态收回来，否则界面会卡在「加载模型」
            self._poll.stop()
            self._server.stop()
            self._state = "idle"
            self._cancel = None
            self._close_panel_quiet()
            self._reset_idle()
            self._notify("语音翻译启动失败", str(e))

    def _handle_server_result(self, ok: bool, msg: str) -> None:
        if self._state == "stopping" or (self._cancel is not None and self._cancel.is_set()):
            # 加载途中被「停止翻译」取消：迟到的结果作废，确保模型没留在内存里
            self._server.stop()
            self._state = "idle"
            self._cancel = None
            self._reset_idle()
            return
        if self._state != "starting":
            self._server.stop()
            return
        if not ok:
            self._state = "idle"
            self._cancel = None
            self._set_controls_enabled(True)
            self.btn_start.setEnabled(True)
            self.btn_start.setText("开始翻译")
            self._set_pill("err", "● 模型未就绪")
            self._notify("语音翻译启动失败", msg)
            return
        self._open_panel()
        self._worker = speech.SpeechWorker(
            self._server.base, self.translate_base,
            str(self.combo_src.currentData() or "zh"),
            str(self.combo_tgt.currentData() or "zh"),
            vad_threshold=float(self.cfg.get("vad_threshold") or 0.5),
            min_silence_ms=int(self.cfg.get("vad_min_silence_ms") or 450),
            max_speech_s=float(self.cfg.get("vad_max_speech_s") or 12),
            speaker_split=bool(self.cfg.get("speaker_split")),
            log_path=Path(self.cfg.path).with_name("speech_sessions.jsonl"),
        )
        self._worker.segment.connect(
            lambda src, dst, w=self._worker: self._on_segment(src, dst, w)
        )
        self._worker.failed.connect(
            lambda msg, w=self._worker: self._on_failed(msg, w)
        )
        self._worker.start()
        self._state = "translating"
        self._cancel = None
        self.btn_start.setEnabled(True)
        self.btn_start.setText("停止翻译")
        self._set_pill("wait", "● 翻译中")
        self._poll.start()

    def _open_panel(self) -> None:
        self._panel = ResultPanel(
            mode="live",
            opacity=int(self.cfg.get("opacity") or 60),
            font_size=int(self.cfg.get("font_size") or 17),
            autoclose_sec=0,
            size=tuple(self.cfg.get("live_size") or ()) or None,
        )
        self._panel.closed.connect(self._on_panel_closed)
        self._panel.resized.connect(self._on_panel_resized)
        self._panel.set_pair("语音")
        self._prev_text = ""
        self._lines.clear()
        self._last_show = 0.0
        self._pace.stop()
        screen = QGuiApplication.primaryScreen().availableGeometry()
        pw, ph = self._panel.width(), self._panel.height()
        left = screen.x() + screen.width() - pw - 24
        top = screen.y() + 80
        self._panel.setGeometry(int(left), int(top), int(pw), int(ph))
        self._panel.show()

    def _on_panel_resized(self, w: int, h: int) -> None:
        self.cfg.set("live_size", [int(w), int(h)])

    def _on_panel_closed(self) -> None:
        # 用户点了浮窗右上角 ×：等同于停止翻译（卸载语音模型）
        if self._state == "translating":
            self._stop_all(close_panel=False)

    def _stop_all(self, close_panel: bool = True) -> None:
        self._poll.stop()
        self._pace.stop()
        self._lines.clear()
        self._state = "idle"
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.stop()
            # 先取消 HTTP 调用，再卸载语音服务（服务退出也会立刻打断卡住的转写请求）
            self._server.stop()
            self._retire(worker)
        else:
            self._server.stop()         # 卸载语音模型
        panel, self._panel = self._panel, None
        if panel is not None:
            panel.blockSignals(True)
            if close_panel:
                panel.close()
        self._reset_idle()

    def _retire(self, worker: speech.SpeechWorker) -> None:
        if worker in self._retired:
            return
        if not worker.isRunning():
            return
        worker.finished.connect(lambda w=worker: self._forget_retired(w))
        if worker.isRunning():
            self._retired.append(worker)

    def _forget_retired(self, worker: speech.SpeechWorker) -> None:
        if worker in self._retired:
            self._retired.remove(worker)

    def _on_poll(self) -> None:
        if self._state != "translating":
            self._poll.stop()
            return
        panel = self._panel
        worker = self._worker
        if panel is None or worker is None:
            return
        if not worker.isRunning():
            self._stop_all()

    # ---------- 结果 ----------
    def _on_segment(self, src: str, dst: str, worker=None) -> None:
        """收到一段译文：进节流队列，由 _pump_lines 按最小间隔显示（自动覆盖）。

        传入 worker 时只接受当前会话的结果，防止已停止/已重启的旧 worker
        迟到信号污染新会话。
        """
        if worker is not None and worker is not self._worker:
            return
        dst = (dst or "").strip()
        if not dst or self._panel is None:
            return
        self._lines.append((src, dst))
        if len(self._lines) > MAX_QUEUED_LINES:
            self._lines = self._lines[-MAX_QUEUED_LINES:]
        self._pump_lines()

    def _pump_lines(self) -> None:
        """节流：每条至少停留 MIN_SHOW_INTERVAL，太快来的排队/丢旧的。"""
        panel = self._panel
        if panel is None:
            self._lines.clear()
            self._pace.stop()
            return
        if not self._lines:
            self._pace.stop()
            return
        wait = MIN_SHOW_INTERVAL - (time.monotonic() - self._last_show)
        if wait > 0:
            if not self._pace.isActive():
                self._pace.start()
            return
        src, dst = self._lines.pop(0)
        self._show_line(src, dst)
        self._last_show = time.monotonic()
        if self._lines:
            self._pace.start()
        else:
            self._pace.stop()

    def _show_line(self, src: str, dst: str) -> None:
        """浮窗正文两行：上一句 + 最新一句（不用上方小字/白线）。"""
        panel = self._panel
        if panel is None:
            return
        panel.set_pair(self._pair_text(src))
        panel.set_status("")
        panel.set_prev("")
        prev = self._prev_text
        panel.set_two_lines(prev, dst)
        self._prev_text = dst

    def _on_failed(self, msg: str, worker=None) -> None:
        if worker is not None and worker is not self._worker:
            return
        panel = self._panel
        if panel is not None and not panel.status_text():
            panel.set_status("翻译失败")

    # ---------- 设置联动 ----------
    def set_font_size(self, px: int) -> None:
        if self._panel is not None:
            self._panel.set_font_size(int(px))

    def set_opacity(self, pct: int) -> None:
        if self._panel is not None:
            self._panel.set_opacity(int(pct))

    # ---------- 关闭 ----------
    def shutdown(self) -> None:
        if self._state in ("starting", "stopping"):
            if self._cancel is not None:
                self._cancel.set()
            self._state = "idle"
            self._server.stop()           # 正在加载的语音模型也要卸载
        if self._worker is not None or self._server.port is not None:
            self._stop_all()
        try:
            self._server.stop()
        except Exception:  # noqa: BLE001
            pass
        if self._startup is not None and self._startup.isRunning():
            if not self._startup.wait(5000):
                self._startup.terminate()
                self._startup.wait(1000)
        deadline = time.monotonic() + 5.0
        for worker in list(self._retired):
            left = max(0.0, deadline - time.monotonic())
            try:
                if worker.isRunning() and left > 0:
                    worker.wait(int(left * 1000))
                if worker.isRunning():
                    worker.terminate()
                    worker.wait(1000)
            except Exception:  # noqa: BLE001
                pass
