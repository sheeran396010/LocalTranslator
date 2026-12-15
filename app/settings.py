# -*- coding: utf-8 -*-
"""设置持久化：JSON 存在应用目录（便携），目录不可写时退回 LOCALAPPDATA。

保存项：目标语言、浮窗字号/透明度、单次浮窗自动关闭、历史条数、快捷键、
        当前页、窗口位置尺寸。
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from PySide6.QtCore import QObject, Signal

import paths

DEFAULT_HOTKEYS = {
    "capture": "alt+q",
    "live": "alt+r",
    "pause": "alt+p",
    "stop": "alt+w",
}

# 滑块/输入框的取值范围，UI 与校验共用
OPACITY_RANGE = (25, 95)
FONT_RANGE = (12, 32)
AUTOCLOSE_RANGE = (0, 60)
HISTORY_RANGE = (20, 2000)

# OCR 线程数候选：0 = 交给 onnxruntime 决定；实测本机 4（4 个 P 核）最优
OCR_THREAD_CHOICES = (0, 2, 4, 6, 8)

# 实时抓取间隔（毫秒）：轮询周期，用户可自己填
LIVE_INTERVAL_RANGE = (100, 5000)

# 语音翻译（VAD 断句 / 最长段）
VAD_THRESHOLD_RANGE = (0.30, 0.90)
VAD_MIN_SILENCE_RANGE = (200, 1500)
VAD_MAX_SPEECH_RANGE = (3, 30)

# "恢复默认设置"重置偏好设置，但不迁移会话状态（窗口位置/当前页面/配置版本）
RESET_EXCLUDE = ("window", "page", "ui_schema")

# 语音转文字可选语言（与 asr.ASR_LANGS 一致，这里避免 settings 依赖 asr/numpy）
ASR_LANG_CODES = ("zh", "en", "ja", "ko", "es", "fr", "de", "it", "pt", "nl", "pl", "vi", "ar", "el")

DEFAULTS = {
    "target": "auto",          # "auto" 或语种 code
    "opacity": 60,             # 浮窗遮罩透明度 25-95（%）；实时/单次/语音共用
    "font_size": 17,           # 浮窗译文字号 12-32（px）
    "autoclose_sec": 0,        # 单次结果浮窗自动关闭秒数，0 = 不自动关
    "history_max": 200,        # 历史最多保留条数
    "ocr_threads": 4,          # OCR 线程数，0 = 不限制（实测 4 最优）
    "live_interval_ms": 500,   # 实时翻译抓取间隔 100-5000 ms
    "asr_language": "zh",      # 语音识别语言，必选（ASR_LANG_CODES 里的 code）
    "speech_target": "zh",     # 语音翻译的目标语言
    "vad_threshold": 0.5,      # Silero VAD 语音概率阈值 0.30-0.90
    "vad_min_silence_ms": 450, # 连续静音多久断句 200-1500 ms
    "vad_max_speech_s": 12,    # 最长语音段 3-30 s（超过强制切）
    "speaker_split": True,     # 说话人变化时切句
    "ui_schema": 2,            # 页面索引版本：2 = 截图翻译/语音转文字/历史/设置
    "page": 0,                 # 当前页签 0/1/2/3
    "window": None,            # [x, y, w, h]
    "live_size": None,         # 实时浮窗 [w, h]
    "hotkeys": dict(DEFAULT_HOTKEYS),
}


def _settings_path() -> Path:
    for base in (paths.app_dir(), Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "LocalTranslator"):
        try:
            base.mkdir(parents=True, exist_ok=True)
            probe = base / ".write_test"
            probe.write_text("x", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return base / "settings.json"
        except Exception:  # noqa: BLE001
            continue
    return Path.home() / "LocalTranslator-settings.json"


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except Exception:  # noqa: BLE001
        return default


def _clamp_float(value, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except Exception:  # noqa: BLE001
        return default


class Settings(QObject):
    """带变更信号的轻量设置对象。"""

    changed = Signal(str, object)

    def __init__(self, path: Path | None = None):
        super().__init__()
        self.path = Path(path) if path else _settings_path()
        self._data: dict = dict(DEFAULTS)
        self._data["hotkeys"] = dict(DEFAULT_HOTKEYS)
        self._load()

    # ---------- 读写 ----------
    def _normalize(self, key: str, value, default):
        """把单个配置值校验/夹取到合法范围；加载与运行时 set 共用。"""
        if key == "opacity":
            return _clamp_int(value, default, *OPACITY_RANGE)
        if key == "font_size":
            return _clamp_int(value, default, *FONT_RANGE)
        if key == "autoclose_sec":
            return _clamp_int(value, default, *AUTOCLOSE_RANGE)
        if key == "history_max":
            return _clamp_int(value, default, *HISTORY_RANGE)
        if key == "live_interval_ms":
            return _clamp_int(value, default, *LIVE_INTERVAL_RANGE)
        if key == "ocr_threads":
            try:
                parsed = int(value)
            except Exception:  # noqa: BLE001
                parsed = default
            return parsed if parsed in OCR_THREAD_CHOICES else default
        if key == "hotkeys":
            merged = dict(DEFAULT_HOTKEYS)
            if isinstance(value, dict):
                for action in DEFAULT_HOTKEYS:
                    combo = value.get(action)
                    if isinstance(combo, str):
                        merged[action] = combo.strip().lower()
            return merged
        if key == "target":
            if value != "auto" and value not in dict(paths_langs()):
                return default
            return value
        if key == "window":
            if (isinstance(value, (list, tuple)) and len(value) == 4
                    and all(isinstance(v, int) for v in value)):
                return [int(v) for v in value]
            return None
        if key == "live_size":
            if (isinstance(value, (list, tuple)) and len(value) == 2
                    and all(isinstance(v, int) and v > 0 for v in value)):
                return [int(v) for v in value]
            return None
        if key == "asr_language":
            return value if value in ASR_LANG_CODES else default
        if key == "speech_target":
            return value if value in dict(paths_langs()) else default
        if key == "vad_threshold":
            return round(_clamp_float(value, default, *VAD_THRESHOLD_RANGE), 2)
        if key == "vad_min_silence_ms":
            return _clamp_int(value, default, *VAD_MIN_SILENCE_RANGE)
        if key == "vad_max_speech_s":
            return _clamp_int(value, default, *VAD_MAX_SPEECH_RANGE)
        if key == "speaker_split":
            return value if isinstance(value, bool) else default
        if key == "page":
            return value if value in (0, 1, 2, 3) else default
        return value

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        if not isinstance(raw, dict):
            return
        # 迁移旧配置：早期实时/单次是两个独立透明度，现在合并为一个。
        # 两者都存在时优先保留用户改过的那个；都改过则保留 opacity。
        if "opacity_single" in raw:
            if "opacity" not in raw:
                raw["opacity"] = raw["opacity_single"]
            else:
                try:
                    live_val = int(raw["opacity"])
                    single_val = int(raw["opacity_single"])
                except Exception:  # noqa: BLE001
                    pass
                else:
                    if live_val == 60 and single_val != 92:
                        raw["opacity"] = raw["opacity_single"]
            raw.pop("opacity_single", None)
        for key, default in DEFAULTS.items():
            if key not in raw:
                continue
            self._data[key] = self._normalize(key, raw[key], default)

        # 1.6.7 在"截图翻译"和"历史"之间插入了"语音转文字"：
        # 旧版 page 1/2（历史/设置）要各往后挪一位
        schema = raw.get("ui_schema", 1)
        if schema < 2 and self._data.get("page") in (1, 2):
            self._data["page"] = int(self._data["page"]) + 1
        self._data["ui_schema"] = 2

    def save(self) -> None:
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 访问 ----------
    def get(self, key: str):
        return self._data.get(key, DEFAULTS.get(key))

    def set(self, key: str, value, save: bool = True) -> None:
        if key in DEFAULTS:
            value = self._normalize(key, value, DEFAULTS[key])
        if self._data.get(key) == value:
            return
        self._data[key] = value
        if save:
            self.save()
        self.changed.emit(key, value)

    def reset_defaults(self) -> None:
        """恢复可配置项的默认值；窗口几何/页面等会话状态不动。"""
        for key, default in DEFAULTS.items():
            if key in RESET_EXCLUDE:
                continue
            value = copy.deepcopy(default)
            if self._data.get(key) == value:
                continue
            self._data[key] = value
            self.changed.emit(key, copy.deepcopy(value))
        self.save()

    # ---------- 快捷键 ----------
    def hotkeys(self) -> dict[str, str]:
        value = self._data.get("hotkeys")
        merged = dict(DEFAULT_HOTKEYS)
        if isinstance(value, dict):
            for k in DEFAULT_HOTKEYS:
                v = value.get(k)
                if isinstance(v, str):
                    merged[k] = v
        return merged

    def set_hotkey(self, action: str, combo: str) -> None:
        if action not in DEFAULT_HOTKEYS:
            return
        mapping = self.hotkeys()
        mapping[action] = (combo or "").strip().lower()
        self.set("hotkeys", mapping)

    def reset_hotkeys(self) -> None:
        self.set("hotkeys", dict(DEFAULT_HOTKEYS))


def paths_langs() -> list[tuple[str, str]]:
    """避免顶层 import langs（settings 可能被无 Qt 环境导入）。"""
    try:
        import langs

        return langs.LANGS
    except Exception:  # noqa: BLE001
        return []
