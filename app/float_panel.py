# -*- coding: utf-8 -*-
"""结果浮窗：框选翻译和实时翻译共用。

设计要点：
  · 半透明自绘背景，透明度由设置页控制
  · 顶部一条可拖动区域，右边只有「复制」和「关闭」两个按钮
  · 不显示任何操作提示 / 状态文字；实时暂停只用边框颜色表示
  · 框选翻译：出现在框选区附近；实时翻译：盖在监听区上方并从截屏中排除
"""
from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QPoint, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QPainter,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

WDA_EXCLUDEFROMCAPTURE = 0x00000011

PANEL_MIN_W, PANEL_MIN_H = 320, 160
PANEL_MAX_W = 1200

PANEL_QSS = """
QLabel#pair { color:#cfd6df; font-size:12px; font-weight:600; }
QLabel#sub  { color:#9aa3ad; font-size:12px; }
QLabel#status { color:#9aa0a6; font-size:11px; }
QPushButton#act {
    background:rgba(255,255,255,0.09); color:#dfe4ea; border:none;
    border-radius:6px; font-size:12px; padding:0px 8px;
}
QPushButton#act:hover { background:rgba(255,255,255,0.20); color:#fff; }
QPushButton#close {
    background:rgba(255,255,255,0.08); color:#cfd3da; border:none;
    border-radius:6px; font-size:14px; padding:0px;
}
QPushButton#close:hover { background:rgba(220,80,80,0.55); color:#fff; }
QFrame#line { background: rgba(255,255,255,26); max-height:1px; }
QSizeGrip { background: transparent; width:14px; height:14px; }
QPlainTextEdit#body {
    background:transparent; border:none; color:#f2f5f8;
    selection-background-color:#2f6fdb;
}
"""


def _exclude_from_capture(widget: QWidget) -> bool:
    """让窗口从屏幕捕获中消失（Win10 2004+）。失败返回 False。"""
    if sys.platform != "win32":
        return False
    try:
        return bool(
            ctypes.windll.user32.SetWindowDisplayAffinity(
                int(widget.winId()), WDA_EXCLUDEFROMCAPTURE
            )
        )
    except Exception:  # noqa: BLE001
        return False


