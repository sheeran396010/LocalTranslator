# -*- coding: utf-8 -*-
r"""路径解析：同时支持"源码运行"和"打包后的 exe"两种形态。

打包布局（PyInstaller onedir）：
    LocalTranslator\
      LocalTranslator.exe
      _internal\            <- PyInstaller 运行时
      runtime\              <- llama-server.exe + CUDA dll
      models\               <- *.gguf（可随时替换）

源码布局（开发时）：
    <project>\app\*.py
    <project>\llama.cpp\llama-server.exe
    <project>\models\*.gguf

不在代码里写死任何机器相关的绝对路径：查找顺序永远是
    环境变量 LT_SERVER / LT_MODEL -> exe 旁边 -> 上一级目录
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "猫抓翻译"
APP_VERSION = "1.6.20.1"
DEFAULT_PORT = 8080


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """exe 所在目录（打包后）或 app 源码目录（开发时）。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def app_icon_file() -> Path | None:
    """窗口图标用的 PNG：打包后在 exe 旁，开发时在 build/ 下。"""
    root = app_dir()
    return _first_file([
        root / "app_icon.png",
        root / "build" / "app_icon.png",
        root.parent / "build" / "app_icon.png",
    ])


def _first_file(cands: list[Path]) -> Path | None:
    for c in cands:
        try:
            if c.is_file():
                return c
        except OSError:
            continue
    return None


def find_server() -> Path | None:
    """定位 llama-server.exe。环境变量 LT_SERVER 优先。"""
    env = os.environ.get("LT_SERVER")
    root = app_dir()
    cands = [
        Path(env) if env else None,
        root / "runtime" / "llama-server.exe",
        root.parent / "llama.cpp" / "llama-server.exe",
    ]
    return _first_file([c for c in cands if c is not None])


def find_model() -> Path | None:
    """定位 .gguf 模型：有多个时取"最新修改"的那个。环境变量 LT_MODEL 优先。"""
    env = os.environ.get("LT_MODEL")
    if env and Path(env).is_file():
        return Path(env)

    for d in (app_dir() / "models", app_dir().parent / "models"):
        if not d.is_dir():
            continue
        ggufs = [g for g in d.glob("*.gguf") if g.is_file()]
        if not ggufs:
            continue
        # 按修改时间取最新：用户把新模型丢进目录即生效，无需改名
        return max(ggufs, key=lambda g: g.stat().st_mtime)
    return None


def find_asr_models() -> tuple[Path | None, Path | None]:
    """定位语音转文字模型，返回 (decoder, mmproj)。

    环境变量 LT_ASR_MODEL / LT_ASR_MMPROJ 优先；否则扫 `models\\asr\\`：
    文件名含 mmproj 的是音频编码器，其余的 .gguf 是解码器（有多个取最新修改的）。
    """
    env_m = os.environ.get("LT_ASR_MODEL")
    env_p = os.environ.get("LT_ASR_MMPROJ")
    model = Path(env_m) if env_m and Path(env_m).is_file() else None
    proj = Path(env_p) if env_p and Path(env_p).is_file() else None
    if model is not None and proj is not None:
        return model, proj

    for d in (app_dir() / "models" / "asr", app_dir().parent / "models" / "asr"):
        if not d.is_dir():
            continue
        ggufs = [g for g in d.glob("*.gguf") if g.is_file()]
        if not ggufs:
            continue
        with_proj = [g for g in ggufs if "mmproj" in g.name.lower()]
        decoders = [g for g in ggufs if g not in with_proj]
        if decoders and with_proj:
            pick = lambda xs: max(xs, key=lambda g: g.stat().st_mtime)  # noqa: E731
            return model or pick(decoders), proj or pick(with_proj)
    return model, proj


def find_vad_model() -> Path | None:
    """Silero VAD 的 ONNX 模型（随程序打包在 vad\\ 下）。环境变量 LT_VAD_MODEL 优先。"""
    env = os.environ.get("LT_VAD_MODEL")
    base = getattr(sys, "_MEIPASS", None)
    cands = [Path(env) if env else None]
    if base:
        cands.append(Path(base) / "vad" / "silero_vad.onnx")
    cands.append(Path(__file__).resolve().parent / "vad" / "silero_vad.onnx")
    cands.append(app_dir() / "vad" / "silero_vad.onnx")
    return _first_file([c for c in cands if c is not None])


def find_speaker_segmentation_model() -> Path | None:
    """pyannote segmentation 3.0 的 ONNX 模型（随程序打包在 spk\\ 下）。"""
    env = os.environ.get("LT_SPEAKER_SEG_MODEL")
    base = getattr(sys, "_MEIPASS", None)
    cands = [Path(env) if env else None]
    if base:
        cands.append(Path(base) / "spk" / "pyannote_segmentation_3_0.onnx")
    cands.append(Path(__file__).resolve().parent / "spk" / "pyannote_segmentation_3_0.onnx")
    cands.append(app_dir() / "spk" / "pyannote_segmentation_3_0.onnx")
    return _first_file([c for c in cands if c is not None])


def find_speaker_model() -> Path | None:
    """说话人嵌入模型（sherpa-onnx 的 CAM++ zh/en 16k，随程序打包在 spk\\ 下）。"""
    env = os.environ.get("LT_SPEAKER_MODEL")
    base = getattr(sys, "_MEIPASS", None)
    cands = [Path(env) if env else None]
    if base:
        cands.append(Path(base) / "spk" / "campplus_zh_en_16k.onnx")
    cands.append(Path(__file__).resolve().parent / "spk" / "campplus_zh_en_16k.onnx")
    cands.append(app_dir() / "spk" / "campplus_zh_en_16k.onnx")
    return _first_file([c for c in cands if c is not None])


def describe() -> str:
    srv = find_server()
    mdl = find_model()
    asr_model, asr_proj = find_asr_models()
    return (
        f"frozen={is_frozen()}\n"
        f"app_dir={app_dir()}\n"
        f"server={srv or '<未找到>'}\n"
        f"model={mdl or '<未找到>'}\n"
        f"asr_model={asr_model or '<未找到>'}\n"
        f"asr_mmproj={asr_proj or '<未找到>'}"
    )
