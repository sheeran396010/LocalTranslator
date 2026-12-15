# -*- coding: utf-8 -*-
"""采集电脑正在播放的声音：WASAPI loopback（soundcard 库）→ 16 kHz 单声道 WAV。"""
from __future__ import annotations

import io
import threading
import wave
from collections import deque
from dataclasses import dataclass

import numpy as np

TARGET_RATE = 16000
BLOCK_SECONDS = 0.2
MAX_BUFFER_SECONDS = 30.0
_MAX_BLOCKS = max(1, int(round(MAX_BUFFER_SECONDS / BLOCK_SECONDS)))


@dataclass
class _AudioBlock:
    seq: int
    pcm: np.ndarray
    seconds: float
    peak: float


class SystemAudioRecorder:
    """后台线程连续录音，写入有界环形音频缓冲（默认最多保留 30 秒）。

    采集的是"默认扬声器"的 loopback（电脑正在播放的声音），不是麦克风。
    录音线程负责转换到 16k 单声道；消费方用 pop_pcm_info() 取走新音频，
    并可通过返回的 gap 标记判断是否发生过丢弃（需要重置 VAD/上下文）。
    """

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._blocks: deque[_AudioBlock] = deque()
        self._next_seq = 0
        self._last_popped_seq: int | None = None
        self._gap_pending = False
        self._dropped_blocks = 0
        self._dropped_seconds = 0.0
        self._samplerate = 48000
        self._channels = 2
        self.error: str | None = None
        self.device_name = ""
        self._opened = threading.Event()

    @property
    def dropped_blocks(self) -> int:
        with self._lock:
            return self._dropped_blocks

    @property
    def dropped_seconds(self) -> float:
        with self._lock:
            return self._dropped_seconds

    # ---------- 生命周期 ----------
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        self._stop.clear()
        self._opened.clear()
        with self._lock:
            self._blocks.clear()
            self._next_seq = 0
            self._last_popped_seq = None
            self._gap_pending = False
            self._dropped_blocks = 0
            self._dropped_seconds = 0.0
        self.error = None
        self._thread = threading.Thread(target=self._run, name="asr-recorder", daemon=True)
        self._thread.start()

    def stop(self) -> tuple[bytes, float]:
        """停止并返回 (wav bytes, 录音秒数)；没录到东西时 wav 为空。"""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        wav, seconds, _peak = self.pop_wav()
        return wav, seconds

    def pop_pcm_info(self) -> tuple[np.ndarray, float, float, bool]:
        """取走"上次取走之后"录到的音频。

        返回 (16k 单声道 float32, 秒数, 峰值, gap)。
        gap=True 表示自上次取走以来有音频块因缓冲溢出被丢弃，调用方应重置
        VAD/切句状态，避免把不连续的音频拼成一句话。
        """
        with self._lock:
            blocks = list(self._blocks)
            self._blocks.clear()
            gap = self._gap_pending
            self._gap_pending = False
            if blocks:
                if (self._last_popped_seq is not None
                        and blocks[0].seq != self._last_popped_seq + 1):
                    gap = True
                self._last_popped_seq = blocks[-1].seq
        if not blocks:
            return np.zeros(0, dtype=np.float32), 0.0, 0.0, gap
        pcm = np.concatenate([b.pcm for b in blocks])
        seconds = sum(b.seconds for b in blocks)
        peak = max(b.peak for b in blocks)
        return pcm.astype(np.float32, copy=False), seconds, peak, gap

    def pop_pcm(self) -> tuple[np.ndarray, float, float]:
        """兼容旧接口：返回 (16k 单声道 float32, 秒数, 峰值)。"""
        pcm, seconds, peak, _gap = self.pop_pcm_info()
        return pcm, seconds, peak

    def pop_wav(self) -> tuple[bytes, float, float]:
        """同上，但编码为 16k 单声道 WAV。"""
        mono, seconds, peak = self.pop_pcm()
        if mono.size == 0:
            return b"", 0.0, peak
        return encode_wav(mono, TARGET_RATE), seconds, peak

    # ---------- 线程 ----------
    def _enqueue_block(self, pcm: np.ndarray, seconds: float, peak: float) -> None:
        """写入一块已经转成 16k 单声道的音频；超过容量时丢弃最旧块。"""
        with self._lock:
            if len(self._blocks) >= _MAX_BLOCKS:
                old = self._blocks.popleft()
                self._dropped_blocks += 1
                self._dropped_seconds += float(old.seconds)
                self._gap_pending = True
            seq = self._next_seq
            self._next_seq += 1
            self._blocks.append(_AudioBlock(seq, pcm, float(seconds), float(peak)))

    def _run(self) -> None:
        try:
            import soundcard as sc

            speaker = sc.default_speaker()
            loopbacks = [m for m in sc.all_microphones(include_loopback=True)
                         if getattr(m, "isloopback", False)]
            if not loopbacks:
                raise RuntimeError("没有找到系统声音回环设备")
            match = [m for m in loopbacks if m.name == speaker.name] or loopbacks
            mic = match[0]
            self.device_name = mic.name
            channels = int(getattr(speaker, "channels", 2) or 2)
            self._channels = 2 if channels >= 2 else 1

            with mic.recorder(samplerate=self._samplerate, channels=self._channels) as rec:
                self._opened.set()
                while not self._stop.is_set():
                    data = rec.record(int(self._samplerate * BLOCK_SECONDS))
                    arr = np.asarray(data, dtype=np.float32)
                    if arr.size:
                        if arr.ndim > 1:
                            mono = arr.mean(axis=1)
                        else:
                            mono = arr.reshape(-1)
                        mono = mono.astype(np.float32, copy=False)
                        seconds = len(mono) / float(self._samplerate)
                        peak = float(np.abs(mono).max()) if mono.size else 0.0
                        pcm16 = resample(mono, self._samplerate, TARGET_RATE)
                        self._enqueue_block(
                            pcm16.astype(np.float32, copy=False), seconds, peak
                        )
        except Exception as e:  # noqa: BLE001
            self.error = str(e)


def resample(x: np.ndarray, sr_from: int, sr_to: int) -> np.ndarray:
    """线性/盒式降采样，够给 16k ASR 用。"""
    if sr_from == sr_to or len(x) == 0:
        return x
    ratio = sr_from / sr_to
    if abs(ratio - round(ratio)) < 1e-9 and round(ratio) >= 2:
        k = int(round(ratio))
        n = len(x) // k
        if n == 0:
            return x
        return x[:n * k].reshape(n, k).mean(axis=1)
    n_out = max(1, int(len(x) * sr_to / sr_from))
    return np.interp(np.arange(n_out) * sr_from / sr_to, np.arange(len(x)), x)


def encode_wav(mono: np.ndarray, sr: int = TARGET_RATE) -> bytes:
    """float32 [-1,1] 单声道 → 16-bit PCM WAV 字节。"""
    pcm = (np.clip(mono, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)
    return buf.getvalue()