class _DragBar(QWidget):
    """顶部拖动区：按住空白处可移动整个浮窗。"""

    def __init__(self, panel: "ResultPanel"):
        super().__init__(panel)
        self.panel = panel
        self._drag: QPoint | None = None
        self.setCursor(Qt.SizeAllCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.label = QLabel("", self)
        self.label.setObjectName("pair")
        lay.addWidget(self.label)
        lay.addStretch(1)

    def set_text(self, text: str) -> None:
        self.label.setText(text or "")

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == Qt.LeftButton:
            self._drag = ev.globalPosition().toPoint() - self.panel.frameGeometry().topLeft()

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        if self._drag is not None:
            self.panel.move(ev.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        self._drag = None


class ResultPanel(QWidget):
    """通用结果浮窗。

    mode="single"：一次性结果，出现在选区附近，可选自动关闭；
    mode="live"  ：实时结果，盖在监听区，可从截屏排除，记住尺寸。
    """

    closed = Signal()
    resized = Signal(int, int)

    def __init__(
        self,
        mode: str = "single",
        opacity: int = 60,
        font_size: int = 17,
        autoclose_sec: int = 0,
        size: tuple[int, int] | None = None,
        parent=None,
        latest_bold: bool = False,
    ):
        super().__init__(parent)
        self.mode = mode if mode in ("single", "live") else "single"
        self._opacity = max(25, min(95, int(opacity)))
        self._font_size = max(12, min(32, int(font_size)))
        self._autoclose = max(0, int(autoclose_sec))
        # 实时翻译：最新一句加粗，上一句约正文的 0.8 倍；语音翻译的两行在正文内
        # 单独把上一句缩小（见 set_two_lines）
        self._latest_bold = bool(latest_bold)
        self._two_line = False
        self._two_prev = ""
        self._two_latest = ""
        self._paused = False
        self._excluded = False

        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet(PANEL_QSS)
        self.setMinimumSize(PANEL_MIN_W, PANEL_MIN_H)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 12)
        root.setSpacing(6)

        # 顶部：拖动区 + 复制 + 关闭
        head = QHBoxLayout()
        head.setSpacing(6)
        self.bar = _DragBar(self)
        head.addWidget(self.bar, 1)

        self.btn_copy = QPushButton("复制", self)
        self.btn_copy.setObjectName("act")
        self.btn_copy.setFixedHeight(22)
        self.btn_copy.setCursor(Qt.PointingHandCursor)
        self.btn_copy.clicked.connect(self._copy)
        head.addWidget(self.btn_copy)

        self.btn_close = QPushButton("×", self)
        self.btn_close.setObjectName("close")
        self.btn_close.setFixedSize(22, 22)
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.close)
        head.addWidget(self.btn_close)
        root.addLayout(head)

        # 次要文本：单次=原文，实时=上一段
        self.sub = QLabel(self)
        self.sub.setObjectName("sub")
        self.sub.setWordWrap(True)
        self.sub.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.sub.hide()
        root.addWidget(self.sub)

        self.line = QFrame(self)
        self.line.setObjectName("line")
        self.line.setFrameShape(QFrame.HLine)
        self.line.hide()
        root.addWidget(self.line)

        self.body = QPlainTextEdit(self)
        self.body.setObjectName("body")
        self.body.setReadOnly(True)
        self.body.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body.setFrameShape(QFrame.NoFrame)
        root.addWidget(self.body, 1)

        # 状态行（仅"翻译已暂停"这类状态用，平时隐藏）
        self.status = QLabel("", self)
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.hide()
        root.addWidget(self.status)

        self.grip = QSizeGrip(self)
        self.grip.setFixedSize(16, 16)

        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(400)
        self._resize_timer.timeout.connect(
            lambda: self.resized.emit(self.width(), self.height())
        )

        self._close_timer = QTimer(self)
        self._close_timer.setSingleShot(True)
        self._close_timer.timeout.connect(self.close)

        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.setInterval(1200)
        self._copy_timer.timeout.connect(lambda: self.btn_copy.setText("复制"))

        self._apply_font()
        if size and self.mode == "live":
            w = max(PANEL_MIN_W, min(PANEL_MAX_W, int(size[0])))
            h = max(PANEL_MIN_H, int(size[1]))
            self.resize(w, h)
        elif self.mode == "live":
            self.resize(560, 300)
        else:
            self.resize(480, 220)

    # ---------- 内容 ----------
    def set_pair(self, text: str) -> None:
        self.bar.set_text(text)

    def set_source(self, text: str) -> None:
        """单次模式：显示被翻译的原文（次要文本）。"""
        self._set_sub(text)

    def set_prev(self, text: str) -> None:
        """实时模式：显示上一段译文。"""
        self._set_sub(text)

    def _set_sub(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            self.sub.hide()
            self.line.hide()
            return
        shown = text if len(text) <= 280 else text[:280] + " …"
        self.sub.setText(shown)
        self.sub.show()
        self.line.show()

    def set_text(self, text: str) -> None:
        self._two_line = False
        self._two_prev = ""
        self._two_latest = ""
        self.body.setPlainText(text or "")
        if self.mode == "single" and self._autoclose > 0:
            self._close_timer.start(self._autoclose * 1000)

    def set_two_lines(self, prev: str, latest: str) -> None:
        """语音翻译：正文内两行，上一句用更小一号的字（仍保留两行正文格式）。"""
        self._two_line = True
        self._two_prev = (prev or "").strip()
        self._two_latest = latest or ""
        self._render_two_lines()

    def _render_two_lines(self) -> None:
        prev, latest = self._two_prev, self._two_latest
        if not prev:
            self.body.setPlainText(latest)
            return
        self.body.setPlainText(prev + "\n" + latest)
        cur = QTextCursor(self.body.document())
        cur.movePosition(QTextCursor.Start)
        cur.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        fmt = QTextCharFormat()
        f = QFont(self.body.font())
        f.setPixelSize(max(10, round(self._font_size * 0.8)))
        fmt.setFont(f)
        cur.mergeCharFormat(fmt)
        cur.clearSelection()

    def text(self) -> str:
        return self.body.toPlainText()

    def set_status(self, text: str) -> None:
        """底部状态行；传空字符串即隐藏。"""
        text = (text or "").strip()
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def status_text(self) -> str:
        return self.status.text()

    def set_paused(self, paused: bool) -> None:
        if self._paused == bool(paused):
            return
        self._paused = bool(paused)
        self.update()

    # ---------- 外观 ----------
    def set_font_size(self, px: int) -> None:
        value = max(12, min(32, int(px)))
        if value == self._font_size:
            return
        self._font_size = value
        self._apply_font()

    def set_opacity(self, pct: int) -> None:
        value = max(25, min(95, int(pct)))
        if value == self._opacity:
            return
        self._opacity = value
        self.update()

    def set_autoclose(self, sec: int) -> None:
        self._autoclose = max(0, int(sec))

    def _apply_font(self) -> None:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(self._font_size)
        if self._latest_bold:
            f.setBold(True)
        self.body.setFont(f)
        # 上一句明显小一档：正文 17px -> 14px，22px -> 18px，最小 10px
        sub_px = max(10, round(self._font_size * 0.8)) if self._latest_bold \
            else max(11, self._font_size - 4)
        sf = QFont("Microsoft YaHei UI")
        sf.setPixelSize(sub_px)
        self.sub.setFont(sf)
        if self._latest_bold:
            # QSS 里 QLabel#sub 写死了 font-size:12px，会盖掉 setFont，这里动态覆盖
            self.sub.setStyleSheet(
                f"color:#9aa3ad; font-size:{sub_px}px;"
            )
        if self._two_line:
            self._render_two_lines()

    # ---------- 定位 ----------
    def place_over(self, region_logical: tuple[int, int, int, int]) -> None:
        """实时模式：盖在监听区域右侧（放不下就左侧）。"""
        x, y, w, h = region_logical
        screen = QGuiApplication.primaryScreen().availableGeometry()
        pw, ph = self.width(), self.height()
        pw = min(pw, max(PANEL_MIN_W, screen.width() - 16))
        ph = min(ph, max(PANEL_MIN_H, screen.height() - 16))

        left = x + w + 16
        if left + pw > screen.right() - 8:
            left = max(screen.left() + 8, x - pw - 16)
        top = max(screen.top() + 8, min(y, screen.bottom() - ph - 8))
        self.setGeometry(int(left), int(top), int(pw), int(ph))

    def move_near(self, physical_rect: tuple[int, int, int, int], dpr: float) -> None:
        """单次模式：贴着框选区放，优先右侧，其次左侧，再不行放下面。"""
        dpr = dpr or 1.0
        sx = int(physical_rect[0] / dpr)
        sy = int(physical_rect[1] / dpr)
        sw = max(1, int(physical_rect[2] / dpr))
        sh = max(1, int(physical_rect[3] / dpr))

        screen = QGuiApplication.primaryScreen().availableGeometry()
        pw = max(PANEL_MIN_W, min(600, max(sw, 380)))
        ph = max(PANEL_MIN_H, min(440, sh + 120))
        pw = min(pw, max(PANEL_MIN_W, screen.width() - 16))
        ph = min(ph, max(PANEL_MIN_H, screen.height() - 16))

        gap = 12
        left = sx + sw + gap
        if left + pw > screen.right() - 8:
            left = sx - pw - gap
        if left < screen.left() + 8:
            left = sx
        top = sy
        if top + ph > screen.bottom() - 8:
            top = screen.bottom() - ph - 8
        if top < screen.top() + 8:
            top = screen.top() + 8
        left = max(screen.left() + 8, min(left, screen.right() - pw - 8))
        self.setGeometry(int(left), int(top), int(pw), int(ph))

    # ---------- 事件 ----------
    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        if self.mode == "live" and not self._excluded:
            self._excluded = _exclude_from_capture(self)
        self.raise_()

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        grip = getattr(self, "grip", None)
        if grip is not None:
            grip.move(self.width() - grip.width() - 6, self.height() - grip.height() - 6)
            grip.raise_()
        timer = getattr(self, "_resize_timer", None)
        if timer is not None:
            timer.start()

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if ev.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(ev)

    def closeEvent(self, ev) -> None:  # noqa: N802
        self._close_timer.stop()
        self.closed.emit()
        super().closeEvent(ev)

    def _copy(self) -> None:
        text = self.body.toPlainText().strip()
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.btn_copy.setText("已复制")
        self._copy_timer.start()

    # ---------- 自绘背景 ----------
    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            alpha = int(self._opacity / 100 * 255)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(12, 13, 16, alpha))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
            if self._paused:
                p.setPen(QColor(230, 180, 80, 200))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(
                    QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0), 10, 10
                )
            else:
                p.setPen(QColor(255, 255, 255, 26))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(
                    QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10
                )
        finally:
            p.end()
