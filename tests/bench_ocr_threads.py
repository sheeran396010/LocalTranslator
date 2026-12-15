# -*- coding: utf-8 -*-
"""OCR 线程数基准：同一条流水线，只改 onnxruntime 的 intra_op_num_threads。

    .venv\\Scripts\\python.exe tests\\bench_ocr_threads.py

输出每个（图像 × 线程数）的：
    wall  单次耗时（ms，多次取最小，避开调度抖动）
    cpu   单次消耗的 CPU 时间（ms，含所有线程）
    cores 有效并行度 = cpu / wall
    /s    按实时模式"每秒 2 次 OCR"折算的持续 CPU 占用（核）
"""
from __future__ import annotations

import os
import statistics
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
sys.path.insert(0, str(APP))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from rapidocr import RapidOCR  # noqa: E402

from ocr import trim_uniform_border  # noqa: E402

FONT_ZH = "C:/Windows/Fonts/msyh.ttc"
THREADS = [2, 4, 6, 8, 0]          # 0 = 用 ORT 默认（本机 12 个逻辑核）
ROUNDS = 2
RUNS = 6


def make(width: int, height: int, lines: list[str], size: int) -> Image.Image:
    img = Image.new("RGB", (width, height), "white")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT_ZH, size)
    y = max(0, (height - size * len(lines) * 12 // 10) // 2)
    for line in lines:
        d.text((16, y), line, font=f, fill=(20, 20, 20))
        y += int(size * 1.35)
    return img


def bgr(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("RGB"))[:, :, ::-1].copy()


def build_engine(threads: int) -> RapidOCR:
    """与 app/ocr.py 的默认引擎完全一致，只额外指定线程数。"""
    params = {
        "Global.use_cls": False,
        "Det.limit_type": "max",
        "Det.limit_side_len": 960,
    }
    if threads:
        params["EngineConfig.onnxruntime.intra_op_num_threads"] = threads
        params["EngineConfig.onnxruntime.inter_op_num_threads"] = 1
    return RapidOCR(params=params)


def run_once(engine: RapidOCR, img: Image.Image) -> None:
    engine(bgr(trim_uniform_border(img)))


def bench(engine: RapidOCR, img: Image.Image) -> tuple[float, float]:
    for _ in range(2):
        run_once(engine, img)
    walls, cpus = [], []
    for _ in range(RUNS):
        c0, t0 = time.process_time(), time.perf_counter()
        run_once(engine, img)
        walls.append((time.perf_counter() - t0) * 1000)
        cpus.append((time.process_time() - c0) * 1000)
    return min(walls), min(cpus)


def sustained(engine: RapidOCR, img: Image.Image, seconds: float = 6.0) -> float:
    """满负荷连续跑一段，返回实际占用的核数（CPU 时间 / 墙钟）。"""
    t0, c0 = time.perf_counter(), time.process_time()
    n = 0
    while time.perf_counter() - t0 < seconds:
        run_once(engine, img)
        n += 1
    return (time.process_time() - c0) / (time.perf_counter() - t0)


def main() -> int:
    print(f"logical cpus: {os.cpu_count()}")
    images = {
        "字幕条 1124×60": make(1124, 60, ["当这是二手书店收书估价吗！"], 26),
        "宽条 1920×120": make(1920, 120, ["Screenshot translation never uploads anything."], 26),
        "区域 1400×400 三行": make(1400, 400, [
            "人工智能正在改变世界。",
            "本地推理让隐私更安全，因为所有数据都留在你的电脑上。",
            "这对处理敏感文档特别有用。",
        ], 24),
        "小字 900×50 16px": make(900, 50, ["本地推理保护隐私"], 16),
    }

    engines = {}
    for th in THREADS:
        t0 = time.perf_counter()
        engines[th] = build_engine(th)
        print(f"engine intra_op={th or 'default'}: {time.perf_counter() - t0:.1f}s", flush=True)

    print()
    header = f"{'图像':<20}{'线程':>6}{'wall(ms)':>10}{'cpu(ms)':>9}{'有效核':>8}{'2次/秒占用':>12}"
    print(header)
    print("-" * 74)

    rows = {}
    for name, img in images.items():
        cells = {}
        for _ in range(ROUNDS):
            for th in THREADS:
                wall, cpu = bench(engines[th], img)
                prev = cells.get(th)
                cells[th] = (min(prev[0], wall), min(prev[1], cpu)) if prev else (wall, cpu)
        rows[name] = cells
        base = cells[THREADS[0]][0]
        for th in THREADS:
            wall, cpu = cells[th]
            cores = cpu / wall if wall else 0
            print(f"{name:<20}{th or 'def':>6}{wall:>10.1f}{cpu:>9.1f}"
                  f"{cores:>8.2f}{2 * cpu / 1000:>12.2f}")
        print()

    print("=== 满负荷持续跑 6 秒（实际占用核数）===")
    for th in (2, 6, 8):
        cores = sustained(engines[th], images["字幕条 1124×60"])
        print(f"  intra_op={th:>2}: {cores:.2f} 核  ({100 * cores / os.cpu_count():.0f}% 总 CPU)")

    print("\n=== 相对默认(12线程)的延迟 ===")
    for name, cells in rows.items():
        base = cells[0][0]
        parts = [f"{th or 'def'}线程 {cells[th][0] / base * 100:>5.0f}%"
                 for th in THREADS[:-1]]
        print(f"  {name:<20} " + "  ".join(parts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
