# -*- coding: utf-8 -*-
"""语音翻译流水线：录音 → 分析（VAD + 说话人）→ ASR → 翻译 → Qt 信号。

现在的结构（v1.6.17 起）是三级独立线程 + 有界队列：
  1. 录音线程（audio.SystemAudioRecorder）只负责采集/转 16k 单声道并写入
     有界环形缓冲，缓冲溢出丢最旧音频并置 gap 标记；
  2. 分析线程只做 VAD 与说话人分割，绝不发 HTTP，产出的语音段放入有界队列；
  3. 本类所在的 QThread 是 ASR 消费者（单消费者，匹配服务端 `-np 1`），
     识别成功后把文本放入有界文本队列；
  4. 独立翻译线程消费文本队列并发出 `segment` 信号。

过载时各队列都丢弃最旧/过期任务；序号出现缺口或音频 gap 时清空 ASR 上下文，
保证“实时性优先于历史任务完整处理”。VAD、说话人分割、ASR、翻译算法本身不变。
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QThread, Signal

import asr
import audio
import diarize
import translate
import vad
from cancel import Cancelled

# 分析线程轮询周期（秒）：原来 0.15s，拆线程后缩短以降低切句尾部延迟
TICK_SECONDS = 0.05
CONTEXT_CHARS = 120
DIAR_POLL_SECONDS = 0.7         # 连续说话时多久看一次换人
MIN_DIAR_AUDIO_SECONDS = 1.5    # 当前段短于这个不做换人检测
MIN_PART_SECONDS = 0.2          # 切出来的段最短

# ---- 有界队列 / 过期策略（实时优先） ----
SEGMENT_QUEUE_SIZE = 8          # 语音段队列容量（段）
SEGMENT_MAX_AGE = 4.0           # 语音段最长等待（秒），过期丢弃
TEXT_QUEUE_SIZE = 6             # 待翻译文本队列容量
TEXT_MAX_AGE = 3.0              # 文本最长等待（秒），过期丢弃

# 语音翻译的请求超时（秒）：实时场景不应等待几分钟
ASR_TIMEOUT = 30.0
TRANSLATE_TIMEOUT = 20.0

_LOG_LOCK = threading.Lock()
_LOG_MAX_BYTES = 1_500_000


class _LatencyStats:
    """累计调用次数 + 最近 N 次耗时的平均值/p95（毫秒）。"""

    def __init__(self, maxlen: int = 4096):
        self.values: deque[float] = deque(maxlen=maxlen)
        self.count = 0
        self.total = 0.0

    def add(self, seconds: float) -> None:
        seconds = max(0.0, float(seconds))
        self.count += 1
        self.total += seconds
        self.values.append(seconds)

    def avg_ms(self) -> float:
        return (self.total / self.count * 1000.0) if self.count else 0.0

    def p95_ms(self) -> float:
        if not self.values:
            return 0.0
        vals = sorted(self.values)
        idx = min(len(vals) - 1, int(len(vals) * 0.95))
        return vals[idx] * 1000.0


@dataclass
class _SegmentItem:
    seq: int
    epoch: int
    audio: np.ndarray
    reset_context: bool
    created_at: float


@dataclass
class _TextItem:
    seq: int
    epoch: int
    text: str
    created_at: float


class _BoundedQueue:
    """线程安全的有界队列：满时丢最旧；get 时丢弃超过 max_age 的过期项。"""

    def __init__(self, maxsize: int, max_age: float | None = None):
        self._items: deque = deque()
        self._cond = threading.Condition()
        self._maxsize = max(1, int(maxsize))
        self._max_age = max_age
        self._closed = False
        self.dropped_full = 0
        self.dropped_expired = 0
        self.max_depth = 0

    def _expired(self, item, now: float) -> bool:
        if self._max_age is None:
            return False
        created = getattr(item, "created_at", None)
        return created is not None and (now - created) > self._max_age

    def put(self, item) -> bool:
        now = time.monotonic()
        with self._cond:
            if self._closed:
                return False
            while self._items and self._expired(self._items[0], now):
                self._items.popleft()
                self.dropped_expired += 1
            if len(self._items) >= self._maxsize:
                self._items.popleft()
                self.dropped_full += 1
            self._items.append(item)
            self.max_depth = max(self.max_depth, len(self._items))
            self._cond.notify()
            return True

    def get(self, timeout: float | None = None):
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while True:
                if self._items:
                    now = time.monotonic()
                    if self._expired(self._items[0], now):
                        self._items.popleft()
                        self.dropped_expired += 1
                        continue
                    return self._items.popleft()
                if self._closed:
                    return None
                if deadline is None:
                    self._cond.wait()
                    continue
                remain = deadline - time.monotonic()
                if remain <= 0:
                    return None
                self._cond.wait(remain)

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def clear(self) -> None:
        with self._cond:
            self._items.clear()

    def stats(self) -> dict:
        with self._cond:
            return {
                "size": len(self._items),
                "maxsize": self._maxsize,
                "dropped_full": self.dropped_full,
                "dropped_expired": self.dropped_expired,
                "max_depth": self.max_depth,
                "closed": self._closed,
            }


class SpeechWorker(QThread):
    """语音翻译工作线程（QThread 本体负责 ASR 消费）。"""

    segment = Signal(str, str)     # 原文, 译文
    failed = Signal(str)

    def __init__(self, base_asr: str, base_translate: str,
                 source: str = "zh", target: str = "zh",
                 vad_threshold: float = 0.5, min_silence_ms: int = 450,
                 max_speech_s: float = 12.0, speaker_split: bool = True,
                 segmenter: "vad.SpeechSegmenter | None" = None,
                 diarizer: "diarize.Diarizer | None" = None,
                 recorder=None, log_path=None, parent=None):
        super().__init__(parent)
        self.base_asr = base_asr
        self.base_translate = base_translate
        self.source = source
        self.target = target
        self.vad_threshold = float(vad_threshold)
        self.min_silence = int(min_silence_ms) / 1000.0
        self.max_speech = float(max_speech_s)
        self.speaker_split = bool(speaker_split)
        self._segmenter = segmenter
        self._diarizer = diarizer
        self._recorder = recorder
        self._pending_reset = False     # 下一段是新说话人/音频断档 → 清空上下文
        self._stop = False
        self._cancel = threading.Event()
        self._context = ""              # ASR 线程独占（直接调用 _handle 时除外）
        self._epoch = 0
        self._next_seq = 0
        self._last_asr_seq: int | None = None
        self._seg_queue: _BoundedQueue | None = None
        self._text_queue: _BoundedQueue | None = None
        self._analysis_thread: threading.Thread | None = None
        self._translate_thread: threading.Thread | None = None
        self._recorder_obj = None
        self._log_path = Path(log_path) if log_path else None
        self._metrics_lock = threading.Lock()
        self._session_started = 0.0
        self._reset_metrics()

    def _reset_metrics(self) -> None:
        with self._metrics_lock:
            self._session_started = time.monotonic()
            self._asr_lat = _LatencyStats()
            self._translate_lat = _LatencyStats()
            self._segment_wait = _LatencyStats()
            self._text_wait = _LatencyStats()
            self._asr_calls = 0
            self._asr_errors = 0
            self._translate_calls = 0
            self._translate_errors = 0
            self._asr_audio_seconds = 0.0
            self._context_resets = 0
            self._segments_emitted = 0
            self._translate_emitted = 0

    def stop(self) -> None:
        self._abort()

    # ---------- 生命周期 ----------
    def _abort(self) -> None:
        self._stop = True
        self._cancel.set()
        self._close_queues()

    def _close_queues(self) -> None:
        for q in (self._seg_queue, self._text_queue):
            if q is not None:
                try:
                    q.close()
                except Exception:  # noqa: BLE001
                    pass

    def _fail(self, msg: str) -> None:
        """分析线程等处的致命错误：报告后中止整条流水线。"""
        if self._stop:
            return
        try:
            self.failed.emit(msg)
        except Exception:  # noqa: BLE001
            pass
        self._abort()

    def run(self) -> None:  # noqa: D401
        if self._stop:
            return
        self._reset_metrics()
        rec = self._recorder or audio.SystemAudioRecorder()
        self._recorder_obj = rec
        seg = self._segmenter
        diar = self._diarizer
        try:
            rec.start()
            if self._stop:
                return
            if seg is None:
                seg = vad.SpeechSegmenter(
                    threshold=self.vad_threshold,
                    min_silence=self.min_silence,
                    max_speech=self.max_speech,
                )
            if diar is None and self.speaker_split:
                try:
                    diar = diarize.Diarizer()
                except Exception:  # noqa: BLE001
                    diar = None             # 模型缺失/加载失败：退化为只按 VAD 切

            self._epoch += 1
            self._next_seq = 0
            self._last_asr_seq = None
            self._context = ""
            self._seg_queue = _BoundedQueue(SEGMENT_QUEUE_SIZE, SEGMENT_MAX_AGE)
            self._text_queue = _BoundedQueue(TEXT_QUEUE_SIZE, TEXT_MAX_AGE)

            self._analysis_thread = threading.Thread(
                target=self._analysis_loop, args=(rec, seg, diar),
                name="lt-speech-analysis", daemon=True,
            )
            self._translate_thread = threading.Thread(
                target=self._translate_loop, name="lt-speech-translate", daemon=True,
            )
            if self._stop:
                return
            self._analysis_thread.start()
            self._translate_thread.start()
            self._asr_loop()               # 本 QThread 作为 ASR 消费者
        except Exception as e:  # noqa: BLE001
            if not self._stop:
                try:
                    self.failed.emit(str(e))
                except Exception:  # noqa: BLE001
                    pass
        finally:
            self._abort()
            t = self._analysis_thread
            if t is not None and t.is_alive() and t is not threading.current_thread():
                t.join(timeout=2.0)
            try:
                rec.stop()
            except Exception:  # noqa: BLE001
                pass
            t = self._translate_thread
            if t is not None and t.is_alive() and t is not threading.current_thread():
                t.join(timeout=2.0)
            self._write_session_log()

    # ---------- 分析线程：只做 VAD + 说话人分割 ----------
    def _analysis_loop(self, rec, seg, diar) -> None:
        last_poll = 0.0
        try:
            while not self._stop:
                if self._cancel.wait(TICK_SECONDS):
                    break
                if getattr(rec, "error", None):
                    self._fail(str(rec.error))
                    break
                pop_info = getattr(rec, "pop_pcm_info", None)
                if callable(pop_info):
                    pcm, _seconds, _peak, gap = pop_info()
                else:
                    pcm, _seconds, _peak = rec.pop_pcm()
                    gap = False
                if pcm.size:
                    if gap:
                        # 音频不连续：清掉 VAD 里的半句与上下文，不能拼接断档前后内容
                        try:
                            seg.reset()
                        except Exception:  # noqa: BLE001
                            pass
                        self._pending_reset = True
                    for chunk in seg.feed(pcm):
                        if self._stop:
                            break
                        self._handle_chunk(chunk, diar)
                    if diar is not None and seg.in_speech and not self._stop:
                        now = time.monotonic()
                        if now - last_poll >= DIAR_POLL_SECONDS:
                            last_poll = now
                            self._cut_turns(seg, diar)
        except Exception as e:  # noqa: BLE001
            if not self._stop:
                self._fail(str(e))

    # ---------- 连续说话时按换人切 ----------
    def _cut_turns(self, seg, diar) -> None:
        """看一眼当前缓冲：确认换人就切出前面那一轮，放入语音段队列。

        分析线程只做分割，不执行 ASR/翻译；切完后缓冲从新说话人开始。
        """
        while not self._stop:
            buf = seg.active_audio()
            if len(buf) < int(MIN_DIAR_AUDIO_SECONDS * vad.SAMPLE_RATE):
                return
            cut = diar.turn_cut(buf)
            if cut is None:
                return
            part = seg.cut_active(cut)
            if part is None or len(part) < int(MIN_PART_SECONDS * vad.SAMPLE_RATE):
                return
            self._emit(part, force_reset=False)
            self._pending_reset = True      # 接下来的是新说话人

    # ---------- 一段话 ----------
    def _handle_chunk(self, audio16k, diar=None) -> None:
        """VAD 收下的一整段：再按说话人切一次兜底，然后逐个送入队列。"""
        parts = [(0, len(audio16k))]
        if diar is not None:
            try:
                parts = diar.split(audio16k)
            except Exception:  # noqa: BLE001
                parts = [(0, len(audio16k))]
        for i, (a, b) in enumerate(parts):
            if b - a < int(MIN_PART_SECONDS * vad.SAMPLE_RATE):
                continue
            if self._stop:
                return
            self._emit(audio16k[a:b], force_reset=(i > 0))

    def _emit(self, audio16k, force_reset: bool = False) -> None:
        reset = force_reset or self._pending_reset
        self._pending_reset = False
        q = self._seg_queue
        if q is None:
            # 直接调用 _handle_chunk/_cut_turns 的旧测试/兼容路径：同步处理
            self._handle(audio16k, reset_context=reset)
            return
        if self._stop:
            return
        self._next_seq += 1
        item = _SegmentItem(
            seq=self._next_seq,
            epoch=self._epoch,
            audio=np.asarray(audio16k, dtype=np.float32),
            reset_context=reset,
            created_at=time.monotonic(),
        )
        if q.put(item):
            with self._metrics_lock:
                self._segments_emitted += 1

    # ---------- ASR 线程（本 QThread） ----------
    def _asr_loop(self) -> None:
        q = self._seg_queue
        if q is None:
            return
        while not self._stop:
            item = q.get(timeout=0.1)
            if item is None:
                if self._stop:
                    break
                continue
            if item.epoch != self._epoch:
                continue
            if self._stop:
                break
            reset = item.reset_context or (
                self._last_asr_seq is not None and item.seq != self._last_asr_seq + 1
            )
            if reset:
                self._context = ""
            with self._metrics_lock:
                self._segment_wait.add(time.monotonic() - item.created_at)
                if reset:
                    self._context_resets += 1
            wav = audio.encode_wav(item.audio)
            prompt = " ".join(self._context.split())[-CONTEXT_CHARS:]
            asr_t0 = time.perf_counter()
            seg_seconds = len(item.audio) / float(vad.SAMPLE_RATE)
            try:
                text = asr.transcribe(
                    self.base_asr, wav,
                    self.source or None,
                    prompt=prompt,
                    timeout=ASR_TIMEOUT,
                    cancel=self._cancel,
                )
            except Cancelled:
                break
            except Exception as e:  # noqa: BLE001
                self._note_asr(time.perf_counter() - asr_t0, True, seg_seconds)
                if self._stop:
                    break
                self.failed.emit(str(e))
                continue             # 不更新 _last_asr_seq：下一段会按缺口重置上下文
            self._note_asr(time.perf_counter() - asr_t0, False, seg_seconds)
            if self._stop:
                break
            text = (text or "").strip()
            self._last_asr_seq = item.seq
            if not text:
                self._context = ""
                continue
            self._context = text
            tq = self._text_queue
            if tq is None:
                continue
            tq.put(_TextItem(
                seq=item.seq,
                epoch=item.epoch,
                text=text,
                created_at=time.monotonic(),
            ))

    # ---------- 翻译线程 ----------
    def _translate_loop(self) -> None:
        q = self._text_queue
        if q is None:
            return
        while not self._stop:
            item = q.get(timeout=0.1)
            if item is None:
                if self._stop:
                    break
                continue
            if item.epoch != self._epoch:
                continue
            if self._stop:
                break
            with self._metrics_lock:
                self._text_wait.add(time.monotonic() - item.created_at)
            tr_t0 = time.perf_counter()
            try:
                dst = translate.translate(
                    item.text, self.target, self.base_translate,
                    timeout=TRANSLATE_TIMEOUT, cancel=self._cancel,
                )
            except Cancelled:
                break
            except Exception as e:  # noqa: BLE001
                self._note_translate(time.perf_counter() - tr_t0, True)
                if self._stop:
                    break
                self.failed.emit(str(e))
                continue
            self._note_translate(time.perf_counter() - tr_t0, False)
            if self._stop:
                break
            dst = (dst or "").strip()
            if not dst:
                continue
            self.segment.emit(item.text, dst)
            with self._metrics_lock:
                self._translate_emitted += 1

    # ---------- 兼容路径：同步处理一段（旧测试/外部直接调用） ----------
    def _handle(self, audio16k, reset_context: bool = False) -> None:
        if self._stop:
            return
        if reset_context:
            self._context = ""          # 换人了：不再带上一句的上下文
        wav = audio.encode_wav(audio16k)
        prompt = " ".join(self._context.split())[-CONTEXT_CHARS:]
        try:
            text = asr.transcribe(
                self.base_asr, wav,
                self.source or None,
                prompt=prompt,
                timeout=ASR_TIMEOUT,
                cancel=self._cancel,
            )
        except Cancelled:
            return
        except Exception as e:  # noqa: BLE001
            if self._stop:
                return
            self.failed.emit(str(e))
            return
        text = (text or "").strip()
        if not text:
            return
        if self._stop:
            return
        try:
            dst = translate.translate(
                text, self.target, self.base_translate,
                timeout=TRANSLATE_TIMEOUT, cancel=self._cancel,
            )
        except Cancelled:
            return
        except Exception as e:  # noqa: BLE001
            if self._stop:
                return
            self.failed.emit(str(e))
            return
        if self._stop:
            return
        self._context = text
        self.segment.emit(text, dst)

    def _note_asr(self, seconds: float, error: bool, audio_seconds: float) -> None:
        with self._metrics_lock:
            self._asr_calls += 1
            self._asr_lat.add(seconds)
            self._asr_audio_seconds += max(0.0, float(audio_seconds))
            if error:
                self._asr_errors += 1

    def _note_translate(self, seconds: float, error: bool) -> None:
        with self._metrics_lock:
            self._translate_calls += 1
            self._translate_lat.add(seconds)
            if error:
                self._translate_errors += 1

    def _write_session_log(self) -> None:
        if self._log_path is None:
            return
        try:
            record = {
                "event": "speech_session",
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                "metrics": self.stats(),
            }
            line = json.dumps(record, ensure_ascii=False)
            with _LOG_LOCK:
                path = self._log_path
                path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if path.exists() and path.stat().st_size > _LOG_MAX_BYTES:
                        backup = path.with_name(path.name + ".1")
                        path.replace(backup)
                except Exception:  # noqa: BLE001
                    pass
                with path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except Exception:  # noqa: BLE001
            pass

    # ---------- 内部统计（供诊断/测试，不显示在界面） ----------
    def stats(self) -> dict:
        rec = self._recorder_obj or self._recorder
        seg = self._seg_queue.stats() if self._seg_queue else {}
        txt = self._text_queue.stats() if self._text_queue else {}
        audio_dropped_blocks = getattr(rec, "dropped_blocks", 0)
        audio_dropped_seconds = getattr(rec, "dropped_seconds", 0.0)
        with self._metrics_lock:
            elapsed = (
                time.monotonic() - self._session_started
                if self._session_started else 0.0
            )
            asr_total = self._asr_lat.total
            tr_total = self._translate_lat.total
            audio_s = self._asr_audio_seconds
            metrics = {
                "asr": {
                    "calls": self._asr_calls,
                    "errors": self._asr_errors,
                    "avg_ms": round(self._asr_lat.avg_ms(), 2),
                    "p95_ms": round(self._asr_lat.p95_ms(), 2),
                    "audio_seconds": round(audio_s, 3),
                },
                "translate": {
                    "calls": self._translate_calls,
                    "errors": self._translate_errors,
                    "avg_ms": round(self._translate_lat.avg_ms(), 2),
                    "p95_ms": round(self._translate_lat.p95_ms(), 2),
                },
                "segment_queue_wait_ms": round(self._segment_wait.avg_ms(), 2),
                "text_queue_wait_ms": round(self._text_wait.avg_ms(), 2),
                "context_resets": self._context_resets,
                "segments_emitted": self._segments_emitted,
                "translations_emitted": self._translate_emitted,
                "rtf": round((asr_total + tr_total) / audio_s, 3) if audio_s > 0 else 0.0,
            }
        reasons: list[str] = []
        if audio_dropped_blocks > 0:
            reasons.append("audio_buffer")
        if seg.get("dropped_full", 0) > 0:
            reasons.append("segment_queue_full")
        if seg.get("dropped_expired", 0) > 0:
            reasons.append("segment_expired")
        if txt.get("dropped_full", 0) > 0:
            reasons.append("text_queue_full")
        if txt.get("dropped_expired", 0) > 0:
            reasons.append("text_expired")
        return {
            "epoch": self._epoch,
            "elapsed_s": round(elapsed, 3),
            **metrics,
            "overloaded": bool(reasons),
            "overload_reasons": reasons,
            "segment_queue": seg,
            "text_queue": txt,
            "audio_dropped_blocks": audio_dropped_blocks,
            "audio_dropped_seconds": round(float(audio_dropped_seconds), 3),
        }
