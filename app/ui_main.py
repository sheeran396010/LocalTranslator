# -*- coding: utf-8 -*-
"""主窗口：截图翻译 / 语音翻译 / 历史 / 设置 四页，串起线程、浮窗、快捷键与历史。"""
from __future__ import annotations

import re
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    FluentIcon as FIF,
    FluentWindow,
    InfoBar,
    InfoBarPosition,
    Theme,
    setTheme,
    setThemeColor,
)

import capture
import history as history_mod
import hotkeys as hotkeys_mod
import langs
import layout
import live
import ocr
import paths
import server
import settings as settings_mod
import translate
from cancel import Cancelled
from float_panel import ResultPanel
from overlay import Overlay
from ui_asr import AsrPage
from ui_capture import CapturePage
from ui_history import HistoryPage
from ui_settings import SettingsPage

DEFAULT_PORT = paths.DEFAULT_PORT

# 单实例互斥体句柄：进程存活期间必须一直被引用，否则句柄被回收、互斥体就失效了
_MUTEX = None


# ---------------------------------------------------------------- 后台线程
class Pipeline(QThread):
    """单次框选翻译。"""

    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, image, target, base, cancel=None):
        super().__init__()
        self.image = image
        self.target = target
        self.base = base
        self._cancel = cancel or threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D401
        try:
            t0 = time.perf_counter()
            lines, src_lang = ocr.recognize_auto(self.image)
            if self._cancel.is_set():
                return
            t1 = time.perf_counter()
            paragraphs = layout.merge_paragraphs(lines)
            pairs = translate.translate_paragraphs(
                paragraphs, self.target, self.base, cancel=self._cancel
            )
            if self._cancel.is_set():
                return
            t2 = time.perf_counter()
            self.done.emit(
                {
                    "lines": len(lines),
                    "paragraphs": paragraphs,
                    "pairs": pairs,
                    "src_lang": src_lang,
                    "ocr_ms": (t1 - t0) * 1000,
                    "tr_ms": (t2 - t1) * 1000,
                }
            )
        except Cancelled:
            return
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{e}\n\n{traceback.format_exc(limit=3)}")


class TextTranslate(QThread):
    done = Signal(str, bool)
    failed = Signal(str)

    def __init__(self, text, target, base, cancel=None):
        super().__init__()
        self.text = text
        self.target = target
        self.base = base
        self._cancel = cancel or threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D401
        try:
            # 空行分段；段内单个换行多为排版硬换行，合并成一整段再翻
            paragraphs = []
            for block in re.split(r"\n\s*\n", self.text):
                block = re.sub(r"[ \t]*\n[ \t]*", " ", block).strip()
                if block:
                    paragraphs.append(block)
            pairs = translate.translate_paragraphs(
                paragraphs, self.target, self.base, cancel=self._cancel
            )
            if self._cancel.is_set():
                return
            truncated = any(bool(p.get("truncated")) for p in pairs)
            self.done.emit("\n\n".join(p["dst"] for p in pairs), truncated)
        except Cancelled:
            return
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


class Startup(QThread):
    done = Signal(bool, str)

    def __init__(self, handle, base: str, port: int, cancel=None):
        super().__init__()
        self.handle = handle
        self.base = base
        self.port = port
        self.cancel = cancel or threading.Event()

    def run(self) -> None:  # noqa: D401
        try:
            ok, msg = server.ensure(
                self.base, self.port, handle=self.handle, cancel=self.cancel
            )
        except Exception as e:  # noqa: BLE001
            ok, msg = False, str(e)
        self.done.emit(ok, msg)


