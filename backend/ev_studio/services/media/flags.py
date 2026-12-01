"""Cảnh CỜ BAY (kiểu video giải thích — chủ kênh 01/12/2026 22:23 "làm tiếp"): khi lời đọc chuyển sang nói về một quốc gia
(Trung Quốc, Mỹ, châu Âu, Nhật Bản…), cảnh đó là lá cờ nước ấy bay phấp phới toàn màn hình — như cảnh chuyển nước trong
video mẫu. Mỗi nước tối đa một lần mỗi video, tối đa MAX_PER_VIDEO cảnh, không liền slide / tranh chibi.

Cờ: ảnh flag-icons (MIT) dựng sẵn trong assets/flags (scripts/build_flags.py). Chuyển động sóng vải tạo bằng biến dạng lưới
(PIL MESH) + đổ sáng theo nếp sóng, một vòng lặp 2 giây liền mạch, mã hoá thành clip MP4 lưu đệm trong artifacts/_flags rồi
dùng như video nền (lặp lại cho đủ độ dài cảnh). Không tạo cờ Đài Loan (tránh chủ đề chính trị theo luật kênh).
"""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from ...config import PKG_DIR, get_settings

FLAG_DIR = PKG_DIR / "assets" / "flags"
MAX_PER_VIDEO = 6
LOOP_S = 2.0
W, H = 1920, 1080

# mã → (tên hiển thị, biểu thức nhận diện trong lời đọc). Tên dễ nhầm với từ thường ("anh", "ý", "úc") phải viết hoa / có "nước".
COUNTRIES: dict[str, tuple[str, str]] = {
    "vn": ("Việt Nam", r"(?i:\bviệt nam\b)"),
    "cn": ("Trung Quốc", r"(?i:\btrung quốc\b|\bngười trung\b|\bbắc kinh\b|\bthượng hải\b)"),
    "us": ("Mỹ", r"\bMỹ\b|(?i:\bhoa kỳ\b|\bwashington\b)"),
    "jp": ("Nhật Bản", r"(?i:\bnhật bản\b|\btokyo\b)|\bNhật\b"),
    "kr": ("Hàn Quốc", r"(?i:\bhàn quốc\b|\bseoul\b)"),
    "de": ("Đức", r"\bĐức\b|(?i:\bnước đức\b|\bberlin\b)"),
    "fr": ("Pháp", r"\bPháp\b|(?i:\bparis\b)"),
    "gb": ("Anh", r"(?i:\bvương quốc anh\b|\bnước anh\b|\banh quốc\b|\blondon\b)"),
    "eu": ("Châu Âu", r"(?i:\bchâu âu\b|\bliên minh châu âu\b)|\bEU\b"),
    "th": ("Thái Lan", r"(?i:\bthái lan\b|\bbangkok\b)"),
    "id": ("Indonesia", r"(?i:\bindonesia\b|\bjakarta\b)"),
    "in": ("Ấn Độ", r"(?i:\bấn độ\b)"),
    "no": ("Na Uy", r"(?i:\bna uy\b)"),
    "se": ("Thụy Điển", r"(?i:\bthụy điển\b|\bthuỵ điển\b)"),
    "it": ("Ý", r"(?i:\bitaly\b|\bnước ý\b)"),
    "es": ("Tây Ban Nha", r"(?i:\btây ban nha\b)"),
    "nl": ("Hà Lan", r"(?i:\bhà lan\b)"),
    "ca": ("Canada", r"(?i:\bcanada\b)"),
    "au": ("Úc", r"\bÚc\b|(?i:\baustralia\b)"),
    "my": ("Malaysia", r"(?i:\bmalaysia\b)"),
    "ph": ("Philippines", r"(?i:\bphilippines\b)"),
    "sg": ("Singapore", r"(?i:\bsingapore\b)"),
    "br": ("Brazil", r"(?i:\bbrazil\b)"),
    "mx": ("Mexico", r"(?i:\bmexico\b|\bmê-hi-cô\b)"),
}
_RX = {c: re.compile(p) for c, (_, p) in COUNTRIES.items()}


def countries_in(text: str) -> list[str]:
    """Các nước được nhắc trong câu, theo thứ tự xuất hiện."""
    hits = []
    for c, rx in _RX.items():
        m = rx.search(text or "")
        if m:
            hits.append((m.start(), c))
    return [c for _, c in sorted(hits)]


def flag_image(code: str) -> Path | None:
    p = FLAG_DIR / f"{code}.png"
    return p if p.exists() else None


CROP_ONLY = {"gb"}  # cờ có đường chéo chạm mép: kéo dài mép sẽ sai hình → cắt phủ kín


