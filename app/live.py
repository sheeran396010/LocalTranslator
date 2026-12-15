# -*- coding: utf-8 -*-
"""实时翻译：监听框选区域，内容变化后自动翻译，结果显示在浮窗里。

轮询与去抖（实测数据见 HANDOFF）：
  1. 像素级：dHash(16x16) 汉明 <= 3 视为未变（约 1ms）
  2. 变化即识别，但两次识别之间至少隔"基础间隔 × 退避倍数"
     （基础间隔来自设置 live_interval_ms，默认 500ms；退避见第 6 条）
  3. 兜底：静止超过 IDLE_INTERVAL × 退避倍数 也强制识别一次
     —— 9x8 的粗哈希对"同位置、字数相近的文字变化"会算出相同哈希（实测汉明=0），
        光靠哈希会漏掉字幕换句；加大到 16x16 后仍可能接近，故必须保留强制识别
  4. 文本级：OCR 结果归一化后与上次比较，相同不重复翻译（挡光标闪烁）
  5. 超时保护：单次识别超过 BUSY_WATCHDOG 只向该 worker 发取消请求，不提前解锁；
     等它真正 finished 后才允许下一轮，不会并发出两个 OCR
  6. 长时间没新内容时保守降频（时间制，主要针对"视频暂停但没关翻译"）：
     连续 10 秒没有新内容 → 间隔 ×2（最高两倍）；
     连续 60 秒没有新内容、且画面确实静止 → 停掉 OCR，
     浮窗显示「翻译已暂停」；画面一变（或出现新内容）立刻恢复并立即识别
"""
from __future__ import annotations

import re
import threading
import time

import numpy as np
from PIL import Image
from PySide6.QtCore import QObject, QThread, QTimer, Signal

import capture
import layout
import ocr
import translate
from cancel import Cancelled
from float_panel import ResultPanel

POLL_MS = 500           # 默认抓取间隔（毫秒）；实际值来自设置 live_interval_ms
HASH_SIZE = 16          # 9x8 太粗：同一位置、字数相近的文字变化会算出相同哈希
HASH_TOLERANCE = 3      # 16x16=256 bit；静止画面实测差 0，容差 3 足够安全
IDLE_INTERVAL = 1.2     # 画面稳定时的兜底识别间隔（防哈希盲区漏句）
# 长时间没变化时的保守降频（主要针对"视频暂停但没主动关翻译"）
STILL_DOUBLE = 10.0     # 连续 10 秒没有新内容 → 间隔 ×2（最高两倍）
STILL_PAUSE = 60.0      # 连续 60 秒没有新内容、且画面确实静止 → 停止 OCR
BUSY_WATCHDOG = 15.0    # 单次识别超过这么久视为卡死，强制解锁


def dhash(img: Image.Image, size: int = HASH_SIZE) -> int:
    g = img.convert("L").resize((size, size - 1), Image.BILINEAR)
    a = np.asarray(g, dtype=np.int16)
    bits = 0
    for b in (a[:, 1:] > a[:, :-1]).flatten():
        bits = (bits << 1) | int(b)
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


class RecogniseWorker(QThread):
    """后台 OCR + 翻译。"""

    done = Signal(str, str, str)     # 原文, 译文, 语种对
    failed = Signal(str)

    def __init__(self, image: Image.Image, target: str | None, base: str,
                 known: str, cancel=None):
        super().__init__()
        self.image = image
        self.target = target
        self.base = base
        self.known = known
        self._cancel = cancel or threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D401
        try:
            lines, _src_lang = ocr.recognize_auto(self.image)
            if self._cancel.is_set():
                return
            paragraphs = layout.merge_paragraphs(lines)
            if not paragraphs:
                self.done.emit("", "", "")
                return
            src = "\n".join(paragraphs)
            if self.known and _norm(src) and _norm(self.known) in _norm(src):
                self.done.emit("", "", "")      # 拍到了自己（兜底）
                return
            pairs = translate.translate_paragraphs(
                paragraphs, self.target, self.base, timeout=20.0, cancel=self._cancel
            )
            if self._cancel.is_set():
                return
            pair = ""
            if pairs:
                import langs as _langs

                pair = f"{_langs.label(pairs[0]['src_lang'])} → {_langs.label(pairs[0]['tgt_lang'])}"
            self.done.emit(src, "\n".join(p["dst"] for p in pairs), pair)
        except Cancelled:
            return
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


_DETACHED_WORKERS: set[RecogniseWorker] = set()


def _release_detached(worker: RecogniseWorker) -> None:
    _DETACHED_WORKERS.discard(worker)


def wait_for_workers(timeout: float = 2.0) -> None:
    """应用退出前尽量等待已经脱离会话、但仍在收尾的 OCR worker。"""
    deadline = time.monotonic() + timeout
    for worker in list(_DETACHED_WORKERS):
        try:
            left = max(0.0, deadline - time.monotonic())
            if left > 0:
                worker.wait(int(left * 1000))
        except Exception:  # noqa: BLE001
            pass


