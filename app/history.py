# -*- coding: utf-8 -*-
"""框选翻译的历史记录：内存列表 + 落盘（history.json，与 settings.json 同目录）。

记录结构：
    {
      "ts": 1765000000.0,        # 时间戳
      "time": "20:18:22",        # 便于列表直接显示
      "src_lang": "en", "tgt_lang": "zh",
      "pairs": [{"src": ..., "dst": ..., "src_lang": ..., "tgt_lang": ...}],
      "src": "合并后的原文", "dst": "合并后的译文",
      "ocr_ms": 226.0, "tr_ms": 725.0, "lines": 1,
    }
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal


def make_record(pairs: list[dict], src_lang: str, ocr_ms: float, tr_ms: float, lines: int) -> dict:
    src = "\n\n".join(p.get("src", "") for p in pairs)
    dst = "\n\n".join(p.get("dst", "") for p in pairs)
    tgt = pairs[0].get("tgt_lang", "") if pairs else ""
    return {
        "ts": time.time(),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "src_lang": src_lang,
        "tgt_lang": tgt,
        "pairs": [dict(p) for p in pairs],
        "src": src,
        "dst": dst,
        "ocr_ms": float(ocr_ms),
        "tr_ms": float(tr_ms),
        "lines": int(lines),
    }


class HistoryStore(QObject):
    """历史记录仓库。最新的排在最前面。"""

    changed = Signal()

    def __init__(self, path: Path, limit: int = 200):
        super().__init__()
        self.path = Path(path)
        self._limit = max(1, int(limit))
        self._items: list[dict] = []
        self._load()

    # ---------- 落盘 ----------
    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        if not isinstance(raw, list):
            return
        items = [r for r in raw if isinstance(r, dict) and r.get("pairs")]
        self._items = items[: self._limit]

    def _save(self) -> None:
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._items, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 查询 ----------
    def items(self) -> list[dict]:
        return self._items

    def count(self) -> int:
        return len(self._items)

    def get(self, index: int) -> dict | None:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def search(self, keyword: str) -> list[tuple[int, dict]]:
        """按原文/译文过滤，返回 (原始下标, 记录)。关键字为空则全量。"""
        key = (keyword or "").strip().lower()
        if not key:
            return list(enumerate(self._items))
        out = []
        for i, r in enumerate(self._items):
            if key in (r.get("src") or "").lower() or key in (r.get("dst") or "").lower():
                out.append((i, r))
        return out

    # ---------- 修改 ----------
    def set_limit(self, limit: int) -> None:
        self._limit = max(1, int(limit))
        if len(self._items) > self._limit:
            self._items = self._items[: self._limit]
            self._save()
            self.changed.emit()

    def add(self, record: dict) -> None:
        self._items.insert(0, record)
        if len(self._items) > self._limit:
            del self._items[self._limit:]
        self._save()
        self.changed.emit()

    def remove(self, index: int) -> bool:
        if 0 <= index < len(self._items):
            del self._items[index]
            self._save()
            self.changed.emit()
            return True
        return False

    def clear(self) -> None:
        if not self._items:
            return
        self._items.clear()
        self._save()
        self.changed.emit()

    def export(self, path: Path) -> int:
        """导出为文本；返回写入条数。"""
        lines = []
        for i, r in enumerate(reversed(self._items), 1):
            lines.append(f"=== {i}. {r.get('time', '')}  "
                         f"{r.get('src_lang', '')} -> {r.get('tgt_lang', '')} ===")
            lines.append(r.get("src", ""))
            lines.append("---")
            lines.append(r.get("dst", ""))
            lines.append("")
        Path(path).write_text("\n".join(lines), encoding="utf-8")
        return len(self._items)
