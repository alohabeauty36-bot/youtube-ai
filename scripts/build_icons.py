"""Tạo bộ icon phẳng cho slide kiểu GIẢI THÍCH từ font Noto Color Emoji (ảnh Apache License 2.0, Google).

Chạy một lần khi cần thêm icon (cần font NotoColorEmoji.ttf trên máy, vd. gói fonts-noto-color-emoji trên Ubuntu):
    python scripts/build_icons.py [đường_dẫn_font]
Kết quả: backend/ev_studio/assets/icons/<tên>.png (đã commit sẵn, app không cần font emoji lúc chạy).
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from ev_studio.services.media.explainer import EXTRA_ICONS, ICONS  # noqa: E402

OUT = ROOT / "backend" / "ev_studio" / "assets" / "icons"
FONT = sys.argv[1] if len(sys.argv) > 1 else "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    f = ImageFont.truetype(FONT, 109)  # font bitmap: chỉ có cỡ 109
    chars = {name: v[0] for name, v in ICONS.items()} | EXTRA_ICONS
    for name, char in chars.items():
        img = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
        ImageDraw.Draw(img).text((10, 10), char, font=f, embedded_color=True)
        box = img.getbbox()
        if not box:
            print("thiếu glyph:", name, char)
            continue
        img.crop(box).save(OUT / f"{name}.png", optimize=True)
    print(len(list(OUT.glob("*.png"))), "icon →", OUT)


if __name__ == "__main__":
    main()
