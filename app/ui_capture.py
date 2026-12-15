# -*- coding: utf-8 -*-
"""截图翻译页：顶部工具栏 + 文本翻译（占用原来的历史列表位置）。

界面上不放任何操作提示文字，按钮也不带快捷键后缀——快捷键统一在设置页里配。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QSplitter, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    PlainTextEdit,
    PrimaryPushButton,
    PushButton,
)

PILL_STYLE = {
    "wait": "background:#332a10;color:#e3c06a;border-radius:9px;padding:3px 10px;font-size:12px;",
    "ok": "background:#12351f;color:#6ccb5f;border-radius:9px;padding:3px 10px;font-size:12px;",
    "err": "background:#3b1c1f;color:#ff99a4;border-radius:9px;padding:3px 10px;font-size:12px;",
}


class _Section(QWidget):
    """一栏：小标题 + 文本框 + 底部按钮行。"""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        self.title = CaptionLabel(title, self)
        v.addWidget(self.title)

        self.edit = PlainTextEdit(self)
        self.edit.setMinimumHeight(120)
        v.addWidget(self.edit, 1)

        self._bottom = QHBoxLayout()
        self._bottom.setSpacing(8)
        self._bottom.addStretch(1)
        v.addLayout(self._bottom)

    def add_button(self, widget) -> None:
        # 插在 stretch 之前，按钮从左往右排
        self._bottom.insertWidget(self._bottom.count() - 1, widget)


class CapturePage(QWidget):
    capture_requested = Signal()
    live_requested = Signal()
    translate_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("capturePage")

        v = QVBoxLayout(self)
        v.setContentsMargins(26, 18, 26, 16)
        v.setSpacing(12)

        # 顶栏：目标语言 + 服务状态
        top = QHBoxLayout()
        top.setSpacing(10)
        self.target_label = CaptionLabel("目标语言", self)
        self.combo = ComboBox(self)
        self.combo.setMinimumWidth(150)
        top.addWidget(self.target_label)
        top.addWidget(self.combo)
        top.addStretch(1)
        self.pill = CaptionLabel("● 启动中", self)
        self.pill.setStyleSheet(PILL_STYLE["wait"])
        top.addWidget(self.pill, 0, Qt.AlignVCenter)
        v.addLayout(top)

        # 两个截图翻译入口
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.btn_capture = PrimaryPushButton(FIF.CAMERA, "框选翻译", self)
        self.btn_capture.setMinimumHeight(40)
        actions.addWidget(self.btn_capture, 1)
        self.btn_live = PushButton(FIF.SYNC, "实时翻译", self)
        self.btn_live.setMinimumHeight(40)
        actions.addWidget(self.btn_live, 1)
        v.addLayout(actions)

        # 文本翻译：左输入（原历史位置） / 右输出（原详情位置）
        self.split = QSplitter(Qt.Horizontal, self)
        self.split.setChildrenCollapsible(False)

        left = _Section("原文", self.split)
        self.txt_in = left.edit
        self.btn_translate = PrimaryPushButton(FIF.LANGUAGE, "翻译", left)
        self.btn_clear = PushButton(FIF.BROOM, "清空", left)
        left.add_button(self.btn_translate)
        left.add_button(self.btn_clear)

        right = _Section("译文", self.split)
        self.txt_out = right.edit
        self.txt_out.setReadOnly(True)
        self.btn_copy = PushButton(FIF.COPY, "复制", right)
        right.add_button(self.btn_copy)

        self.split.addWidget(left)
        self.split.addWidget(right)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([430, 570])
        v.addWidget(self.split, 1)

        self.btn_capture.clicked.connect(self.capture_requested)
        self.btn_live.clicked.connect(self.live_requested)
        self.btn_translate.clicked.connect(self.translate_requested)

    # ---------- 状态 ----------
    def set_service(self, state: str, text: str) -> None:
        self.pill.setText(text)
        self.pill.setStyleSheet(PILL_STYLE.get(state, PILL_STYLE["wait"]))

    def set_translating(self, busy: bool) -> None:
        self.btn_translate.setText("取消" if busy else "翻译")
