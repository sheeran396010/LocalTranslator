# -*- coding: utf-8 -*-
"""语音活动检测：Silero VAD v6（ONNX，CPU）。

流式使用：把 16 kHz 单声道 float32 音频按时序喂进来，它会在"说完一句"后
把完整的语音段吐出来（按静音点切句，不会把词从中间切开）。
不使用 torch —— 直接跑 silero_vad.onnx（2.1 MB）。
"""
from __future__ import annotations

import numpy as np

import paths

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512              # 32 ms @ 16 kHz
CONTEXT_SAMPLES = 64
FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE


class SileroVad:
    """对单帧（512 样本）给出语音概率。状态在帧之间保持。"""

    def __init__(self, model_path=None):
        import onnxruntime as ort

        path = model_path or paths.find_vad_model()
        if path is None:
            raise FileNotFoundError("找不到 Silero VAD 模型（vad\\silero_vad.onnx）")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(path), providers=["CPUExecutionProvider"], sess_options=opts
        )
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(CONTEXT_SAMPLES, dtype=np.float32)

    def prob(self, frame: np.ndarray) -> float:
        """frame: 512 个 float32 样本，返回 [0,1] 的语音概率。"""
        x = np.concatenate([self._context, frame.astype(np.float32, copy=False)])
        x = x[None, :]                       # (1, 576)
        out, state = self._session.run(None, {
            "input": x,
            "state": self._state,
            "sr": np.array(SAMPLE_RATE, dtype=np.int64),
        })
        self._state = np.asarray(state, dtype=np.float32)
        self._context = x[0, -CONTEXT_SAMPLES:].copy()
        return float(out[0, 0])


class SpeechSegmenter:
    """流式切句器：吃 16k 单声道 float32 任意长度块，吐完整句子（float32 片段）。

    判定：概率 > threshold 进入语音；连续静音 >= min_silence 收句；
    单句最长 max_speech（超长强制切）；短于 min_speech 的噪声丢弃。
    """

    def __init__(self, vad=None, threshold: float = 0.5,
                 min_silence: float = 0.45, min_speech: float = 0.25,
                 max_speech: float = 12.0, pre_roll: float = 0.064):
        self._vad = vad or SileroVad()
        self._threshold = float(threshold)
        self._min_silence = max(1, int(round(min_silence / FRAME_SECONDS)))
        self._min_speech = max(1, int(round(min_speech / FRAME_SECONDS)))
        self._max_speech = max(1, int(round(max_speech / FRAME_SECONDS)))
        self._pre_roll = max(0, int(round(pre_roll / FRAME_SECONDS)))
        self._pending = np.zeros(0, dtype=np.float32)
        self._pre: list[np.ndarray] = []
        self._frames: list[np.ndarray] = []
        self._silence = 0
        self._in_speech = False

    def reset(self) -> None:
        self._pending = np.zeros(0, dtype=np.float32)
        self._pre = []
        self._frames = []
        self._silence = 0
        self._in_speech = False
        try:
            self._vad.reset()
        except Exception:  # noqa: BLE001
            pass

    def feed(self, samples: np.ndarray) -> list[np.ndarray]:
        """喂入一段音频，返回这段音频内结束的语音段列表。"""
        out: list[np.ndarray] = []
        if samples is None or len(samples) == 0:
            return out
        self._pending = np.concatenate(
            [self._pending, np.asarray(samples, dtype=np.float32)]
        )
        while len(self._pending) >= FRAME_SAMPLES:
            frame = self._pending[:FRAME_SAMPLES]
            self._pending = self._pending[FRAME_SAMPLES:]
            try:
                prob = self._vad.prob(frame)
            except Exception:  # noqa: BLE001
                prob = 0.0
            if not self._in_speech:
                if prob > self._threshold:
                    self._in_speech = True
                    self._frames = list(self._pre) + [frame]
                    self._silence = 0
                else:
                    self._pre.append(frame)
                    if len(self._pre) > self._pre_roll:
                        self._pre = self._pre[-self._pre_roll:] if self._pre_roll else []
                continue
            self._frames.append(frame)
            if prob < self._threshold:
                self._silence += 1
            else:
                self._silence = 0
            if self._silence >= self._min_silence or len(self._frames) >= self._max_speech:
                seg = self._take_segment()
                if seg is not None:
                    out.append(seg)
                self._in_speech = False
                self._frames = []
                self._pre = []
                self._silence = 0
        return out

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def active_audio(self) -> np.ndarray:
        """当前正在说话的缓冲音频（还没结束的那一段）；不在说话时为空。"""
        if not self._in_speech or not self._frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self._frames)

    def cut_active(self, n_samples: int) -> np.ndarray | None:
        """从当前语音段的开头切出 n_samples 个样本并返回，剩余继续留在当前段。

        用于"连续说话时换人即切句"：说话状态不变，只把前面说完的部分交出去。
        """
        if not self._in_speech or not self._frames:
            return None
        n = max(0, int(n_samples))
        if n <= 0:
            return None
        total = sum(len(f) for f in self._frames)
        if n >= total:
            out = np.concatenate(self._frames)
            self._frames = []
            self._silence = 0
            return out
        out_frames: list[np.ndarray] = []
        rest: list[np.ndarray] = []
        acc = 0
        for f in self._frames:
            if acc + len(f) <= n:
                out_frames.append(f)
                acc += len(f)
            else:
                k = n - acc
                if k > 0:
                    out_frames.append(f[:k])
                    acc += k
                    f = f[k:]
                rest.append(f)
        self._frames = rest
        self._silence = 0
        return np.concatenate(out_frames) if out_frames else None

    def flush(self) -> list[np.ndarray]:
        """收尾：把还没结束的语音段交出去（停止翻译时调用）。"""
        out: list[np.ndarray] = []
        if self._in_speech:
            seg = self._take_segment(trim=False)
            if seg is not None:
                out.append(seg)
        self._in_speech = False
        self._frames = []
        self._pre = []
        self._silence = 0
        self._pending = np.zeros(0, dtype=np.float32)
        return out

    def _take_segment(self, trim: bool = True):
        frames = self._frames
        if trim and self._silence > 0 and self._silence < len(frames):
            frames = frames[:-self._silence]
        if len(frames) < self._min_speech:
            return None
        return np.concatenate(frames)
