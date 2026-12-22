# -*- coding: utf-8 -*-
"""把 build/app_icon.png 转成 Windows 图标 build/app.ico。

源图是 1254×1254 的猫爪 PNG；这里用 LANCZOS 重采样出 16–256 的全部尺寸，
一次性写进多帧 ICO，供 PyInstaller 和 Qt 窗口图标使用。
"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "app_icon.png"
OUT = ROOT / "app.ico"
SIZES = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]


def main() -> None:
    if not SRC.exists():
        raise SystemExit(f"找不到源图标: {SRC}")
    img = Image.open(SRC).convert("RGBA")
    # 长宽比不是 1:1 时居中裁成正方形，避免图标被拉扁
    side = min(img.size)
    left = (img.width - side) // 2
    top = (img.height - side) // 2
    img = img.crop((left, top, left + side, top + side))

    frames = []
    for w, h in SIZES:
        frame = img.resize((w, h), Image.LANCZOS)
        frames.append(frame)
    # 以最大帧为主图，其余作为 sizes 参数写入
    frames[0].save(OUT, format="ICO", sizes=SIZES, append_images=frames[1:])
    print(f"icon -> {OUT} ({OUT.stat().st_size} bytes, {len(SIZES)} sizes)")


if __name__ == "__main__":
    main()
