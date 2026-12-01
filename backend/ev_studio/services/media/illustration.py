"""Video kiểu HOẠT HÌNH VẼ TAY (chủ kênh 01/12/2026: "nâng cấp làm video theo kiểu ảnh hoạt hình vẽ tay").

Thay video tư liệu bằng tranh minh họa vẽ tay tạo bằng AI (FLUX.1 schnell qua Cloudflare miễn phí → fal.ai), cùng một phong
cách cho cả video:
- Lời đọc chia thành N "đoạn hình" liên tiếp (mặc định 48 tranh/video ≈ hạn mức miễn phí Cloudflare 150 ảnh/ngày cho 3 video).
- Lần đầu một tranh xuất hiện: hiệu ứng VẼ TAY — nét chì hiện dần trên giấy (quét từ trái sang phải), rồi màu loang vào.
- Các cảnh sau của cùng tranh: cắt cận một vùng khác (trái / phải / giữa / trên) + Ken Burns hướng khác → không thấy lặp.
- Chữ, phụ đề, số liệu, nhạc giữ nguyên như video thường. Ảnh luôn dán nhãn "Ảnh minh họa AI".
Không có nguồn ảnh AI (chưa nhập Cloudflare/fal.ai) hoặc tạo được quá ít tranh → video tự dùng video tư liệu như thường.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from ...config import get_settings

STYLES = ("stock", "hoat_hinh", "giai_thich")  # giai_thich: tư liệu + slide đồ họa (media/explainer.py)
FLAG_PREFIX = "style:"
DEFAULT_STYLE_PROMPT = (
    "hand-drawn cartoon illustration, clean confident ink outlines, flat soft watercolor colors, warm off-white paper texture, "
    "friendly editorial explainer style, simple shapes, gentle shading, cohesive pastel palette, wide 16:9 composition. "
    "No text, no letters, no numbers, no logos, no brand names, no license plates, no watermark, no real people")
PAPER = (247, 242, 230)
MIN_IMAGES = 6  # tạo được ít hơn → dùng video tư liệu cho cả video


def style_for(story=None, settings=None) -> str:
    """Phong cách hình của một video: cờ riêng của video (chọn ở trang Dán bài luận / Chủ đề) hoặc cài đặt chung."""
    news = getattr(story, "news_item", None) if story is not None else None
    for f in (getattr(news, "flags", None) or []):
        if isinstance(f, str) and f.startswith(FLAG_PREFIX) and f[len(FLAG_PREFIX):] in STYLES:
            return f[len(FLAG_PREFIX):]
    v = getattr(settings or get_settings(), "visual_style", "stock")
    return v if v in STYLES else "stock"


def style_prompt(settings=None) -> str:
    s = settings or get_settings()
    return (getattr(s, "illustration_style_prompt", "") or "").strip() or DEFAULT_STYLE_PROMPT


def scene_prompt(base: str, settings=None) -> str:
    """Prompt một tranh: nội dung cảnh (tiếng Anh, bỏ tên hãng/số) + phong cách chung của kênh."""
    from .ai_images import NEGATIVE_FACTS

    b = NEGATIVE_FACTS.sub("", base or "electric car on a city street")
    b = re.sub(r"\d", "", b)
    b = re.sub(r"\b(photo|photograph|photorealistic|realistic|cinematic|footage|video|stock)\b", "", b, flags=re.I)
    b = re.sub(r"\s+", " ", b).strip(" ,.")
    return f"{b}. {style_prompt(settings)}"[:1500]


def group_scenes(idxs: list[int], n: int) -> dict[int, int]:
    """Chia các cảnh (theo thứ tự) thành n đoạn liên tiếp gần đều nhau → {idx cảnh: số đoạn}."""
    if not idxs:
        return {}
    n = max(1, min(n, len(idxs)))
    out = {}
    for k, i in enumerate(idxs):
        out[i] = min(n - 1, k * n // len(idxs))
    return out


def group_prompt(plan_by_idx: dict[int, dict], members: list[int]) -> str:
    """Nội dung tranh của một đoạn: image_prompt_en của Phòng Đạo diễn (nếu có), không thì từ khoá cảnh đầu đoạn."""
    for i in members:
        p = (plan_by_idx.get(i) or {}).get("image_prompt_en")
        if p:
            return p
    q = next(((plan_by_idx.get(i) or {}).get("query_en") for i in members if (plan_by_idx.get(i) or {}).get("query_en")), "")
    return f"{q}, Vietnam everyday life" if q else "electric car on a Vietnamese city street"


def seed_for(story_id: str, k: int) -> int:
    return int(hashlib.sha1(f"{story_id}:{k}".encode()).hexdigest()[:8], 16) % 2_147_483_647


# ------------------------------------------------------------------ hiệu ứng vẽ tay

def paper(out: Path) -> Path:
    """Giấy vẽ màu ngà có vân nhẹ (nền lúc nét chì bắt đầu hiện)."""
    if out.exists():
        return out
    rng = np.random.default_rng(7)
    base = np.ones((1080, 1920, 3), dtype=np.float32) * np.array(PAPER, dtype=np.float32)
    noise = rng.normal(0, 4.0, (1080, 1920, 1)).astype(np.float32)
    img = Image.fromarray(np.clip(base + noise, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.6))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=88)
    return out


def sketch(color: Path, out: Path) -> Path:
    """Bản phác chì của tranh màu (color dodge: xám ÷ (1 − xám đảo làm mờ)), in lên giấy."""
    if out.exists():
        return out
    img = ImageOps.fit(Image.open(color).convert("L"), (1920, 1080))
    g = np.asarray(img, dtype=np.float32)
    inv_blur = np.asarray(Image.fromarray((255 - g).astype(np.uint8)).filter(ImageFilter.GaussianBlur(14)), dtype=np.float32)
    dodge = np.clip(g * 255.0 / np.maximum(1.0, 255.0 - inv_blur), 0, 255)
    dodge = np.clip((dodge - 40) * 1.25, 0, 255)  # nét đậm hơn, nền sạch hơn
    ink = dodge / 255.0
    rgb = np.stack([ink * PAPER[0], ink * PAPER[1], ink * PAPER[2]], axis=-1) + (1 - ink[..., None]) * np.array((52, 46, 40))
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8)).save(out, "JPEG", quality=90)
    return out


CROPS = ((0.0, 0.0, 1.0, 1.0), (0.0, 0.1, 0.72, 0.82), (0.28, 0.1, 1.0, 0.82), (0.15, 0.0, 0.85, 0.7),
         (0.12, 0.2, 0.88, 1.0), (0.05, 0.05, 0.65, 0.65), (0.35, 0.3, 0.95, 0.9))


def framing(color: Path, k: int, out: Path) -> Path:
    """Lần dùng thứ k của một tranh: cắt cận một vùng khác (giữ 16:9) để trông như khung hình mới."""
    if k % len(CROPS) == 0:
        return color
    if out.exists():
        return out
    x0, y0, x1, y1 = CROPS[k % len(CROPS)]
    img = Image.open(color).convert("RGB")
    w, h = img.size
    box = (int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h))
    crop = ImageOps.fit(img.crop(box), (1920, 1080), method=Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out, "JPEG", quality=92)
    return out
