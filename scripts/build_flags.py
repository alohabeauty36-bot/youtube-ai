"""Tạo ảnh cờ (PNG 1600×1200) cho cảnh CỜ BAY kiểu video giải thích từ bộ SVG flag-icons (MIT, github.com/lipis/flag-icons).

    git clone --depth 1 https://github.com/lipis/flag-icons.git /tmp/flag-icons
    pip install cairosvg
    python scripts/build_flags.py /tmp/flag-icons
Kết quả: backend/ev_studio/assets/flags/<mã>.png (đã commit sẵn, app không cần cairosvg lúc chạy).
"""
from __future__ import annotations

import sys
from pathlib import Path

import cairosvg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from ev_studio.services.media.flags import COUNTRIES  # noqa: E402

SRC = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/flag-icons") / "flags" / "4x3"
OUT = ROOT / "backend" / "ev_studio" / "assets" / "flags"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for code in COUNTRIES:
        cairosvg.svg2png(url=str(SRC / f"{code}.svg"), write_to=str(OUT / f"{code}.png"), output_width=1600, output_height=1200)
    print(len(COUNTRIES), "cờ →", OUT)


if __name__ == "__main__":
    main()
