#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""og-image.png (1200×630) — 맞춤법 맞추기 / Spelling Quiz / Learn Korean 공유 카드."""
import pathlib
from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "public" / "og-image.png"
FONT = "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf"

W, H = 1200, 630
PAPER = (247, 241, 227)
PAPER2 = (238, 228, 206)
INK = (43, 42, 76)
RED = (217, 72, 59)
GREEN = (31, 138, 92)
MUTED = (110, 104, 92)
CARD = (255, 253, 247)


def f(size):
    return ImageFont.truetype(FONT, size)


img = Image.new("RGB", (W, H), PAPER)
d = ImageDraw.Draw(img)

# 노트 줄 배경
for y in range(0, H, 44):
    d.line([(0, y), (W, y)], fill=PAPER2, width=1)

# 왼쪽 빨간 여백선
d.line([(70, 0), (70, H)], fill=(235, 190, 182), width=3)

# 상단 브랜드
d.rounded_rectangle([100, 42, 420, 100], radius=29, fill=INK)
d.text((120, 52), "spell.1yeol.com", font=f(30), fill=PAPER)

# 헤드라인
d.text((104, 122), "맞춤법 맞추기", font=f(78), fill=INK, stroke_width=2, stroke_fill=INK)
d.text((108, 222), "Korean · English · Learn Korean Spelling Quiz", font=f(31), fill=MUTED)

# 문제 카드 2장
cards = [
    ("되 vs 돼", "이제 밥을 먹어도 돼", "되어 → 돼", RED),
    ("their vs there", "The students left their books", "their = belonging to them", GREEN),
]
y0 = 292
for i, (title, sent, hint, color) in enumerate(cards):
    x = 104 + i * 506
    w, h = 480, 212
    d.rounded_rectangle([x + 8, y0 + 8, x + w + 8, y0 + h + 8], radius=22, fill=(220, 210, 190))
    d.rounded_rectangle([x, y0, x + w, y0 + h], radius=22, fill=CARD, outline=INK, width=3)
    d.rounded_rectangle([x + 24, y0 + 24, x + 46, y0 + 46], radius=6, fill=color)
    d.text((x + 60, y0 + 18), title, font=f(36), fill=INK)
    d.text((x + 26, y0 + 84), sent, font=f(27), fill=INK)
    d.line([(x + 26, y0 + 136), (x + w - 26, y0 + 136)], fill=(214, 206, 190), width=2)
    d.text((x + 26, y0 + 152), hint, font=f(25), fill=color)

# 하단 기능 배지
badges = ["Speed 10", "Survival", "Review", "Live Top 10", "PNG card", "100 + 100 + 50"]
x = 104
for b in badges:
    tw = d.textlength(b, font=f(23))
    d.rounded_rectangle([x, 540, x + tw + 36, 588], radius=24, fill=(255, 253, 247), outline=INK, width=2)
    d.text((x + 18, 549), b, font=f(23), fill=INK)
    x += tw + 52

OUT.parent.mkdir(parents=True, exist_ok=True)
img.save(OUT, "PNG", optimize=True)
print("wrote", OUT, OUT.stat().st_size, "bytes", img.size)