# ---------------------------------------------------------------- 主窗口
class MainWindow(FluentWindow):
    def __init__(self, cfg: settings_mod.Settings, base: str = "", port: int = DEFAULT_PORT,
                 port_note: str = ""):
        setTheme(Theme.DARK)
        setThemeColor("#2f6fdb")
        super().__init__()
        self._closing = False
        self.cfg = cfg
        self.base = base or f"http://127.0.0.1:{port}"
        self.port = port
        self._port_note = port_note or ""
        self.setWindowTitle(f"{paths.APP_NAME} {paths.APP_VERSION}")
        self.resize(1000, 700)
        self.setMinimumSize(900, 620)

        self._shot = None
        self._sel_rect: tuple[int, int, int, int] | None = None
        self._overlay: Overlay | None = None
        self._selecting = False
        self._pipe: Pipeline | None = None
        self._text_job: TextTranslate | None = None
        self._text_cancel: threading.Event | None = None
        self._text_seq = 0
        self._text_request_text = ""
        self._text_request_target: str | None = None
        self._startup: Startup | None = None
        self._startup_cancel: threading.Event | None = None
        self._live: live.LiveSession | None = None
        self._paused_live_for_selection = False
        self._server = server.ServerHandle()
        self._single_panel: ResultPanel | None = None
        self._dpr = 1.0
        self._ready = False
        self._syncing = False
        self._mode = ""

        self.store = history_mod.HistoryStore(
            Path(cfg.path).with_name("history.json"), int(cfg.get("history_max"))
        )
        # OCR 线程数要在预热/识别之前生效（默认 4，实测本机最优）
        ocr.set_threads(int(cfg.get("ocr_threads") or 0))

        self.capture_page = CapturePage(self)
        self.asr_page = AsrPage(cfg, self, translate_base=self.base, ensure_translate=self._ensure_translate_service)
        self.history_page = HistoryPage(self.store, self)
        self.settings_page = SettingsPage(cfg, self)
        self.addSubInterface(self.capture_page, FIF.CAMERA, "截图翻译")
        self.addSubInterface(self.asr_page, FIF.MICROPHONE, "语音翻译")
        self.addSubInterface(self.history_page, FIF.HISTORY, "历史")
        self.addSubInterface(self.settings_page, FIF.SETTING, "设置")

        self.hotkeys = hotkeys_mod.HotkeyManager(self)
        self.hotkeys.attach(self)
        self.hotkeys.triggered.connect(self._on_hotkey)
        self.hotkeys.failed.connect(self._on_hotkeys_failed)

        self._fill_combos()
        self._bind_controls()
        self._restore_state()

        QTimer.singleShot(120, self._apply_hotkeys)
        QTimer.singleShot(260, self._start_service)
        QTimer.singleShot(800, self._warmup_ocr)

        self._geo_timer = QTimer(self)
        self._geo_timer.setSingleShot(True)
        self._geo_timer.setInterval(600)
        self._geo_timer.timeout.connect(self._save_geometry)

    # ---------- 初始化 ----------
    def _fill_combos(self) -> None:
        combo = self.capture_page.combo
        combo.addItem("自动判断", userData="auto")
        for code, name in langs.LANGS:
            combo.addItem(name, userData=code)

    def _bind_controls(self) -> None:
        cp = self.capture_page
        cp.capture_requested.connect(self.start_capture)
        cp.live_requested.connect(self.toggle_live)
        cp.translate_requested.connect(self._translate_text)
        cp.btn_clear.clicked.connect(self._clear_text)
        cp.btn_copy.clicked.connect(self._copy_text_result)
        cp.combo.currentIndexChanged.connect(lambda _i: self._on_combo())
        QShortcut(QKeySequence("Ctrl+Return"), cp.txt_in, self._translate_text)

        self.settings_page.hotkeys_changed.connect(self._on_hotkeys_changed)
        self.settings_page.recording_changed.connect(self._on_recording)
        self.cfg.changed.connect(self._on_setting)

    def _restore_state(self) -> None:
        cfg = self.cfg
        self._syncing = True
        combo = self.capture_page.combo
        target = cfg.get("target")
        idx = 0
        for i in range(combo.count()):
            if combo.itemData(i) == target:
                idx = i
                break
        combo.setCurrentIndex(idx)
        self._syncing = False

        geo = cfg.get("window")
        if geo:
            try:
                x, y, w, h = geo
                screen = QGuiApplication.primaryScreen().availableGeometry()
                if (x + 200 > screen.left() and x < screen.right()
                        and y + 100 > screen.top() and y < screen.bottom()):
                    self.setGeometry(x, y, max(900, w), max(620, h))
            except Exception:  # noqa: BLE001
                pass
        # 页面切换必须等窗口显示后再做，构造期 switchTo 会被 FluentWindow 的
        # 初始布局覆盖掉
        self._initial_page = int(cfg.get("page") or 0)

    def _page_target(self, page: int):
        """页签索引 → 页面对象（0 是截图页，默认不切）。"""
        return {1: self.asr_page, 2: self.history_page, 3: self.settings_page}.get(page)

    def restore_page(self) -> None:
        page = getattr(self, "_initial_page", 0)
        target = self._page_target(page)
        if target is None:
            return
        try:
            # 直接切 stackedWidget，绕开 FluentWindow 的滑入动画（窗口刚显示时不可靠）
            self.stackedWidget.setCurrentWidget(target)
        except Exception:  # noqa: BLE001
            try:
                self.switchTo(target)
            except Exception:  # noqa: BLE001
                pass

    # ---------- 设置联动 ----------
    def _on_combo(self) -> None:
        if self._syncing:
            return
        code = self.capture_page.combo.currentData() or "auto"
        self.cfg.set("target", code)

    def _sync_capture_target(self) -> None:
        combo = self.capture_page.combo
        target = self.cfg.get("target")
        self._syncing = True
        try:
            for i in range(combo.count()):
                if combo.itemData(i) == target:
                    combo.setCurrentIndex(i)
                    return
            combo.setCurrentIndex(0)
        finally:
            self._syncing = False

    def _on_setting(self, key: str, value) -> None:
        if key == "target":
            self._sync_capture_target()
        elif key in ("asr_language", "speech_target"):
            self.asr_page.reload_languages()
        elif key == "font_size":
            if self._live is not None:
                self._live.set_font_size(int(value))
            if self._single_panel is not None:
                self._single_panel.set_font_size(int(value))
            self.asr_page.set_font_size(int(value))
        elif key == "opacity":
            if self._live is not None:
                self._live.set_opacity(int(value))
            self.asr_page.set_opacity(int(value))
            if self._single_panel is not None:
                self._single_panel.set_opacity(int(value))
        elif key == "autoclose_sec":
            if self._single_panel is not None:
                self._single_panel.set_autoclose(int(value))
        elif key == "history_max":
            self.store.set_limit(int(value))
        elif key == "ocr_threads":
            ocr.set_threads(int(value))
        elif key == "live_interval_ms":
            if self._live is not None:
                self._live.set_interval(int(value))

    # ---------- 启动任务 ----------
    def _apply_hotkeys(self) -> None:
        # 失败会通过 failed 信号回来，这里不重复处理
        if self._closing:
            return
        self.hotkeys.apply(self.cfg.hotkeys())

    def _ensure_translate_service(self, cancel=None) -> tuple[bool, str]:
        """语音翻译开始前确保翻译模型也已加载（重新拉起 → 同时加载两个模型）。"""
        try:
            return server.ensure(
                self.base, self.port, handle=self._server, cancel=cancel
            )
        except Exception as e:  # noqa: BLE001
            return False, str(e)

    def _on_recording(self, recording: bool) -> None:
        # 录制组合键时先注销全局热键，否则按下的组合会被当成操作触发
        if recording:
            self.hotkeys.stop()
        else:
            QTimer.singleShot(120, self._apply_hotkeys)

    def _on_hotkeys_changed(self, mapping: dict) -> None:
        problems = self.hotkeys.apply(mapping)
        if not problems:
            self._toast("快捷键已更新")

    def _on_hotkeys_failed(self, problems) -> None:
        if not problems:
            return
        labels = {"capture": "框选翻译", "live": "实时翻译",
                  "pause": "暂停", "stop": "退出实时"}
        if isinstance(problems, dict):
            pairs = list(problems.items())
        else:
            pairs = [(str(a), "") for a in problems]
        detail = "、".join(
            f"{labels.get(a, a)}（{reason}）" if reason else labels.get(a, a)
            for a, reason in pairs
        )
        self._toast("快捷键不可用", detail, error=True)

    def _on_hotkey(self, action: str) -> None:
        # 框选遮罩打开或正在准备抓屏时，热键不应再叠加新的选择/会话
        if self._closing or self._selecting or self._overlay is not None:
            return
        if action == "capture":
            self.start_capture()
        elif action == "live":
            self.toggle_live()
        elif action == "pause":
            self.toggle_live_pause()
        elif action == "stop":
            self.stop_live()

    def _start_service(self) -> None:
        if self._closing:
            return
        self._startup_cancel = threading.Event()
        self._startup = Startup(
            self._server, self.base, self.port, cancel=self._startup_cancel
        )
        self._startup.done.connect(self._on_service)
        self._startup.start()

    def _on_service(self, ok: bool, msg: str) -> None:
        if self._closing:
            return
        self._ready = ok
        if ok:
            self.capture_page.set_service("ok", "● 服务就绪")
        elif msg == "已取消":
            return
        else:
            self.capture_page.set_service("err", "● 服务异常")
            self._toast("推理服务不可用", msg, error=True)

    def _warmup_ocr(self) -> None:
        if self._closing:
            return

        def run():
            try:
                ocr.warmup()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=run, daemon=True).start()

    # ---------- 提示 ----------
    def _toast(self, title: str, content: str = "", error: bool = False) -> None:
        try:
            fn = InfoBar.error if error else InfoBar.success
            fn(title=title, content=content, parent=self,
               position=InfoBarPosition.TOP_RIGHT, duration=1800)
        except Exception:  # noqa: BLE001
            pass

    def _warn(self, title: str, content: str = "") -> None:
        try:
            InfoBar.warning(
                title=title, content=content, parent=self,
                position=InfoBarPosition.TOP_RIGHT, duration=4200,
            )
        except Exception:  # noqa: BLE001
            pass

    # ---------- 截图 / 实时 ----------
    def start_capture(self) -> None:
        self._begin_selection("single")

    def toggle_live(self) -> None:
        if self._closing or self._selecting or self._overlay is not None:
            return
        if self._live is not None:
            self.stop_live()
            return
        self._begin_selection("live")

    def _begin_selection(self, mode: str) -> None:
        if self._closing or self._selecting or self._overlay is not None:
            return
        if self._pipe is not None and self._pipe.isRunning():
            return
        self._mode = mode
        self._selecting = True
        self._close_single_panel()
        self._paused_live_for_selection = False
        if mode == "single" and self._live is not None and not self._live.is_paused():
            self._live.pause("单次框选")
            self._paused_live_for_selection = True

        self.hide()
        QTimer.singleShot(180, self._do_capture)

    def _do_capture(self) -> None:
        if self._closing or not self._selecting:
            return
        try:
            self._shot = capture.grab_primary()
        except Exception as e:  # noqa: BLE001
            self._selecting = False
            self.show()
            self._toast("抓屏失败", str(e), error=True)
            self._resume_live()
            return
        try:
            dpr = QGuiApplication.primaryScreen().devicePixelRatio()
            self._dpr = dpr or 1.0
            overlay = Overlay(self._shot, self._dpr)
        except Exception as e:  # noqa: BLE001
            self._selecting = False
            self.show()
            self._toast("打开框选失败", str(e), error=True)
            self._resume_live()
            return
        self._overlay = overlay
        overlay.selected.connect(self._on_selected)
        overlay.canceled.connect(self._on_canceled)
        self._selecting = False
        overlay.show()

    def _on_canceled(self) -> None:
        self._overlay = None
        self._selecting = False
        if not self._closing:
            self.show()
        self._resume_live()

    def _on_selected(self, box) -> None:
        self._overlay = None
        self._selecting = False
        self._sel_rect = tuple(int(v) for v in box)
        if self._closing:
            return
        if self._mode == "live":
            self._start_live(self._sel_rect)
            return

        img = capture.crop(self._shot, self._sel_rect)
        self.show()
        self.raise_()
        cp = self.capture_page
        cp.btn_capture.setEnabled(False)
        self._pipe = Pipeline(
            img, self._current_target(), self.base, cancel=threading.Event()
        )
        self._pipe.done.connect(self._on_done)
        self._pipe.failed.connect(self._on_failed)
        self._pipe.start()

    def _start_live(self, box) -> None:
        self.hide()
        session = live.LiveSession(
            box,
            self._dpr,
            self._current_target(),
            self.base,
            int(self.cfg.get("opacity") or 60),
            int(self.cfg.get("font_size") or 17),
            tuple(self.cfg.get("live_size") or ()) or None,
            interval_ms=int(self.cfg.get("live_interval_ms") or 500),
        )
        self._live = session
        session.finished.connect(
            lambda s=session: self._on_live_finished(s)
        )
        session.size_changed.connect(
            lambda w, h: self.cfg.set("live_size", [int(w), int(h)])
        )
        session.start()
        self.capture_page.btn_live.setText("停止实时")

    def toggle_live_pause(self) -> None:
        if self._live is None:
            return
        self._live.toggle_pause()

    def _resume_live(self) -> None:
        paused_by_us = self._paused_live_for_selection
        self._paused_live_for_selection = False
        if self._closing or not paused_by_us:
            return
        if self._live is not None and self._live.is_paused():
            self._live.resume()

    def stop_live(self) -> None:
        if self._live is None:
            return
        session, self._live = self._live, None
        session.stop()

    def _on_live_finished(self, session=None) -> None:
        if session is not None and self._live is session:
            self._live = None
            self._paused_live_for_selection = False
        if self._closing:
            return
        self.capture_page.btn_live.setText("实时翻译")
        if not self._selecting and self._overlay is None:
            self.show()
            self.raise_()

    # ---------- 单次结果 ----------
    def _on_done(self, r: dict) -> None:
        if self._closing:
            return
        self.capture_page.btn_capture.setEnabled(True)
        pairs = r.get("pairs") or []
        if not pairs:
            self._toast("没有识别到文字")
            self._resume_live()
            return

        self._show_single_panel(r)
        self.store.add(
            history_mod.make_record(
                pairs, r.get("src_lang", ""), r.get("ocr_ms", 0.0),
                r.get("tr_ms", 0.0), r.get("lines", 0),
            )
        )
        self._resume_live()

    def _show_single_panel(self, r: dict) -> None:
        pairs = r.get("pairs") or []
        pair = ""
        if pairs:
            pair = f"{langs.label(pairs[0].get('src_lang', ''))} → {langs.label(pairs[0].get('tgt_lang', ''))}"
        src = "\n\n".join(p.get("src", "") for p in pairs)
        dst = "\n\n".join(p.get("dst", "") for p in pairs)

        if self._single_panel is not None:
            panel, self._single_panel = self._single_panel, None
            panel.blockSignals(True)
            panel.close()

        panel = ResultPanel(
            mode="single",
            opacity=int(self.cfg.get("opacity") or 60),
            font_size=int(self.cfg.get("font_size") or 17),
            autoclose_sec=int(self.cfg.get("autoclose_sec") or 0),
        )
        panel.set_pair(pair)
        panel.set_source(src)
        panel.set_text(dst)
        if self._sel_rect:
            panel.move_near(self._sel_rect, self._dpr)
        panel.closed.connect(lambda: self._forget_single_panel(panel))
        panel.show()
        self._single_panel = panel

    def _forget_single_panel(self, panel) -> None:
        if self._single_panel is panel:
            self._single_panel = None

    def _close_single_panel(self) -> None:
        if self._single_panel is not None:
            panel, self._single_panel = self._single_panel, None
            panel.blockSignals(True)
            panel.close()

    def _on_failed(self, msg: str) -> None:
        if self._closing:
            return
        self.capture_page.btn_capture.setEnabled(True)
        first = msg.splitlines()[0] if msg else "未知错误"
        self._toast("翻译失败", first, error=True)
        self._resume_live()

    # ---------- 文本翻译 ----------
    def _translate_text(self) -> None:
        cp = self.capture_page
        text = cp.txt_in.toPlainText().strip()
        if self._text_job is not None and self._text_job.isRunning():
            # 翻译中再点一次 = 取消；按钮此时显示「取消」
            if self._text_cancel is not None:
                self._text_cancel.set()
            return
        if not text:
            return
        self._text_seq += 1
        seq = self._text_seq
        self._text_request_text = text
        self._text_request_target = self._current_target()
        self._text_cancel = threading.Event()
        cp.set_translating(True)
        self._text_job = TextTranslate(
            text, self._text_request_target, self.base, cancel=self._text_cancel
        )
        self._text_job.done.connect(
            lambda dst, truncated, s=seq: self._on_text_done(s, dst, truncated)
        )
        self._text_job.failed.connect(
            lambda msg, s=seq: self._on_text_failed(s, msg)
        )
        self._text_job.finished.connect(
            lambda s=seq: self._on_text_thread_finished(s)
        )
        self._text_job.start()

    def _on_text_done(self, seq: int, dst: str, truncated: bool) -> None:
        if self._closing or seq != self._text_seq:
            return
        cp = self.capture_page
        current_text = cp.txt_in.toPlainText().strip()
        if (current_text != self._text_request_text
                or self._current_target() != self._text_request_target):
            self._toast("原文或目标语言已变化", "本次译文已忽略，请重新翻译", error=True)
            return
        cp.txt_out.setPlainText(dst)
        if truncated:
            self._warn(
                "译文可能被截断",
                "长文本已自动分段，仍有部分译文达到生成上限；建议再缩短段落或分批翻译。",
            )

    def _on_text_failed(self, seq: int, msg: str) -> None:
        if self._closing or seq != self._text_seq:
            return
        self._toast("翻译失败", msg.splitlines()[0] if msg else "", error=True)

    def _on_text_thread_finished(self, seq: int) -> None:
        if self._closing or seq != self._text_seq:
            return
        self.capture_page.set_translating(False)

    def _clear_text(self) -> None:
        cp = self.capture_page
        if self._text_job is not None and self._text_job.isRunning():
            if self._text_cancel is not None:
                self._text_cancel.set()
        cp.txt_in.clear()
        cp.txt_out.clear()

    def _copy_text_result(self) -> None:
        text = self.capture_page.txt_out.toPlainText().strip()
        if not text:
            return
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(text)
        self._toast("已复制")


    # ---------- 持久化 ----------
    def _current_target(self) -> str | None:
        code = self.cfg.get("target")
        return None if code == "auto" else code

    def _save_geometry(self) -> None:
        g = self.geometry()
        self.cfg.set("window", [g.x(), g.y(), g.width(), g.height()], save=True)

    def moveEvent(self, ev) -> None:  # noqa: N802
        super().moveEvent(ev)
        timer = getattr(self, "_geo_timer", None)
        if timer is not None:
            timer.start()

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        timer = getattr(self, "_geo_timer", None)
        if timer is not None:
            timer.start()

    def _save_page(self) -> None:
        try:
            current = self.stackedWidget.currentWidget()
            if current is self.asr_page:
                page = 1
            elif current is self.history_page:
                page = 2
            elif current is self.settings_page:
                page = 3
            else:
                page = 0
            self.cfg.set("page", page)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _join_thread(thread, timeout_ms: int = 5000) -> None:
        """先请求取消再等待；只有等待超时这种异常路径才使用 terminate 兜底。"""
        if thread is None:
            return
        try:
            cancel = getattr(thread, "cancel", None)
            if callable(cancel):
                cancel()
            if thread.isRunning() and not thread.wait(timeout_ms):
                thread.terminate()
                thread.wait(1000)
        except Exception:  # noqa: BLE001
            pass

    def closeEvent(self, ev) -> None:  # noqa: N802
        self._closing = True
        self.hotkeys.stop()
        self._selecting = False
        if self._overlay is not None:
            overlay, self._overlay = self._overlay, None
            overlay.blockSignals(True)
            overlay.close()
        self._close_single_panel()
        if self._startup_cancel is not None:
            self._startup_cancel.set()
        self._join_thread(self._pipe)
        self._join_thread(self._text_job)
        if self._live is not None:
            session, self._live = self._live, None
            session.stop()
        self.asr_page.shutdown()
        # 等翻译服务的启动线程退出，避免退出时 QThread 仍在运行
        if self._startup is not None and self._startup.isRunning():
            if not self._startup.wait(5000):
                self._startup.terminate()
                self._startup.wait(1000)
        # 启动线程可能恰在 stop 之后拉起进程，所以等待结束后再停一次
        self._server.stop()
        live.wait_for_workers(2.0)
        self._save_geometry()
        self._save_page()
        self.cfg.save()
        super().closeEvent(ev)


