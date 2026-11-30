"""Chữ trên màn hình có hiệu ứng (chủ kênh 30/11/2026 19:53: "phần chữ hiển thị nội dung video tôi muốn bạn tinh chỉnh và làm hiệu
ứng đẹp hơn").

Mỗi lớp phủ được tách thành nhiều LỚP nhỏ (cắt sát vùng có chữ) + file `<tên>.layers.json`; renderer xếp từng lớp với hiệu ứng:
- `static`: hiện sẵn (dải tối đáy, logo kênh, nhãn nguồn).
- `slide`: khung thẻ trượt từ trái vào, giảm tốc mượt (ease-out bậc 3).
- `rise`: từng dòng chữ trồi lên + hiện dần, các dòng nối nhau cách 0,12 giây.
- `pop`: dấu "?" / chữ lớn bật lên nhanh.
- `fade`: hiện dần (dòng nguồn).
- `count`: số liệu đếm từ 0 lên giá trị thật (chuỗi khung hình PNG).
Mọi lớp (trừ static) mờ dần khi hết cảnh. Từ quan trọng (con số, tên riêng) được tô vàng.
Ảnh tổng (mọi lớp ở trạng thái cuối) vẫn được ghi ở đường dẫn cũ để làm ảnh xem trước cảnh.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ...config import get_settings

W, H = 1920, 1080
FG = (245, 247, 250)
YELLOW = (255, 214, 0)
SHADOW = (0, 0, 0, 190)


@lru_cache(maxsize=32)
def display_font(size: int) -> ImageFont.FreeTypeFont:
    """Font tiêu đề đậm (Inter Display Black, đủ dấu tiếng Việt); thiếu thì DejaVu Sans Bold."""
    s = get_settings()
    for p in (getattr(s, "font_thumb_path", None), s.font_bold_path):
        try:
            if p and Path(p).exists():
                return ImageFont.truetype(str(p), size)
        except OSError:
            continue
    return ImageFont.truetype(str(s.font_bold_path), size)


STOPWORDS = {"và", "của", "là", "có", "cho", "với", "một", "những", "các", "khi", "thì", "mà", "được", "này", "đó", "để", "trong"}


def highlight_words(text: str) -> set[int]:
    """Vị trí từ cần tô vàng: từ có chữ số (giá, %, năm…); không có thì tên riêng viết hoa giữa câu (VinFast, VF…)."""
    words = text.split()
    nums = {i for i, w in enumerate(words) if re.search(r"\d", w)}
    if nums:
        # số + đơn vị liền sau ("468 triệu", "25%", "150.000 cổng")
        return nums | {i + 1 for i in nums if i + 1 < len(words) and not re.search(r"\d", words[i + 1])
                       and words[i + 1].lower().strip(",.!?:;…") in ("triệu", "tỷ", "nghìn", "km", "kwh", "%", "đồng", "usd", "năm",
                                                                 "tháng", "ngày", "cổng", "trạm", "xe", "phút")}
    caps = {i for i, w in enumerate(words) if i > 0 and len(w) > 1 and w[0].isupper() and w.lower() not in STOPWORDS}
    return set(list(sorted(caps))[:2])


def wrap(d: ImageDraw.ImageDraw, text: str, f, max_w: int) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def draw_rich(d: ImageDraw.ImageDraw, xy: tuple[float, float], line: str, f, hl: set[str], fill=FG, off: int = 4) -> float:
    """Vẽ một dòng, từ nằm trong `hl` tô vàng; có bóng đổ. Trả chiều rộng."""
    x, y = xy
    space = d.textlength(" ", font=f)
    for w in line.split():
        col = YELLOW if w.strip(",.!?:;…\"“”").lower() in hl else fill
        d.text((x + off, y + off), w, font=f, fill=SHADOW)
        d.text((x, y), w, font=f, fill=col)
        x += d.textlength(w, font=f) + space
    return x - xy[0] - space


class Layers:
    """Gom các lớp của một lớp phủ: mỗi lớp cắt sát vùng có nội dung, lưu PNG riêng + vị trí + hiệu ứng."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.items: list[dict] = []
        self.full = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for old in self.path.parent.glob(self.path.stem + "_L*.png"):
            old.unlink(missing_ok=True)

    @staticmethod
    def canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        return img, ImageDraw.Draw(img, "RGBA")

    def add(self, img: Image.Image, anim: str = "static", delay: float = 0.0) -> None:
        box = img.getbbox()
        if box is None:
            return
        n = len(self.items)
        crop = img.crop(box)
        p = self.path.with_name(f"{self.path.stem}_L{n:02d}.png")
        crop.save(p, "PNG", compress_level=1)
        self.items.append({"path": str(p), "x": box[0], "y": box[1], "anim": anim, "delay": round(delay, 2)})
        self.full.alpha_composite(img)

    def add_count(self, frames: list[Image.Image], delay: float = 0.1) -> None:
        """Chuỗi khung hình (số đếm lên). Mọi khung cùng khung cắt (hợp các vùng) để không nhảy vị trí."""
        box = None
        for fr in frames:
            b = fr.getbbox()
            if b:
                box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
        if box is None:
            return
        n = len(self.items)
        pat = self.path.with_name(f"{self.path.stem}_L{n:02d}_%03d.png")
        for i, fr in enumerate(frames):
            fr.crop(box).save(str(pat) % i, "PNG", compress_level=1)
        self.items.append({"seq": str(pat), "frames": len(frames), "x": box[0], "y": box[1], "anim": "count", "delay": delay})
        self.full.alpha_composite(frames[-1])

    def save(self) -> Path:
        self.full.save(self.path, "PNG", compress_level=1)
        self.path.with_suffix(".layers.json").write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
        return self.path