def fit_flag(code: str, img: Image.Image, th: int) -> Image.Image:
    """Cờ 4:3 → khung 16:9 cao `th`: giữ TRỌN chiều cao lá cờ (không cắt mất sao / hoạ tiết sát mép trên-dưới), kéo dài dải
    màu ở hai mép trái-phải cho đủ rộng (mép cờ hầu hết là một màu). Cờ trong CROP_ONLY thì cắt phủ kín."""
    k = th / img.height
    im = img.resize((max(1, round(img.width * k)), th), Image.LANCZOS)
    if code in CROP_ONLY or im.width >= W:
        return ImageOps.fit(img, (W, th), Image.LANCZOS)
    a = np.asarray(im)
    left = (W - im.width) // 2
    a = np.pad(a, ((0, 0), (left, W - im.width - left), (0, 0)), mode="edge")
    return Image.fromarray(a)


def wave_frames(code: str, fps: int, amp: float = 22.0, wavelength: float = 1250.0):
    """Các khung (RGB uint8 1920×1080) của một vòng sóng LOOP_S giây — khung cuối nối liền khung đầu."""
    src = flag_image(code)
    if src is None:
        return
    margin = int(amp * 2.4)
    big = fit_flag(code, Image.open(src).convert("RGB"), H + 2 * margin)
    n = max(2, int(round(LOOP_S * fps)))
    strips = 96
    xs = np.linspace(0, W, strips + 1)
    xg = np.arange(W, dtype=np.float32)
    for f in range(n):
        ph = 2 * math.pi * f / n

        def dy(x):
            return amp * (0.35 + 0.65 * x / W) * math.sin(2 * math.pi * x / wavelength - ph)

        mesh = []
        for i in range(strips):
            x0, x1 = int(xs[i]), int(xs[i + 1])
            d0, d1 = dy(x0), dy(x1)
            # quad nguồn (góc trên trái, dưới trái, dưới phải, trên phải) dịch theo sóng
            mesh.append(((x0, 0, x1, H), (x0, margin + d0, x0, margin + H + d0, x1, margin + H + d1, x1, margin + d1)))
        img = big.transform((W, H), Image.MESH, mesh, Image.BILINEAR)
        a = np.asarray(img, dtype=np.float32)
        shade = 1 + 0.20 * np.cos(2 * math.pi * xg / wavelength - ph) * (0.35 + 0.65 * xg / W)
        a = a * shade[None, :, None]
        yy = np.linspace(-1, 1, H, dtype=np.float32)[:, None]
        xx = np.linspace(-1, 1, W, dtype=np.float32)[None, :]
        a *= (1 - 0.18 * np.clip(xx ** 2 + yy ** 2 - 0.5, 0, 1))[..., None]
        yield np.clip(a, 0, 255).astype(np.uint8)


def flag_loop(code: str, out_dir: Path | None = None, fps: int | None = None) -> Path | None:
    """Clip MP4 cờ bay lặp liền mạch (đệm trong artifacts/_flags). Không có ảnh cờ → None."""
    if flag_image(code) is None:
        return None
    s = get_settings()
    fps = fps or s.render_fps
    d = out_dir or (s.artifacts_dir / "_flags")
    out = d / f"{code}_{fps}.mp4"
    if out.exists():
        return out
    d.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.mp4")
    p = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps),
                          "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(tmp)],
                         stdin=subprocess.PIPE)
    try:
        for fr in wave_frames(code, fps):
            p.stdin.write(fr.tobytes())
    finally:
        p.stdin.close()
        p.wait()
    if p.returncode != 0 or not tmp.exists():
        return None
    tmp.replace(out)
    return out


def plan_flags(rows: list[dict], taken: set[int]) -> dict[int, str]:
    """{idx: mã nước}. rows: [{idx, text, start, end, new_par}] theo thứ tự. taken: cảnh đã là slide / tranh chibi.
    Lần ĐẦU lời đọc nhắc một nước (có ảnh cờ) → cảnh đó là cờ bay; ưu tiên cảnh mở đoạn; không cảnh đầu/cuối, 15 giây đầu,
    cảnh < 3 giây; cách slide / tranh / cờ khác ≥ 2 cảnh; tối đa MAX_PER_VIDEO."""
    if len(rows) < 6:
        return {}
    first, last = rows[0]["idx"], rows[-1]["idx"]
    seen: set[str] = set()
    out: dict[int, str] = {}
    for r in rows:
        cs = [c for c in countries_in(r["text"]) if c not in seen and flag_image(c)]
        if not cs:
            continue
        c = cs[0]
        ok = (r["idx"] not in (first, last) and r["start"] >= 15 and r["end"] - r["start"] >= 3.0
              and all(abs(r["idx"] - j) >= 2 for j in [*taken, *out]))
        if ok and len(out) < MAX_PER_VIDEO:
            out[r["idx"]] = c
            seen.add(c)
        elif not ok:
            continue  # thử lại ở lần nhắc sau của nước này
    return out


def label(code: str) -> str:
    return COUNTRIES.get(code, (code.upper(), ""))[0]