# ---------------------------------------------------------------- 单实例 / 入口
def _find_app_window(hwnd_out: list) -> None:
    """枚举顶层窗口，找出标题以 APP_NAME 开头的那个（版本号变了也能认出来）。"""
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.EnumWindows.argtypes = [
        ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM
    ]
    u32.EnumWindows.restype = wintypes.BOOL
    u32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    u32.GetWindowTextLengthW.restype = ctypes.c_int
    u32.GetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    u32.GetWindowTextW.restype = ctypes.c_int
    u32.IsWindowVisible.argtypes = [wintypes.HWND]
    u32.IsWindowVisible.restype = wintypes.BOOL

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        n = u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value.startswith(paths.APP_NAME):
            hwnd_out.append((hwnd, bool(u32.IsWindowVisible(hwnd))))
            return False
        return True

    u32.EnumWindows(_cb, 0)


def _focus_running_window(timeout: float = 3.0) -> None:
    """把已经在跑的那个窗口叫到前面；实在找不到就告诉用户一声。"""
    try:
        import ctypes
        from ctypes import wintypes

        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.ShowWindow.restype = wintypes.BOOL
        u32.SetForegroundWindow.argtypes = [wintypes.HWND]
        u32.SetForegroundWindow.restype = wintypes.BOOL
        u32.MessageBoxW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        u32.MessageBoxW.restype = ctypes.c_int

        end = time.time() + timeout
        while time.time() < end:
            found: list = []
            _find_app_window(found)
            if found:
                hwnd, visible = found[0]
                if visible:
                    u32.ShowWindow(hwnd, 9)          # SW_RESTORE
                    u32.SetForegroundWindow(hwnd)
                return
            time.sleep(0.1)
        u32.MessageBoxW(
            None,
            "程序已经在运行，但没找到它的窗口（可能正在框选或已最小化到后台）。",
            paths.APP_NAME,
            0x40,
        )
    except Exception:  # noqa: BLE001
        pass