class LiveSession(QObject):
    """管理一次实时翻译会话：轮询选区域 + 驱动浮窗。"""

    finished = Signal()
    size_changed = Signal(int, int)   # 浮窗被拖大/拖小

    def __init__(self, rect_physical, dpr, target, base, opacity, font_size,
                 panel_size: tuple[int, int] | None = None, autoclose_sec: int = 0,
                 interval_ms: int = POLL_MS):
        super().__init__()
        self.rect = rect_physical
        self.target = target
        self.base = base
        self._dpr = dpr or 1.0
        self._opacity = opacity
        self._font_size = font_size
        self._panel_size = panel_size
        self._autoclose = autoclose_sec

        self._base_interval = max(100, int(interval_ms))
        self._still_since = time.monotonic()   # 上次"出现新内容"的时刻
        self._ocr_paused = False        # 长时间没变化后自动停掉 OCR
        self._panel: ResultPanel | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(self._base_interval)
        self._timer.timeout.connect(self._tick)
        self._prev_hash: int | None = None
        self._last_recognise = 0.0
        self._busy_since = 0.0
        self._paused = False
        self._last_src = ""
        self._last_dst = ""
        self._busy = False
        # 每个 worker 一个自增 token，只有"当前生效"的那个能改状态/出结果；
        # stop() 会把 _active_token 清零，此后迟到的信号一律丢弃
        self._token = 0
        self._active_token = 0
        self._worker: RecogniseWorker | None = None
        self._workers: list[RecogniseWorker] = []
        self._stopped = False

    # ---------- 生命周期 ----------
    def start(self) -> None:
        self._stopped = False
        x, y, w, h = self.rect
        logical = (
            int(x / self._dpr), int(y / self._dpr),
            max(80, int(w / self._dpr)), max(50, int(h / self._dpr)),
        )
        self._panel = ResultPanel(
            mode="live",
            opacity=self._opacity,
            font_size=self._font_size,
            autoclose_sec=0,
            size=self._panel_size,
            latest_bold=True,
        )
        self._panel.closed.connect(self._on_panel_closed)
        self._panel.resized.connect(self.size_changed)
        self._panel.place_over(logical)
        self._panel.show()
        self._paused = False
        self._reset_still()
        self._timer.start()

    def is_paused(self) -> bool:
        return self._paused

    def pause(self, reason: str = "") -> None:
        """暂停轮询（画面与译文保持不动）。"""
        if self._paused or self._stopped:
            return
        self._paused = True
        self._timer.stop()
        if self._panel is not None:
            self._panel.set_paused(True)

    def resume(self) -> None:
        """继续轮询。重置哈希，避免暂停期间的变化被当成"未变"。"""
        if not self._paused or self._stopped:
            return
        self._paused = False
        self._prev_hash = None
        self._last_recognise = 0.0
        self._reset_still()
        self._timer.start()
        if self._panel is not None:
            self._panel.set_paused(False)

    def toggle_pause(self) -> bool:
        if self._stopped:
            return False
        if self._paused:
            self.resume()
        else:
            self.pause()
        return self._paused

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._paused = False
        self._timer.stop()
        self._active_token = 0          # 之后返回的结果一律丢弃
        self._busy = False
        workers = list(self._workers)
        for worker in workers:
            try:
                worker.cancel()
            except Exception:  # noqa: BLE001
                pass
        deadline = time.monotonic() + 2.0
        for worker in workers:
            try:
                if worker.isRunning():
                    left = max(0.0, deadline - time.monotonic())
                    if left > 0:
                        worker.wait(int(left * 1000))
                if worker.isRunning():
                    # 单个 OCR 内部无法取消时，保留引用直到它结束，绝不在运行中销毁 QThread
                    _DETACHED_WORKERS.add(worker)
                    worker.finished.connect(
                        lambda w=worker: _release_detached(w)
                    )
                    if not worker.isRunning():
                        _DETACHED_WORKERS.discard(worker)
            except Exception:  # noqa: BLE001  对象可能已被 deleteLater 回收
                pass
        self._workers = []
        self._worker = None
        if self._panel is not None:
            panel, self._panel = self._panel, None
            panel.blockSignals(True)
            panel.close()
        self.finished.emit()

    def _on_panel_closed(self) -> None:
        self.stop()

    # ---------- 设置联动 ----------
    def set_font_size(self, px: int) -> None:
        self._font_size = int(px)
        if self._panel is not None:
            self._panel.set_font_size(int(px))

    def set_opacity(self, pct: int) -> None:
        self._opacity = int(pct)
        if self._panel is not None:
            self._panel.set_opacity(int(pct))

    def set_interval(self, ms: int) -> None:
        """改抓取间隔：立即生效，并把"没变化"计数与自动暂停清掉。"""
        value = max(100, int(ms))
        if value == self._base_interval:
            return
        self._base_interval = value
        self._timer.setInterval(value)
        self._reset_still()

    def still_seconds(self) -> float:
        """距上次"出现新内容"已经过去多少秒。"""
        return time.monotonic() - self._still_since

    def ocr_paused(self) -> bool:
        """是否因长时间没变化而自动停掉了 OCR。"""
        return self._ocr_paused

    def _factor(self) -> int:
        """按"没内容的时长"决定倍数：<10s → 1，≥10s → 2（最高两倍）。"""
        return 2 if self.still_seconds() >= STILL_DOUBLE else 1

    def _gate(self) -> float:
        """两次识别之间至少要隔多久（秒）：基础间隔 × 倍数。"""
        return self._base_interval / 1000.0 * self._factor()

    def _reset_still(self) -> None:
        """出现新内容（或手动恢复）：重新计时，并解除自动暂停。"""
        self._still_since = time.monotonic()
        if self._ocr_paused:
            self._ocr_paused = False
            if self._panel is not None:
                self._panel.set_status("")

    def _pause_ocr(self) -> None:
        """长时间没变化：停掉 OCR，只保留抓屏比对，浮窗给出提示。"""
        if self._ocr_paused:
            return
        self._ocr_paused = True
        if self._panel is not None:
            self._panel.set_status("翻译已暂停")

    # ---------- 轮询 ----------
    def _tick(self) -> None:
        try:
            img = capture.grab_region(self.rect)
        except Exception:  # noqa: BLE001
            return

        now = time.monotonic()
        self._watchdog(now)

        h = dhash(img)
        changed = self._prev_hash is None or hamming(h, self._prev_hash) > HASH_TOLERANCE
        self._prev_hash = h

        # 自动暂停期间：不跑 OCR，只等画面变化后立刻恢复
        if self._ocr_paused:
            if changed:
                self._reset_still()
                self._last_recognise = 0.0     # 跳过节流，立即识别
                self._recognise(img)
            return

        if self._busy:
            return

        # 长时间没有新内容 + 画面确实静止 → 停 OCR（画面在动就不停，避免抖动）
        if not changed and self.still_seconds() >= STILL_PAUSE:
            self._pause_ocr()
            return

        since = now - self._last_recognise
        gate = self._gate()

        if changed:
            if since >= gate:
                self._recognise(img)
            return

        # 静止画面：兜底识别，同样受倍数放大（1.2s → 2.4s）
        if since >= max(gate, IDLE_INTERVAL * self._factor()):
            self._recognise(img)

    def _watchdog(self, now: float) -> None:
        """识别超时：发出取消请求，但不解锁 _busy。

        旧 worker 仍可能在 OCR 内部执行，无法瞬间退出；此时若把 _busy 置回
        False，下一次 tick 会再起一个 worker，导致两路 OCR 并发。这里只标记
        取消，等旧 worker 真正 finished 后再由 _on_worker_finished 解锁。
        """
        if self._busy and (now - self._busy_since) > BUSY_WATCHDOG:
            worker = self._worker
            if worker is not None:
                try:
                    worker.cancel()
                except Exception:  # noqa: BLE001
                    pass

    def _recognise(self, img: Image.Image) -> None:
        if self._busy:
            return
        self._busy = True
        self._busy_since = time.monotonic()
        self._last_recognise = self._busy_since

        self._token += 1
        token = self._token
        self._active_token = token

        cancel_event = threading.Event()
        worker = RecogniseWorker(
            img, self.target, self.base, self._last_dst, cancel=cancel_event
        )
        self._worker = worker
        self._workers.append(worker)
        worker.done.connect(lambda s, d, p, t=token: self._on_done(t, s, d, p))
        worker.failed.connect(lambda m, t=token: self._on_failed(t, m))
        worker.finished.connect(lambda w=worker, t=token: self._on_worker_finished(t, w))
        worker.finished.connect(lambda w=worker: _release_detached(w))
        worker.start()

    def _on_worker_finished(self, token: int, worker: RecogniseWorker) -> None:
        if worker in self._workers:
            self._workers.remove(worker)
        if self._worker is worker:
            self._worker = None          # 避免 stop() 再摸到已回收的对象
        worker.deleteLater()
        if token != self._active_token:
            return                      # 被看门狗作废的旧 worker
        self._busy = False

    def _on_done(self, token: int, src: str, dst: str, pair: str) -> None:
        if token != self._active_token:
            return                      # 过期结果，丢弃

        # 没识别到内容、或与上次同文 → 不重置计时（"没内容"的时长继续涨）
        if not src or not dst or _norm(src) == _norm(self._last_src):
            return

        # 新内容：重新计时、解除自动暂停
        self._still_since = time.monotonic()
        self._ocr_paused = False
        self._last_src = src
        self._last_dst = dst

        if self._panel is None:
            return
        self._panel.set_status("")
        current = self._panel.text().strip()
        if current and current != dst:
            self._panel.set_prev(current)
        self._panel.set_pair(pair)
        self._panel.set_text(dst)

    def _on_failed(self, token: int, msg: str) -> None:
        if token != self._active_token:
            return                      # 过期结果，丢弃
        if self._panel is not None and not self._panel.text().strip():
            self._panel.set_text(f"翻译失败：{msg.splitlines()[0] if msg else ''}")
