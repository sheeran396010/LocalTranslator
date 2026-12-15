# -*- coding: utf-8 -*-
"""量化 dHash 的"盲区"：同位置、字数相近的不同字幕，哈希会不会被判成"没变"。

用法: .venv\\Scripts\\python.exe tests\\hash_blindspot.py
"""
from __future__ import annotations

import itertools
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT = "C:/Windows/Fonts/msyh.ttc"


def dhash(img: Image.Image, size: int) -> int:
    g = img.convert("L").resize((size, size - 1), Image.BILINEAR)
    a = np.asarray(g, dtype=np.int16)
    bits = 0
    for b in (a[:, 1:] > a[:, :-1]).flatten():
        bits = (bits << 1) | int(b)
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def render(text: str, size: int = 26, w: int = 720, h: int = 60) -> Image.Image:
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, size)
    d.text((16, 10), text, font=f, fill=(20, 20, 20))
    return img


PAIRS = [
    # (说明, 上一句, 下一句) 字幕常见的"换句但版式几乎一样"
    ("换人名", "他说他不知道这件事", "他说她不知道这件事"),
    ("换动词", "我们今天要去哪里吃饭", "我们今天要去哪里玩呢"),
    ("换数字", "这是第 3 章的内容", "这是第 8 章的内容"),
    ("换量词", "他买了三个苹果", "他买了五个苹果"),
    ("完全换句", "人工智能正在改变世界", "本地推理保护你的隐私"),
    ("英文换词", "Screenshot translation never uploads", "Screenshot translation never downloads"),
]


def main() -> int:
    print(f"{'场景':<10}{'9x8 汉明':>10}{'16x16 汉明':>12}{'16x16 判定':>12}")
    print("-" * 48)
    worst = []
    for label, a, b in PAIRS:
        ia, ib = render(a), render(b)
        d9, d16 = hamming(dhash(ia, 9), dhash(ib, 9)), hamming(dhash(ia, 16), dhash(ib, 16))
        verdict = "漏判(≤3)" if d16 <= 3 else "能发现"
        worst.append((label, d9, d16, verdict, a, b))
        print(f"{label:<10}{d9:>10}{d16:>12}{verdict:>12}")

    # 随机组合：同一批字幕两两比对，看有多少对落在容差内
    texts = [
        "他说他不知道这件事", "他说她不知道这件事", "我们今天要去哪里吃饭",
        "我们今天要去哪里玩呢", "这是第 3 章的内容", "这是第 8 章的内容",
        "他买了三个苹果", "他买了五个苹果", "人工智能正在改变世界",
        "本地推理保护你的隐私", "请把这句话翻译得正式一点", "请把这句话翻译得客气一点",
    ]
    imgs = [render(t) for t in texts]
    hits9 = hits16 = total = 0
    for i, j in itertools.combinations(range(len(texts)), 2):
        total += 1
        if hamming(dhash(imgs[i], 9), dhash(imgs[j], 9)) <= 3:
            hits9 += 1
        if hamming(dhash(imgs[i], 16), dhash(imgs[j], 16)) <= 3:
            hits16 += 1
    print()
    print(f"两两组合 {total} 对：9x8 落在容差内 {hits9} 对（{hits9/total:.0%}），"
          f"16x16 落在容差内 {hits16} 对（{hits16/total:.0%}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