def _acquire_single_instance() -> bool:
    """抢占单实例互斥体。已有实例在跑则唤起它并返回 False。"""
    global _MUTEX
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, ctypes.c_wchar_p]
        k32.CreateMutexW.restype = ctypes.c_void_p

        handle = k32.CreateMutexW(None, False, "LocalTranslator_SingleInstance")
        if not handle:
            return True
        if ctypes.get_last_error() != 183:   # ERROR_ALREADY_EXISTS
            _MUTEX = handle
            return True
    except Exception:  # noqa: BLE001
        return True

    _focus_running_window()
    return False


def run_gui() -> int:
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication as _QApp

    if not _acquire_single_instance():
        return 0

    app = _QApp(sys.argv)
    app.setApplicationName(paths.APP_NAME)
    icon_file = paths.app_icon_file()
    if icon_file is not None:
        app.setWindowIcon(QIcon(str(icon_file)))
    cfg = settings_mod.Settings()

    port, port_note = server.resolve_port(DEFAULT_PORT)
    base = f"http://127.0.0.1:{port}"

    win = MainWindow(cfg, base, port, port_note)
    try:
        win.stackedWidget.currentChanged.connect(lambda _i: win._save_page())
    except Exception:  # noqa: BLE001
        pass
    win.show()
    QTimer.singleShot(0, win.restore_page)
    return app.exec()