def load_layers(overlay: Path | None) -> list[dict] | None:
    if overlay is None:
        return None
    side = Path(overlay).with_suffix(".layers.json")
    try:
        return json.loads(side.read_text(encoding="utf-8")) if side.exists() else None
    except ValueError:
        return None


def append_static(overlay: Path, img: Image.Image) -> None:
    """Thêm một lớp tĩnh (nhãn nguồn, nhãn ảnh AI) vào lớp phủ đã có (cả ảnh tổng lẫn danh sách lớp)."""
    full = Image.open(overlay).convert("RGBA")
    full.alpha_composite(img)
    full.save(overlay, "PNG", compress_level=1)
    items = load_layers(overlay)
    if items is None:
        return
    box = img.getbbox()
    if box is None:
        return
    p = Path(overlay).with_name(f"{Path(overlay).stem}_L{len(items):02d}.png")
    img.crop(box).save(p, "PNG", compress_level=1)
    items.append({"path": str(p), "x": box[0], "y": box[1], "anim": "static", "delay": 0})
    Path(overlay).with_suffix(".layers.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------------ số đếm lên

def parse_number(v: str) -> tuple[float, int, str] | None:
    """'150.000' → (150000, 0, '.'), '1,5' → (1.5, 1, '.'), '468' → (468, 0, '.'). Không phải số thuần → None."""
    s = (v or "").strip()
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        return float(s.replace(".", "")), 0, "."
    if re.fullmatch(r"\d+,\d+", s):
        return float(s.replace(",", ".")), len(s.split(",")[1]), "."
    if re.fullmatch(r"\d+(\.\d+)?", s):
        dec = len(s.split(".")[1]) if "." in s else 0
        if dec == 3:  # "1.500" = một nghìn năm trăm (kiểu Việt)
            return float(s.replace(".", "")), 0, "."
        return float(s), dec, "."
    return None


def fmt_number(x: float, dec: int) -> str:
    if dec:
        return f"{x:.{dec}f}".replace(".", ",")
    return f"{int(round(x)):,}".replace(",", ".")


def count_values(v: str, n: int) -> list[str]:
    p = parse_number(v)
    if p is None or p[0] == 0:
        return [v]
    val, dec, _ = p
    out = []
    for i in range(1, n + 1):
        k = i / n
        e = 1 - (1 - k) ** 3
        out.append(fmt_number(val * e, dec))
    out[-1] = v  # khung cuối đúng nguyên văn
    return out
