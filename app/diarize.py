# -*- coding: utf-8 -*-
"""实时说话人分割：sherpa-onnx 的 pyannote 分割 + CAM++ 嵌入。

把"谁在说话"的换人点当作实时断句信号：
  - turns(audio)：对一段 16k 音频跑 diarization，返回 [(start, end, speaker)]（秒）；
  - split(audio)：一整段音频按说话人切开（兜底，比如静音片段的二次切分）；
  - turn_cut(audio)：实时切点——找第一个"确认换人"的边界（样本下标），没有就 None。

模型（都在 app\\spk\\ 下，随程序打包）：
  pyannote_segmentation_3_0.onnx  分割（谁在说话/换人），MIT（CNRS）
  campplus_zh_en_16k.onnx         声纹嵌入（区分是不是同一个人）
"""
from __future__ import annotations

import numpy as np

import paths

SAMPLE_RATE = 16000
CONFIRM_SECONDS = 0.6       # 新说话人持续这么久才认定换人
MIN_TURN_SECONDS = 0.4      # 一段轮次最短
MIN_PART_SECONDS = 0.5      # 切开后每段最短
CLUSTER_THRESHOLD = 0.5     # 聚类阈值（同一人合并）
MIN_DURATION_ON = 0.2       # 分割模型：语音最短
MIN_DURATION_OFF = 0.3      # 分割模型：语音间最短静音
MERGE_GAP_SECONDS = 0.35    # 同一说话人 <0.35s 的小停顿并成一轮


class Diarizer:
    def __init__(self, seg_model=None, emb_model=None):
        import sherpa_onnx

        seg = seg_model or paths.find_speaker_segmentation_model()
        emb = emb_model or paths.find_speaker_model()
        if seg is None:
            raise FileNotFoundError(
                "找不到说话人分割模型（spk\\pyannote_segmentation_3_0.onnx）"
            )
        if emb is None:
            raise FileNotFoundError(
                "找不到说话人嵌入模型（spk\\campplus_zh_en_16k.onnx）"
            )
        cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=str(seg)
                ),
                num_threads=1,
                debug=False,
                provider="cpu",
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(emb), num_threads=1, debug=False, provider="cpu"
            ),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=-1, threshold=CLUSTER_THRESHOLD
            ),
            min_duration_on=MIN_DURATION_ON,
            min_duration_off=MIN_DURATION_OFF,
        )
        self._diar = sherpa_onnx.OfflineSpeakerDiarization(cfg)
        self.last_error = ""

    # ---------- 原始结果 ----------
    def turns(self, audio) -> list[tuple[float, float, int]]:
        """对 16k 单声道音频跑一次 diarization：[(start, end, speaker)]（秒）。"""
        a = np.asarray(audio, dtype=np.float32)
        if a.size < int(0.4 * SAMPLE_RATE):
            return []
        res = self._diar.process(a)
        return [
            (float(s.start), float(s.end), int(s.speaker))
            for s in res.sort_by_start_time()
        ]

    @staticmethod
    def _runs(turns, gap: float = MERGE_GAP_SECONDS):
        """同一说话人的相邻段（小停顿/重叠）并成一轮：[(start, end, speaker)]。"""
        runs: list[list] = []
        for s, e, spk in turns:
            if runs and runs[-1][2] == spk and s <= runs[-1][1] + gap:
                runs[-1][1] = max(runs[-1][1], e)
            else:
                runs.append([s, e, spk])
        return runs

    # ---------- 实时切点 ----------
    def turn_cut(self, audio, confirm: float = CONFIRM_SECONDS) -> int | None:
        """找第一个"确认换人"的边界，返回样本下标；没有返回 None。"""
        try:
            turns = self.turns(audio)
        except Exception as e:  # noqa: BLE001
            self.last_error = str(e)
            return None
        runs = self._runs(turns)
        for i in range(1, len(runs)):
            start, end, spk = runs[i]
            prev_spk = runs[i - 1][2]
            if spk == prev_spk or start < MIN_TURN_SECONDS:
                continue
            if end - start >= confirm:
                return int(round(start * SAMPLE_RATE))
        return None

    # ---------- 整段切分（兜底） ----------
    def split(self, audio, min_part: float = MIN_PART_SECONDS) -> list[tuple[int, int]]:
        """一段音频按说话人切开：[(start, end)]（样本下标）。"""
        audio = np.asarray(audio, dtype=np.float32)
        n = len(audio)
        try:
            turns = self.turns(audio)
        except Exception as e:  # noqa: BLE001
            self.last_error = str(e)
            return [(0, n)]
        runs = self._runs(turns)
        if len(runs) <= 1:
            return [(0, n)]
        sr = SAMPLE_RATE
        sr_min = int(min_part * sr)
        points = [0]
        for i in range(1, len(runs)):
            if runs[i][2] == runs[i - 1][2]:
                continue
            b = int(round(runs[i][0] * sr))
            if b - points[-1] >= sr_min and n - b >= sr_min:
                points.append(b)
        points.append(n)
        return [(points[j], points[j + 1]) for j in range(len(points) - 1)]
