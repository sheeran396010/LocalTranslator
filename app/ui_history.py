# -*- coding: utf-8 -*-
"""历史页：框选翻译的历史记录（列表 + 详情 + 搜索/复制/删除/清空/导出）。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QListWidgetItem,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    ListWidget,
    PushButton,
    SearchLineEdit,
    TextBrowser,
)

import langs


class HistoryPage(QWidget):
    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.setObjectName("historyPage")
        self.store = store
        self._rows: list[int] = []      # 列表行 -> store 下标

        v = QVBoxLayout(self)
        v.setContentsMargins(26, 18, 26, 16)
        v.setSpacing(10)

        # 工具条
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = SearchLineEdit(self)
        self.search.setFixedWidth(260)
        self.search.setPlaceholderText("")
        bar.addWidget(self.search)
        bar.addStretch(1)
        self.btn_copy_dst = PushButton("复制译文", self)
        self.btn_copy_src = PushButton("复制原文", self)
        self.btn_delete = PushButton("删除", self)
        self.btn_clear = PushButton("清空", self)
        self.btn_export = PushButton("导出", self)
        for b in (self.btn_copy_dst, self.btn_copy_src, self.btn_delete,
                  self.btn_clear, self.btn_export):
            bar.addWidget(b)
        v.addLayout(bar)

        split = QSplitter(Qt.Horizontal, self)
        split.setChildrenCollapsible(False)
        self.listw = ListWidget(split)
        self.listw.setMinimumWidth(300)
        self.listw.setStyleSheet(
            "ListWidget{background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.06);"
            "border-radius:8px;padding:4px;}"
        )
        self.detail = TextBrowser(split)
        split.addWidget(self.listw)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([340, 660])
        v.addWidget(split, 1)

        self.store.changed.connect(self.refresh)
        self.search.textChanged.connect(lambda _t: self.refresh())
        self.listw.currentRowChanged.connect(self._show_current)
        self.btn_copy_dst.clicked.connect(lambda: self._copy(True))
        self.btn_copy_src.clicked.connect(lambda: self._copy(False))
        self.btn_delete.clicked.connect(self._delete_current)
        self.btn_clear.clicked.connect(self._clear_all)
        self.btn_export.clicked.connect(self._export)
        self.refresh()

    # ---------- 列表 ----------
    def refresh(self) -> None:
        keep = self.listw.currentRow()
        keyword = self.search.text()
        rows = self.store.search(keyword)
        self._rows = [i for i, _ in rows]
        self.listw.blockSignals(True)
        self.listw.clear()
        for _, rec in rows:
            self.listw.addItem(QListWidgetItem(self._item_text(rec)))
        self.listw.blockSignals(False)
        if self._rows:
            row = min(max(0, keep), len(self._rows) - 1)
            self.listw.setCurrentRow(row)
            self._show_current(row)
        else:
            self.detail.clear()
        self._update_buttons()

    @staticmethod
    def _item_text(rec: dict) -> str:
        src = (rec.get("src") or "").replace("\n", " ").strip()
        if len(src) > 46:
            src = src[:46] + "…"
        pair = f"{langs.label(rec.get('src_lang', ''))} → {langs.label(rec.get('tgt_lang', ''))}"
        return f"{rec.get('time', '')}    {pair}\n{src}"

    def _update_buttons(self) -> None:
        has_sel = 0 <= self.listw.currentRow() < len(self._rows)
        for b in (self.btn_copy_dst, self.btn_copy_src, self.btn_delete):
            b.setEnabled(has_sel)
        self.btn_clear.setEnabled(bool(self._rows))

    def _current_record(self) -> dict | None:
        row = self.listw.currentRow()
        if 0 <= row < len(self._rows):
            return self.store.get(self._rows[row])
        return None

    def _show_current(self, _row: int = -1) -> None:
        rec = self._current_record()
        self._update_buttons()
        if not rec:
            self.detail.clear()
            return
        parts = []
        for i, p in enumerate(rec.get("pairs", []), 1):
            parts.append(
                f"<p style='color:#8a8f98;margin:0 0 2px 0'>{i}. 原文 · "
                f"{langs.label(p.get('src_lang', ''))}</p>"
                f"<p style='color:#d0d4da;margin:0 0 10px 0'>{_esc(p.get('src', ''))}</p>"
                f"<p style='color:#8a8f98;margin:0 0 2px 0'>译文 · "
                f"{langs.label(p.get('tgt_lang', ''))}</p>"
                f"<p style='color:#f0f3f7;margin:0 0 16px 0'>{_esc(p.get('dst', ''))}</p>"
            )
        head = (
            f"<p style='color:#8a8f98;font-size:12px'>{rec.get('time', '')} · "
            f"{rec.get('lines', 0)} 行 → {len(rec.get('pairs', []))} 段 · "
            f"OCR {rec.get('ocr_ms', 0):.0f} ms · 翻译 {rec.get('tr_ms', 0):.0f} ms</p>"
        )
        self.detail.setHtml(head + "".join(parts))

    # ---------- 操作 ----------
    def _copy(self, dst: bool) -> None:
        rec = self._current_record()
        if not rec:
            return
        from PySide6.QtWidgets import QApplication

        text = rec.get("dst" if dst else "src", "")
        QApplication.clipboard().setText(text)

    def _delete_current(self) -> None:
        rec = self._current_record()
        if not rec:
            return
        row = self.listw.currentRow()
        self.store.remove(self._rows[row])

    def _clear_all(self) -> None:
        if not self.store.count():
            return
        if not self._confirm("清空历史", f"确定清空全部 {self.store.count()} 条记录吗？"):
            return
        self.store.clear()

    def _export(self) -> None:
        if not self.store.count():
            return
        name = f"LocalTranslator-history-{_stamp()}.txt"
        path, _ = QFileDialog.getSaveFileName(self, "导出历史", name, "文本文件 (*.txt)")
        if not path:
            return
        try:
            self.store.export(Path(path))
        except Exception:  # noqa: BLE001
            pass

    def _confirm(self, title: str, text: str) -> bool:
        try:
            from qfluentwidgets import MessageBox

            box = MessageBox(title, text, self)
            return bool(box.exec())
        except Exception:  # noqa: BLE001
            from PySide6.QtWidgets import QMessageBox

            return QMessageBox.question(self, title, text) == QMessageBox.Yes


def _esc(text: str) -> str:
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br>")
    )


def _stamp() -> str:
    import time

    return time.strftime("%Y%m%d-%H%M%S")
