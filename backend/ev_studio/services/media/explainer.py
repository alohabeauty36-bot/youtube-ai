"""Kiểu video GIẢI THÍCH (explainer) — chủ kênh 01/12/2026, theo video mẫu kiểu kênh bình luận: xen giữa video/ảnh tư liệu là
các SLIDE đồ họa phẳng (khoảng 1/4 số cảnh):

- section  : thẻ chia đoạn "#2. TIÊU ĐỀ Ý LỚN" chữ trắng in hoa trên video nền làm tối
- bullets  : danh sách ý ngắn, ô vuông đỏ, nền tối kẻ lưới, từng ý trồi lên
- compare  : so sánh hai phía trên nền giấy (tiêu đề + icon + các ý in nghiêng), vạch chia giữa, phía phải hiện sau
- icons    : 2–4 icon tròn viền đậm + nhãn in hoa trên nền giấy, bật lên lần lượt
- stat     : số liệu lớn đếm lên (xanh = tăng, đỏ = giảm) trên nền giấy, chân slide "NGUỒN: …"
- end      : màn kết nền lưới — ô "VIDEO TIẾP THEO" (chỗ đặt màn hình kết thúc YouTube) + thẻ Đăng ký kênh

Chữ trên slide chỉ TÓM LỜI ĐỌC (không thêm số liệu không có trong lời đọc). Mọi nội dung nằm trên y ≈ 740 để không đè phụ đề.
Icon: ảnh Noto Emoji (Apache 2.0) đóng gói sẵn trong assets/icons (tạo bằng scripts/build_icons.py).
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ...config import FONT_DIR, PKG_DIR, get_settings
from ..ranker import strip_accents
from .graphics import _brand, wrap

W, H = 1920, 1080
SAFE_BOTTOM = 740  # dưới mức này là vùng phụ đề
PAPER = (243, 241, 235)
INK = (30, 30, 34)
SUB = (72, 72, 80)
RED = (222, 52, 52)
GREEN = (30, 158, 88)
WHITE = (246, 246, 248)
GRID_BG = (23, 23, 26)
GRID_LINE = (47, 47, 53)
YT_RED = (255, 0, 0)
ICON_DIR = PKG_DIR / "assets" / "icons"

TYPES = ("section", "bullets", "compare", "icons")
SLIDE_RATIO = 0.25       # ~1/4 số cảnh là slide (video mẫu: ~50% ảnh, ~25% slide, phần còn lại hoạt hình/linh vật)
SECTION_EVERY_S = 150.0  # khoảng 1 thẻ chia đoạn mỗi 2–3 phút
MIN_SLIDE_S = 4.0        # slide có chữ cần ≥ 4 giây để kịp đọc
NO_SLIDE_BEFORE_S = 15.0  # mở đầu giữ nhịp hình nhanh
MIN_GAP = 3              # giữa hai slide có ít nhất 2 cảnh video/ảnh

CIRCLE = {"blue": (98, 172, 226), "green": (96, 208, 140), "yellow": (247, 214, 98), "red": (238, 112, 100),
          "purple": (178, 128, 206), "orange": (246, 172, 72), "gray": (176, 184, 192), "brown": (206, 160, 118)}

# tên → (emoji, từ khoá tiếng Việt không dấu, màu vòng tròn, nhãn mặc định)
ICONS: dict[str, tuple[str, tuple[str, ...], str, str]] = {
    "car": ("🚗", ("o to", "oto", "xe hoi", "xe dien", "chiec xe", "mau xe", "xe"), "blue", "Ô tô"),
    "battery": ("🔋", ("pin", "ac quy", "dung luong"), "green", "Pin"),
    "plug": ("🔌", ("tram sac", "tru sac", "sac", "cam sac"), "yellow", "Sạc điện"),
    "bolt": ("⚡", ("dien nang", "nang luong", "dien"), "yellow", "Điện năng"),
    "fuel": ("⛽", ("xe xang", "cay xang", "nhien lieu", "xang", "dau"), "red", "Xăng dầu"),
    "money": ("💰", ("chi phi", "gia ban", "gia xe", "tien", "gia", "von", "ngan sach", "loi nhuan", "tiet kiem"), "green", "Chi phí"),
    "card": ("💳", ("tra gop", "thanh toan", "tra truoc"), "purple", "Thanh toán"),
    "bank": ("🏦", ("ngan hang", "khoan vay", "vay", "lai suat"), "blue", "Ngân hàng"),
    "house": ("🏠", ("nha o", "can ho", "chung cu", "nha rieng", "tai nha"), "green", "Nhà ở"),
    "factory": ("🏭", ("nha may", "san xuat", "cong nghiep", "day chuyen"), "gray", "Sản xuất"),
    "chart_up": ("📈", ("tang truong", "tang manh", "tang vot", "tang"), "green", "Tăng"),
    "chart_down": ("📉", ("sut giam", "lao doc", "giam manh", "giam"), "red", "Giảm"),
    "chart": ("📊", ("thi truong", "doanh so", "thi phan", "so lieu", "thong ke"), "blue", "Thị trường"),
    "globe": ("🌍", ("the gioi", "toan cau", "quoc te", "nuoc ngoai"), "blue", "Thế giới"),
    "people": ("👥", ("nguoi dung", "khach hang", "nguoi mua", "nguoi tieu dung", "nguoi dan", "cong dong"), "orange", "Người dùng"),
    "worker": ("👷", ("cong nhan", "viec lam", "lao dong", "ky thuat vien"), "orange", "Lao động"),
    "briefcase": ("💼", ("doanh nghiep", "cong ty", "hang xe", "kinh doanh", "dai ly"), "brown", "Doanh nghiệp"),
    "warning": ("⚠️", ("rui ro", "canh bao", "nguy co", "nguy hiem", "su co"), "yellow", "Rủi ro"),
    "shield": ("🛡️", ("an toan", "bao hanh", "bao ve", "bao hiem"), "blue", "An toàn"),
    "leaf": ("🌿", ("moi truong", "khi thai", "o nhiem", "phat thai"), "green", "Môi trường"),
    "gear": ("⚙️", ("dong co", "ky thuat", "co khi", "van hanh"), "gray", "Kỹ thuật"),
    "laptop": ("💻", ("cong nghe", "phan mem", "thong minh", "tu dong"), "purple", "Công nghệ"),
    "phone": ("📱", ("dien thoai", "ung dung", "app"), "purple", "Ứng dụng"),
    "clock": ("⏱️", ("thoi gian", "phut", "gio", "nhanh"), "orange", "Thời gian"),
    "calendar": ("📅", ("ke hoach", "lo trinh", "thoi han", "hang nam"), "red", "Lộ trình"),
    "road": ("🛣️", ("quang duong", "cao toc", "di xa", "duong dai", "duong"), "gray", "Quãng đường"),
    "ship": ("🚢", ("xuat khau", "nhap khau", "van chuyen", "cang bien"), "blue", "Xuất nhập khẩu"),
    "document": ("📄", ("chinh sach", "quy dinh", "nghi dinh", "thu tuc", "giay to"), "gray", "Quy định"),
    "receipt": ("🧾", ("thue", "le phi", "phi truoc ba", "hoa don"), "red", "Thuế phí"),
    "wrench": ("🔧", ("bao duong", "sua chua", "bao tri", "thay the"), "gray", "Bảo dưỡng"),
    "bulb": ("💡", ("giai phap", "y tuong", "loi khuyen", "meo"), "yellow", "Giải pháp"),
    "target": ("🎯", ("muc tieu", "chien luoc", "dinh huong"), "red", "Mục tiêu"),
    "question": ("❓", ("tai sao", "vi sao", "lieu", "bi an"), "orange", "Câu hỏi"),
    "check": ("✅", ("uu diem", "loi ich", "diem cong"), "green", "Ưu điểm"),
    "cross": ("❌", ("nhuoc diem", "han che", "diem tru", "bat tien"), "red", "Hạn chế"),
    "trophy": ("🏆", ("dan dau", "so mot", "ban chay nhat", "ky luc"), "yellow", "Dẫn đầu"),
    "scales": ("⚖️", ("so sanh", "can nhac", "danh doi"), "gray", "So sánh"),
    "city": ("🏙️", ("thanh pho", "do thi", "noi thanh"), "blue", "Đô thị"),
    "handshake": ("🤝", ("hop tac", "doi tac", "lien doanh", "thoa thuan"), "orange", "Hợp tác"),
    "fire": ("🔥", ("chay no", "boc chay", "qua nhiet", "nong"), "red", "Cháy nổ"),
    "recycle": ("♻️", ("tai che", "pin cu", "vong doi"), "green", "Tái chế"),
    "star": ("⭐", ("chat luong", "danh gia", "trai nghiem"), "yellow", "Chất lượng"),
    "rocket": ("🚀", ("dot pha", "bung no", "tang toc", "cat canh"), "purple", "Đột phá"),
    "family": ("🏡", ("gia dinh", "vo chong", "con cai"), "orange", "Gia đình"),
}
# từ khoá → icon, từ khoá dài (cụ thể) xét trước
_KW = sorted(((tuple(k.split()), name) for name, (_, kws, _, _) in ICONS.items() for k in kws), key=lambda x: -len(x[0]))


# ------------------------------------------------------------------ font + nền

@lru_cache(maxsize=64)
def _font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    name = {"head": "InterDisplay-ExtraBold.otf", "label": "Inter-SemiBold.otf", "it": "Inter-MediumItalic.otf"}[kind]
    for p in (FONT_DIR / name, get_settings().font_bold_path if kind != "it" else get_settings().font_path):
        try:
            return ImageFont.truetype(str(p), size)
        except OSError:
            continue
    return ImageFont.load_default()


def paper_bg(out: Path) -> Path:
    """Nền giấy trắng ngà có vân sợi nhẹ + tối nhẹ 4 góc."""
    if out.exists():
        return out
    rng = np.random.default_rng(11)
    base = np.ones((H, W, 3), np.float32) * np.array(PAPER, np.float32)
    grain = rng.normal(0, 3.2, (H, W, 1)).astype(np.float32)
    fib = Image.fromarray(np.clip(128 + rng.normal(0, 40, (H // 4, W // 4)), 0, 255).astype(np.uint8)).resize((W, H))
    fib = np.asarray(fib.filter(ImageFilter.GaussianBlur(2.5)), np.float32)[..., None]
    img = base + grain + (fib - 128) * 0.05
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
    img *= (1 - 0.07 * np.clip(r - 0.6, 0, 1))[..., None]
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).save(out, "JPEG", quality=92)
    return out


def grid_bg(out: Path) -> Path:
    """Nền tối kẻ lưới ô vuông, tối dần ra mép."""
    if out.exists():
        return out
    img = Image.new("RGB", (W, H), GRID_BG)
    d = ImageDraw.Draw(img)
    step = 96
    for x in range(step // 2, W, step):
        d.line([(x, 0), (x, H)], fill=GRID_LINE, width=2)
    for y in range(step // 2 - 24, H, step):
        d.line([(0, y), (W, y)], fill=GRID_LINE, width=2)
    a = np.asarray(img, np.float32)
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
    a *= (1 - 0.45 * np.clip(r - 0.45, 0, 1))[..., None]
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(out, "JPEG", quality=92)
    return out


def background(kind: str) -> Path:
    """Nền dùng chung (tạo một lần trong thư mục artifacts)."""
    d = get_settings().artifacts_dir
    return paper_bg(d / "_explainer_paper.jpg") if kind == "paper" else grid_bg(d / "_explainer_grid.jpg")


BG_OF = {"bullets": "grid", "compare": "paper", "icons": "paper", "stat": "paper", "end": "grid"}


# ------------------------------------------------------------------ icon

def icon_match(text: str) -> tuple[str, str] | None:
    """(icon, cụm chữ gốc khớp từ khoá) — từ khoá cụ thể (dài) trước; không có → None."""
    orig = re.findall(r"\w+", text or "")
    words = [strip_accents(w) for w in orig]
    for kw, name in _KW:
        n = len(kw)
        for i in range(len(words) - n + 1):
            if tuple(words[i:i + n]) == kw:
                return name, " ".join(orig[i:i + n])
    return None


def icon_for(text: str) -> str | None:
    m = icon_match(text)
    return m[0] if m else None


@lru_cache(maxsize=128)
def _icon_img(name: str) -> Image.Image | None:
    p = ICON_DIR / f"{name}.png"
    try:
        return Image.open(p).convert("RGBA") if p.exists() else None
    except OSError:
        return None


def icon_badge(name: str, d: int = 230, outline: tuple = INK) -> Image.Image:
    """Icon tròn kiểu phẳng: vòng tròn màu viền đậm + hình emoji ở giữa (bóng đổ nhẹ)."""
    color = CIRCLE.get(ICONS.get(name, ("", (), "gray", ""))[2], CIRCLE["gray"])
    pad = 14
    img = Image.new("RGBA", (d + pad * 2, d + pad * 2), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([pad + 6, pad + 10, pad + d + 6, pad + d + 10], fill=(0, 0, 0, 70))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6)))
    dr = ImageDraw.Draw(img)
    dr.ellipse([pad, pad, pad + d, pad + d], fill=color + (255,), outline=outline + (255,), width=max(5, d // 34))
    em = _icon_img(name)
    if em is not None:
        s = int(d * 0.56)
        k = s / max(em.size)
        em = em.resize((max(1, int(em.width * k)), max(1, int(em.height * k))), Image.LANCZOS)
        img.alpha_composite(em, (pad + (d - em.width) // 2, pad + (d - em.height) // 2))
    else:
        f = _font("head", int(d * 0.42))
        t = (ICONS.get(name, ("", (), "", "?"))[3] or "?")[:1].upper()
        tw = dr.textlength(t, font=f)
        dr.text((pad + (d - tw) / 2, pad + d * 0.24), t, font=f, fill=INK)
    return img


# ------------------------------------------------------------------ dựng slide (lớp phủ có hiệu ứng, nền vẽ ở renderer)

def _layers(path: Path, brand: str, demo: bool, light: bool = False):
    """Lớp tĩnh: logo kênh; nền giấy sáng (light) thêm hộp tối mờ sau vùng phụ đề để chữ phụ đề trắng/vàng đọc rõ."""
    from .motion_text import Layers

    lay = Layers(path)
    img, d = lay.canvas()
    if light:
        d.rounded_rectangle([120, 780, W - 120, 952], 30, fill=(22, 22, 26, 205))
    _brand(d, brand, demo)
    lay.add(img, "static")
    return lay


def _center_lines(lay, lines, f, y, step, fill, anim="rise", delay=0.15, gap=0.1, cx: float = W / 2, shadow=None) -> float:
    for i, ln in enumerate(lines):
        img, d = lay.canvas()
        x = cx - d.textlength(ln, font=f) / 2
        if shadow:
            d.text((x + 4, y + 4), ln, font=f, fill=shadow)
        d.text((x, y), ln, font=f, fill=fill)
        lay.add(img, anim, delay + gap * i)
        y += step
    return y


def _fit(text: str, kind: str, sizes: tuple[int, ...], max_w: int, max_lines: int) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    d = ImageDraw.Draw(Image.new("L", (8, 8)))
    for s in sizes:
        f = _font(kind, s)
        lines = wrap(d, text, f, max_w)
        if len(lines) <= max_lines:
            return f, lines
    return f, lines[:max_lines]


def _up(s: str) -> str:
    return (s or "").strip().upper()


def overlay_section(path: Path, number: int, title: str, brand: str, demo: bool = False) -> Path:
    """Thẻ chia đoạn trên video nền (nền làm tối ở renderer): "#2. TIÊU ĐỀ" in hoa, gạch đỏ dưới."""
    lay = _layers(path, brand, demo)
    f, lines = _fit(f"#{number}. {_up(title)}", "head", (76, 66, 58, 50), 1500, 3)
    step = int(f.size * 1.22)
    y0 = int(430 - step * len(lines) / 2)
    y = _center_lines(lay, lines, f, y0, step, WHITE, delay=0.1, gap=0.14, shadow=(0, 0, 0, 150))
    bar, d = lay.canvas()
    d.rounded_rectangle([W / 2 - 90, y + 26, W / 2 + 90, y + 38], 6, fill=RED + (255,))
    lay.add(bar, "slide", 0.2 + 0.14 * len(lines))
    return lay.save()


def slide_bullets(path: Path, title: str, items: list[str], brand: str, demo: bool = False, leave_right: bool = False) -> Path:
    """Danh sách ý trên nền lưới tối: ô vuông đỏ + chữ in hoa trắng, từng ý trồi lên cách nhau ~0,5 giây.
    leave_right: dồn danh sách sang trái, chừa góc phải cho linh vật đứng chỉ vào."""
    lay = _layers(path, brand, demo)
    items = [i for i in items if i][:4]
    d0 = ImageDraw.Draw(Image.new("L", (8, 8)))
    size = 54
    max_w = 1020 if leave_right else 1180
    for size in (54, 48, 42, 38):
        f = _font("head", size)
        if all(len(wrap(d0, _up(t), f, max_w)) <= 2 for t in items):
            break
    f = _font("head", size)
    rows = [wrap(d0, _up(t), f, max_w)[:2] for t in items]
    block_w = max((d0.textlength(ln, font=f) for r in rows for ln in r), default=600) + 80
    x = 170 if leave_right else max(220, int((W - block_w) / 2))
    step = int(size * 1.25)
    total_h = sum(len(r) * step + 34 for r in rows)
    tf, tlines = _fit(_up(title), "label", (40, 34), 1400, 1) if title else (None, [])
    y = max(150, int((SAFE_BOTTOM + 120) / 2 - (total_h + (90 if tlines else 0)) / 2))
    if tlines:
        img, d = lay.canvas()
        d.text((x, y), tlines[0], font=tf, fill=(170, 170, 180))
        lay.add(img, "fade", 0.05)
        y += 90
    for i, r in enumerate(rows):
        img, d = lay.canvas()
        sq = int(size * 0.55)
        d.rectangle([x, y + (step - sq) // 2 + 2, x + sq, y + (step - sq) // 2 + 2 + sq], fill=RED + (255,))
        yy = y
        for ln in r:
            d.text((x + sq + 40, yy), ln, font=f, fill=WHITE)
            yy += step
        lay.add(img, "rise", 0.3 + 0.5 * i)
        y = yy + 34
    return lay.save()


def slide_icons(path: Path, items: list[tuple[str, str]], title: str, brand: str, demo: bool = False) -> Path:
    """2–4 icon tròn + nhãn in hoa dưới mỗi icon trên nền giấy; icon bật lên lần lượt."""
    lay = _layers(path, brand, demo, light=True)
    items = [(ic if ic in ICONS else (icon_for(lb) or "bulb"), lb) for ic, lb in items if lb][:4]
    n = max(1, len(items))
    y_icon = 300 if title else 250
    if title:
        tf, tl = _fit(_up(title), "head", (50, 44, 38), 1500, 1)
        _center_lines(lay, tl, tf, 160, 60, INK, anim="fade", delay=0.0)
    d_icon = 260 if n <= 3 else 220
    gap = min(470, (W - 240) // n)
    x0 = W / 2 - gap * (n - 1) / 2
    lf = _font("label", 38 if n <= 3 else 32)
    d0 = ImageDraw.Draw(Image.new("L", (8, 8)))
    for i, (ic, lb) in enumerate(items):
        cx = x0 + gap * i
        badge = icon_badge(ic, d_icon)
        img, d = lay.canvas()
        img.alpha_composite(badge, (int(cx - badge.width / 2), y_icon))
        lay.add(img, "pop", 0.25 + 0.4 * i)
        lines = wrap(d0, _up(lb), lf, gap - 50)[:2]
        _center_lines(lay, lines, lf, y_icon + badge.height + 28, int(lf.size * 1.3), INK, delay=0.4 + 0.4 * i, gap=0.05, cx=cx)
    return lay.save()


def slide_compare(path: Path, left_title: str, left_items: list[str], right_title: str, right_items: list[str], brand: str,
                  demo: bool = False, reveal: float = 1.6, icons: tuple[str | None, str | None] = (None, None)) -> Path:
    """So sánh hai phía trên nền giấy: tiêu đề in hoa + icon + các ý in nghiêng; vạch chia giữa; phía phải hiện sau `reveal` giây."""
    lay = _layers(path, brand, demo, light=True)
    col_w = 700
    d0 = ImageDraw.Draw(Image.new("L", (8, 8)))
    sides = ((left_title, left_items, icons[0], W / 4 + 50, 0.15), (right_title, right_items, icons[1], 3 * W / 4 - 50, reveal))
    itf = _font("it", 38)
    for size in (38, 34, 30, 27):
        itf = _font("it", size)
        if all(sum(len(wrap(d0, "– " + t, itf, col_w)) for t in its[:3]) <= 6 for _, its, _, _, _ in sides):
            break
    for head, its, ic, cx, t0 in sides:
        hf, hl = _fit(_up(head), "head", (56, 48, 40), col_w, 2)
        y = _center_lines(lay, hl, hf, 150, int(hf.size * 1.15), INK, anim="fade", delay=t0, gap=0.05, cx=cx)
        name = ic if ic in ICONS else (icon_for(head) or icon_for(" ".join(its)) or "bulb")
        badge = icon_badge(name, 200)
        img, d = lay.canvas()
        img.alpha_composite(badge, (int(cx - badge.width / 2), int(y + 10)))
        lay.add(img, "pop", t0 + 0.15)
        y += badge.height + 36
        for k, t in enumerate([x for x in its if x][:3]):
            lines = wrap(d0, "– " + t, itf, col_w)[:2]
            y = _center_lines(lay, lines, itf, y, int(itf.size * 1.32), SUB, anim="rise", delay=t0 + 0.45 + 0.3 * k, gap=0.04,
                              cx=cx) + 12
    img, d = lay.canvas()
    d.rounded_rectangle([W / 2 - 4, 150, W / 2 + 4, SAFE_BOTTOM - 20], 4, fill=INK + (255,))
    lay.add(img, "fade", 0.1)
    return lay.save()


def slide_stat(path: Path, value: str, unit: str, label: str, source: str, trend: str, brand: str, demo: bool = False) -> Path:
    """Số liệu lớn trên nền giấy: số đếm lên (xanh = tăng, đỏ = giảm), nhãn in hoa, chân slide 'NGUỒN: …'."""
    from .motion_text import count_values

    lay = _layers(path, brand, demo, light=True)
    col = GREEN if trend == "up" else RED if trend == "down" else INK
    big = _font("head", 210)
    uf = _font("head", 76)
    d0 = ImageDraw.Draw(Image.new("L", (8, 8)))
    arrow = {"up": "▲ ", "down": "▼ "}.get(trend, "")
    vw = d0.textlength(value, font=big)
    aw = d0.textlength(arrow, font=uf) if arrow else 0
    uw = d0.textlength(unit, font=uf) + 26 if unit else 0
    x = (W - vw - uw - aw) / 2 + aw
    if arrow:
        a, d = lay.canvas()
        d.text((x - aw, 250), arrow.strip(), font=uf, fill=col)
        lay.add(a, "pop", 0.05)
    frames = []
    fps = get_settings().render_fps
    for v in count_values(value, max(2, int(0.8 * fps))):
        img, d = lay.canvas()
        d.text((x + vw - d.textlength(v, font=big), 150), v, font=big, fill=col)
        frames.append(img)
    if len(frames) > 1:
        lay.add_count(frames, 0.05)
    else:
        lay.add(frames[0], "pop", 0.0)
    if unit:
        u, d = lay.canvas()
        d.text((x + vw + 26, 278), unit, font=uf, fill=INK)
        lay.add(u, "rise", 0.35)
    lf, ll = _fit(_up(label), "label", (46, 40, 34), 1400, 2)
    y = _center_lines(lay, ll, lf, 470, int(lf.size * 1.3), INK, delay=0.55)
    if source:
        s, d = lay.canvas()
        d.text((120, max(y + 40, 660)), f"NGUỒN: {_up(source)}"[:90], font=_font("label", 26), fill=SUB)
        lay.add(s, "fade", 0.9)
    return lay.save()


def slide_end(path: Path, brand: str, credit_line: str = "", demo: bool = False) -> Path:
    """Màn kết nền lưới: ô 'VIDEO TIẾP THEO' bên trái (đặt phần tử màn hình kết thúc của YouTube vào đây trong YouTube Studio)
    + thẻ đăng ký kênh bên phải (chuông bật lên cuối)."""
    lay = _layers(path, "", demo)
    name = brand or "Kênh của bạn"
    # ô video tiếp theo
    box, d = lay.canvas()
    bx0, by0, bx1, by1 = 170, 230, 870, 624
    d.rounded_rectangle([bx0, by0, bx1, by1], 22, outline=(255, 255, 255, 110), width=4, fill=(255, 255, 255, 12))
    cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2 - 30
    d.rounded_rectangle([cx - 90, cy - 62, cx + 90, cy + 62], 30, fill=YT_RED + (255,), outline=(20, 20, 20, 255), width=5)
    d.polygon([(cx - 26, cy - 34), (cx - 26, cy + 34), (cx + 38, cy)], fill=(255, 255, 255, 255))
    f = _font("head", 34)
    t = "VIDEO TIẾP THEO"
    d.text((cx - d.textlength(t, font=f) / 2, cy + 100), t, font=f, fill=WHITE)
    lay.add(box, "pop", 0.15)
    # thẻ đăng ký
    card, d = lay.canvas()
    x0, y0, x1, y1 = 1010, 300, 1730, 556
    d.rounded_rectangle([x0, y0, x1, y1], 26, fill=(38, 38, 44, 245), outline=(70, 70, 78, 255), width=2)
    d.ellipse([x0 + 36, y0 + 40, x0 + 156, y0 + 160], fill=RED + (255,), outline=(255, 255, 255, 255), width=4)
    ini = "".join(w[0] for w in name.split()[:2]).upper() or "V"
    fi = _font("head", 52)
    d.text((x0 + 96 - d.textlength(ini, font=fi) / 2, y0 + 66), ini, font=fi, fill=WHITE)
    nf, nl = _fit(_up(name), "head", (42, 36, 30), x1 - x0 - 230, 1)
    d.text((x0 + 186, y0 + 52), nl[0] if nl else "", font=nf, fill=WHITE)
    d.text((x0 + 186, y0 + 112), "Đăng ký để không bỏ lỡ video mới", font=_font("label", 26), fill=(180, 180, 190))
    lay.add(card, "pop", 0.4)
    btn, d = lay.canvas()
    bx, by = x0 + 186, y0 + 168
    for k, nm in enumerate(("thumbs_up", "thumbs_down")):
        em = _icon_img(nm)
        if em is not None:
            em = em.resize((52, 52), Image.LANCZOS)
            btn.alpha_composite(em, (bx + k * 74, by + 2))
    sx = bx + 160
    d.rounded_rectangle([sx, by, sx + 230, by + 58], 29, fill=YT_RED + (255,))
    sf = _font("head", 30)
    d.text((sx + 115 - d.textlength("ĐĂNG KÝ", font=sf) / 2, by + 10), "ĐĂNG KÝ", font=sf, fill=WHITE)
    lay.add(btn, "rise", 0.8)
    bell = _icon_img("bell")
    if bell is not None:
        b, _ = lay.canvas()
        b.alpha_composite(bell.resize((60, 60), Image.LANCZOS), (sx + 252, by - 1))
        lay.add(b, "pop", 1.3)
    if credit_line:
        c, d = lay.canvas()
        for i, ln in enumerate(wrap(d, credit_line, _font("label", 22), 1180)[:2]):  # chừa góc phải cho linh vật
            d.text((170, 670 + i * 32), ln, font=_font("label", 22), fill=(150, 150, 160))
        lay.add(c, "fade", 0.6)
    return lay.save()


EXTRA_ICONS = {"thumbs_up": "👍", "thumbs_down": "👎", "bell": "🔔"}  # icon riêng của màn kết (không dùng theo từ khoá)


# ------------------------------------------------------------------ chọn cảnh làm slide

_TRAIL = {"và", "của", "là", "có", "cho", "với", "một", "những", "các", "khi", "thì", "mà", "được", "này", "đó", "để", "đến",
          "từ", "tại", "ở", "về", "trong", "trên", "sau", "trước", "hay", "hoặc", "nhưng", "vì", "nên", "rằng", "như", "cũng",
          "đang", "sẽ", "đã", "rất", "lại", "ra", "vào"}


_VERBS = {"đều", "đi", "mở", "mua", "bán", "chạy", "giúp", "làm", "tăng", "giảm", "thay", "dùng", "cần", "phải", "muốn", "nói",
          "vẫn", "chỉ", "không", "chưa", "bị", "gặp", "đổ", "tốn", "lên", "xuống", "cũng", "còn", "nhiều", "ít", "hơn", "nhất"}


def _tidy(s: str, max_words: int) -> str:
    w = re.sub(r"\s+", " ", (s or "")).strip(" ,.;:!?…\"“”'()-–").split()[:max_words]
    while len(w) > 1 and w[-1].lower().strip(",.;:!?…") in _TRAIL:
        w = w[:-1]
    out = " ".join(w).strip(" ,.;:!?…")
    return out[:1].upper() + out[1:]


def _digits_ok(s: str, narration: str) -> bool:
    """Chữ trên slide không được có số mà lời đọc không có."""
    return all(n in narration for n in re.findall(r"\d+(?:[.,]\d+)?", s or ""))


_LEAD = re.compile(r"(?i)^(thứ nhất|thứ hai|thứ ba|đầu tiên|tiếp theo|cuối cùng|tuy nhiên|nhưng|vậy|và|còn|ngoài ra|"
                   r"bên cạnh đó|trước hết|nói cách khác)\s*,?\s*")


def section_title(text: str) -> str:
    """Tiêu đề thẻ chia đoạn từ câu đầu: bỏ từ nối mở đầu, lấy vế gọn 4–10 từ (cắt ở dấu phẩy, không cắt giữa cụm)."""
    first = _LEAD.sub("", re.split(r"(?<=[.!?…:])\s+", (text or "").strip())[0]).strip()
    if len(first.split()) <= 10:
        return _tidy(first, 10)
    clauses = [c for c in re.split(r"\s*[,;:—–]\s*", first) if c]
    good = [c for c in clauses if 4 <= len(c.split()) <= 10]
    if good:
        return _tidy(good[0], 10)
    words = first.split()
    cut = next((k for k in range(8, 3, -1) if words[k - 1].lower() not in _TRAIL and words[k].lower() in _TRAIL), 8)
    return _tidy(" ".join(words[:cut]), 10)


def detect_bullets(text: str) -> dict | None:
    """Lời đọc liệt kê: 'gồm: a, b và c' hoặc 'thứ nhất… thứ hai…' → danh sách 2–4 ý."""
    for sent in re.split(r"(?<=[.!?…])\s+", text or ""):
        if ":" in sent:
            head, tail = sent.split(":", 1)
            parts = [p for p in re.split(r"\s*[,;]\s*|\s+và\s+|\s+hoặc\s+", tail) if p.strip()]
            parts = [_tidy(p, 7) for p in parts if 1 <= len(p.split()) <= 9]
            if 2 <= len(parts) <= 5:
                return {"type": "bullets", "title": _tidy(head, 8) if len(head.split()) <= 10 else "", "items": parts[:4]}
    marks = list(re.finditer(r"(?i)\b(thứ nhất|thứ hai|thứ ba|thứ tư|một là|hai là|ba là|đầu tiên|tiếp theo|cuối cùng)\b[,:]?\s*", text or ""))
    if len(marks) >= 2:
        items = []
        for m in marks[:4]:
            rest = (text or "")[m.end():]
            items.append(_tidy(re.split(r"[.;!?…]", rest)[0].split(",")[0], 8))
        items = [i for i in items if len(i.split()) >= 2]
        if len(items) >= 2:
            return {"type": "bullets", "title": "", "items": items}
    return None


_CONTRAST = re.compile(r"(?i)(,\s*trong khi\s+|\s+trong khi\s+|,\s*còn\s+|,\s*ngược lại\s*,?\s*|\s+so với\s+|\s+thay vì\s+)")
_CONTRAST_START = re.compile(r"(?i)^(ngược lại|trong khi đó|còn|trái lại|mặt khác)\b[,]?\s*")


def _side_head(clause: str) -> str:
    """Tên một phía khi so sánh: cụm từ khoá trong vế (vd. 'Xe điện' / 'Xe xăng'), không có thì 3 từ đầu."""
    m = icon_match(clause)
    if m and len(m[1].split()) >= 2:
        return _tidy(m[1], 4)
    return _tidy(" ".join(clause.split()[:3]), 3)


def detect_compare(text: str) -> dict | None:
    """Hai vế đối lập ('…, trong khi …', '… Ngược lại, …') → slide so sánh hai phía."""
    sents = [s for s in re.split(r"(?<=[.!?…])\s+", (text or "").strip()) if s]
    pairs = []
    for s in sents:
        m = _CONTRAST.search(s)
        if m:
            pairs.append((s[:m.start()], s[m.end():]))
    for a, b in zip(sents, sents[1:]):
        if _CONTRAST_START.match(b):
            pairs.append((a, _CONTRAST_START.sub("", b)))
    for left, right in pairs:
        if len(left.split()) < 3 or len(right.split()) < 3:
            continue
        lh, rh = _side_head(left), _side_head(right)
        if not lh or not rh or lh.lower() == rh.lower():
            continue
        return {"type": "compare", "title": lh, "items": [_tidy(left, 9)], "right_title": rh, "right_items": [_tidy(right, 9)],
                "icons": [icon_for(left), icon_for(right)]}
    return None


def detect_icons(text: str) -> dict | None:
    """Lời đọc nhắc ≥ 2 khái niệm có icon → 2–4 icon + nhãn là cụm chữ ngắn quanh từ khoá."""
    words = (text or "").split()
    plain = [re.sub(r"[^\w]", "", strip_accents(w)) for w in words]
    found: list[tuple[str, str]] = []
    used: set[str] = set()
    i = 0
    while i < len(plain) and len(found) < 4:
        hit = None
        for kw, name in _KW:
            n = len(kw)
            if tuple(plain[i:i + n]) == kw:
                hit = (name, n)
                break
        if hit and hit[0] not in used and hit[0] not in ("question",):
            name, n = hit
            chunk = []
            for k, w in enumerate(words[i:i + 4]):
                core = w.lower().strip(",.;:!?…\"“”()")
                if k >= n and (core in _TRAIL or core in _VERBS):
                    break
                chunk.append(w)
                if re.search(r"[,.;:!?…]$", w):
                    break
            label = _tidy(" ".join(chunk), 4)
            if len(label.split()) < 2:
                label = ICONS[name][3]
            found.append((name, label))
            used.add(name)
            i += max(n, len(chunk))  # chữ đã vào nhãn không dò lại (tránh "Xe sạc" rồi "Sạc điện")
        else:
            i += 1
    if len(found) < 2:
        return None
    return {"type": "icons", "title": "", "items": [lb for _, lb in found], "icons": [ic for ic, _ in found]}


def detect(text: str) -> dict | None:
    return detect_bullets(text) or detect_compare(text) or detect_icons(text)


def validate_slide(raw, narration: str) -> dict | None:
    """Slide do Phòng Đạo diễn (Claude) đề xuất: đúng kiểu, chữ ngắn, không có số lạ. Sai → None (dùng cách tự dò)."""
    if not isinstance(raw, dict) or raw.get("type") not in TYPES:
        return None
    t = raw["type"]

    def clean_list(v, k, max_words):
        out = [_tidy(str(x), max_words) for x in (v or []) if isinstance(x, (str, int, float)) and str(x).strip()]
        return [x for x in out if x][:k]

    title = _tidy(str(raw.get("title") or ""), 10)
    items = clean_list(raw.get("items"), 4, 8)
    out = {"type": t, "title": title, "items": items, "source": "llm"}
    if t == "section" and len(title.split()) < 2:
        return None
    if t == "bullets" and len(items) < 2:
        return None
    if t == "icons":
        if len(items) < 2:
            return None
        ics = [str(x) for x in (raw.get("icons") or [])]
        out["icons"] = [ics[k] if k < len(ics) and ics[k] in ICONS else (icon_for(items[k]) or "bulb") for k in range(len(items))]
    if t == "compare":
        out["right_title"] = _tidy(str(raw.get("right_title") or ""), 6)
        out["right_items"] = clean_list(raw.get("right_items"), 3, 9)
        out["items"] = items[:3]
        if not (title and out["right_title"] and out["items"] and out["right_items"]):
            return None
        ics = [str(x) for x in (raw.get("icons") or [])] + ["", ""]
        out["icons"] = [ics[0] if ics[0] in ICONS else None, ics[1] if ics[1] in ICONS else None]
    text = " ".join([out["title"], *out["items"], out.get("right_title", ""), *out.get("right_items", [])])
    if not _digits_ok(text, narration):
        return None
    return out


def plan_slides(scenes: list[dict], plan: dict[int, dict], total: float, reserved: set[int] | None = None) -> dict[int, dict]:
    """Chọn cảnh nào thành slide. scenes: [{idx, text, start, end, new_par}] theo thứ tự.
    - ~1/4 số cảnh, không 2 slide liền nhau, không slide ở cảnh đầu/cuối và 15 giây mở đầu;
    - thẻ chia đoạn ở cảnh bắt đầu đoạn văn mới, rải đều khoảng 2–3 phút một thẻ;
    - ưu tiên slide Claude đề xuất (plan[idx]['slide']), còn lại tự dò lời đọc (liệt kê / so sánh / nhiều khái niệm)."""
    n = len(scenes)
    reserved = reserved or set()
    if n < 6:
        return {}
    budget = max(1, round(SLIDE_RATIO * n))
    n_sec = max(1, min(7, round(total / SECTION_EVERY_S)))
    by_idx = {s["idx"]: s for s in scenes}
    last_idx = scenes[-1]["idx"]
    out: dict[int, dict] = {}

    def free(i: int, need_s: float) -> bool:
        s = by_idx[i]
        return (i not in reserved and i != scenes[0]["idx"] and i != last_idx and s["start"] >= NO_SLIDE_BEFORE_S
                and s["end"] - s["start"] >= need_s and all(abs(i - j) >= MIN_GAP for j in out))

    llm = {i: sl for i, sl in ((i, validate_slide((plan.get(i) or {}).get("slide"), by_idx[i]["text"])) for i in by_idx) if sl}
    # 1) thẻ chia đoạn
    sec_llm = [i for i, sl in llm.items() if sl["type"] == "section"]
    if sec_llm:
        for i in sorted(sec_llm)[: n_sec + 2]:
            if free(i, 3.0):
                out[i] = llm[i]
    else:
        starts = [s for s in scenes if s.get("new_par") and free(s["idx"], 3.0)]
        for k in range(n_sec):
            t = total * (k + 0.6) / (n_sec + 0.4)
            cand = [s for s in starts if free(s["idx"], 3.0)]
            if not cand:
                break
            s = min(cand, key=lambda x: abs(x["start"] - t))
            if abs(s["start"] - t) > total / (n_sec + 1):
                continue
            title = section_title(s["text"])
            if len(title.split()) >= 3 and strip_accents(title) not in {strip_accents(v["title"]) for v in out.values()}:
                out[s["idx"]] = {"type": "section", "title": title, "source": "heuristic"}
    # 2) slide nội dung: rải đều cả video (mỗi mốc thời gian chọn ứng viên gần nhất, Claude đề xuất được ưu tiên),
    #    cùng một nội dung không lên 2 lần
    cands = {i: sl for i, sl in llm.items() if sl["type"] != "section"}
    for s in scenes:
        if s["idx"] not in llm:
            sl = detect(s["text"])
            if sl:
                cands[s["idx"]] = sl | {"source": "heuristic"}
    seen = {signature(v) for v in out.values()}
    span = max(1.0, total - NO_SLIDE_BEFORE_S)
    win = span / budget
    for k in range(budget):
        t = NO_SLIDE_BEFORE_S + win * (k + 0.5)
        pool = [(i, sl) for i, sl in cands.items() if abs(by_idx[i]["start"] - t) <= win * 0.75 and signature(sl) not in seen
                and free(i, MIN_SLIDE_S)]
        if not pool:
            continue
        i, sl = min(pool, key=lambda x: (abs(by_idx[x[0]]["start"] - t) + (0 if x[1].get("source") == "llm" else win * 0.3)))
        out[i] = sl
        seen.add(signature(sl))
    return dict(sorted(out.items()))


def signature(sl: dict) -> str:
    return strip_accents(" ".join([sl.get("type", ""), sl.get("title", ""), *sl.get("items", []), *sl.get("right_items", [])]))


def trend_of(text: str) -> str:
    t = strip_accents(text or "")
    up = len(re.findall(r"\b(tang|cao hon|vuot|ky luc|bung no)\b", t))
    down = len(re.findall(r"\b(giam|thap hon|sut|lao doc|mat)\b", t))
    return "up" if up > down else "down" if down > up else ""


LLM_NOTE = """
VIDEO KIỂU GIẢI THÍCH: thêm trường "slide" cho khoảng 1/4 số cảnh (không 2 cảnh liền nhau, không cảnh idx 0 và cảnh cuối) để
thay hình bằng slide đồ họa; cảnh khác KHÔNG có trường slide. Dạng:
{"type": "section|bullets|compare|icons", "title": "...", "items": ["..."], "right_title": "...", "right_items": ["..."], "icons": ["car"]}
- section: thẻ mở một Ý LỚN mới (title 4–10 từ, dạng luận điểm hoặc câu hỏi gây tò mò), khoảng 1 thẻ mỗi 2–3 phút, đặt ở cảnh
  bắt đầu ý mới.
- bullets: lời đọc liệt kê → items 2–4 ý, mỗi ý ≤ 6 từ; title tuỳ chọn.
- compare: lời đọc so sánh hai phía → title / right_title là tên hai phía (≤ 4 từ), items / right_items 1–3 ý ≤ 8 từ;
  icons = [icon phía trái, icon phía phải].
- icons: 2–4 khái niệm → items là nhãn ≤ 5 từ, icons là tên icon tương ứng lấy trong "icons_available".
Chữ trên slide chỉ TÓM lời đọc của chính cảnh đó, KHÔNG thêm số liệu không có trong lời đọc."""


# ------------------------------------------------------------------ cảnh HOẠT HÌNH CHIBI (phần 3 + 5, chủ kênh 01/12/2026 19:57)
# ~15% số cảnh là tranh hoạt hình 2D phẳng (nhân vật chibi đầu to, viền đậm, màu phẳng) minh họa CON NGƯỜI và TÌNH HUỐNG
# trong lời đọc (người mua phân vân, chủ xe sạc ở nhà, gia đình đi chơi…) — như các cảnh hoạt hình xen giữa ảnh thật trong
# video mẫu. Tranh tạo bằng AI (Cloudflare miễn phí → fal.ai), luôn dán nhãn "Ảnh minh họa AI".

CARTOON_RATIO = 0.15
CARTOON_STYLE = (
    "flat 2D cartoon illustration for a YouTube explainer video, cute chibi characters with big round heads and simple "
    "friendly faces, thick dark outlines, flat solid colors, no gradients, minimal shading, simple clean background, "
    "Vietnamese everyday setting, wide 16:9 composition. No text, no letters, no numbers, no logos, no brand names, "
    "no license plates, no watermark, no real people")

# nhân vật / tình huống trong lời đọc (không dấu) → mô tả tranh tiếng Anh
PERSONAS: list[tuple[tuple[str, ...], str]] = [
    (("nguoi mua", "khach hang", "nguoi tieu dung", "mua xe"), "a young Vietnamese buyer comparing cars in a showroom"),
    (("chu xe", "nguoi dung xe", "tai xe", "nguoi lai"), "a car owner standing proudly next to a small electric car"),
    (("gia dinh", "vo chong", "con cai", "bo me", "ong ba"), "a small Vietnamese family loading bags into their car"),
    (("ky thuat vien", "tho sua", "bao duong", "sua chua"), "a mechanic in overalls checking a car battery in a garage"),
    (("cong nhan", "nha may", "day chuyen"), "factory workers in helmets assembling a car on a production line"),
    (("nhan vien ban hang", "dai ly", "tu van"), "a friendly salesperson explaining a car to a customer"),
    (("doanh nghiep", "lanh dao", "giam doc", "hang xe"), "business people shaking hands in a modern office"),
    (("sinh vien", "nguoi tre", "gioi tre"), "young people chatting about cars on a city sidewalk"),
    (("hang xom", "ban be", "dong nghiep"), "neighbors chatting in front of their houses next to a parked car"),
    (("nguoi dan", "cong dong", "nguoi viet"), "people riding scooters and driving cars on a busy Vietnamese street"),
]
SETTINGS = [
    (("tram sac", "sac"), "at an electric car charging station"),
    (("tai nha", "nha rieng", "chung cu", "can ho"), "at home in the evening"),
    (("ket xe", "un tac", "gio cao diem"), "in a traffic jam"),
    (("duong dai", "di xa", "cao toc", "du lich"), "on a highway road trip"),
    (("mua mua", "ngap", "mua lon"), "on a rainy flooded street"),
]
MOODS = [
    (("lo lang", "lo ngai", "so", "bat an", "nguy co"), "looking worried"),
    (("phan van", "dan do", "can nhac", "boi roi", "lieu"), "looking thoughtful and unsure"),
    (("vui", "hai long", "thich", "tiet kiem"), "smiling happily"),
    (("bat ngo", "khong ngo", "soc"), "looking surprised"),
    (("buc", "that vong", "hoi han", "tuc"), "looking frustrated"),
]


def _has(t: str, kws: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(k)}\b", t) for k in kws)


def cartoon_moment(text: str) -> str | None:
    """Lời đọc nói về con người / tình huống → mô tả tranh hoạt hình (tiếng Anh); không có → None."""
    t = strip_accents(text or "")
    who = next((p for kws, p in PERSONAS if _has(t, kws)), None)
    if not who:
        return None
    where = next((p for kws, p in SETTINGS if _has(t, kws)), "")
    mood = next((p for kws, p in MOODS if _has(t, kws)), "")
    return ", ".join(x for x in (who, mood, where) if x)


def cartoon_prompt(base: str) -> str:
    from .ai_images import NEGATIVE_FACTS

    b = NEGATIVE_FACTS.sub("", base or "a Vietnamese family next to their small electric car")
    b = re.sub(r"\d", "", b)
    b = re.sub(r"\b(photo|photograph|photorealistic|realistic|cinematic|footage|video|stock)\b", "", b, flags=re.I)
    b = re.sub(r"\s+", " ", b).strip(" ,.")
    return f"{b}. {CARTOON_STYLE}"[:1500]


def plan_cartoons(scenes: list[dict], plan: dict[int, dict], total: float, slides: dict[int, dict], limit: int,
                  reserved: set[int] | None = None) -> dict[int, str]:
    """Cảnh nào thành tranh hoạt hình: {idx: mô tả tranh}. ~15% số cảnh (tối đa `limit`), không liền slide / tranh khác,
    không cảnh đầu/cuối; Claude đề xuất (plan[idx]['cartoon'] + image_prompt_en) trước, thiếu thì tự dò nhân vật."""
    n = len(scenes)
    reserved = reserved or set()
    budget = min(max(0, int(limit)), round(CARTOON_RATIO * n))
    if n < 6 or budget <= 0:
        return {}
    by_idx = {s["idx"]: s for s in scenes}
    first, last = scenes[0]["idx"], scenes[-1]["idx"]
    out: dict[int, str] = {}

    def free(i: int) -> bool:
        s = by_idx[i]
        return (i not in reserved and i not in (first, last) and s["end"] - s["start"] >= 3.0
                and all(abs(i - j) >= 2 for j in [*slides, *out]))

    cands: dict[int, tuple[str, bool]] = {}
    for s in scenes:
        p = plan.get(s["idx"]) or {}
        if p.get("cartoon") and p.get("image_prompt_en"):
            cands[s["idx"]] = (p["image_prompt_en"], True)
        else:
            m = cartoon_moment(s["text"])
            if m:
                cands[s["idx"]] = (m, False)
    win = max(1.0, total) / budget
    used_prompts: set[str] = set()
    for k in range(budget):
        t = win * (k + 0.5)
        pool = [(i, c) for i, c in cands.items() if abs(by_idx[i]["start"] - t) <= win * 0.75 and free(i)
                and c[0] not in used_prompts]
        if not pool:
            continue
        i, (prompt, _) = min(pool, key=lambda x: abs(by_idx[x[0]]["start"] - t) + (0 if x[1][1] else win * 0.3))
        out[i] = prompt
        used_prompts.add(prompt)
    return dict(sorted(out.items()))


CARTOON_NOTE = """
- cartoon: true cho khoảng 15% số cảnh (không trùng / liền cảnh có slide) mà lời đọc nói về CON NGƯỜI hoặc TÌNH HUỐNG đời
  thường (người mua phân vân ở showroom, chủ xe sạc ở nhà, gia đình đi chơi, kỹ thuật viên kiểm tra pin…). Cảnh đó vẽ thành
  tranh hoạt hình chibi 2D phẳng: image_prompt_en tả nhân vật (người Việt, không người thật), hành động, cảm xúc, bối cảnh."""


# ------------------------------------------------------------------ cảnh BÌNH LUẬN (linh vật lớn trên nền tối, như video mẫu)

COMMENT_EVERY_S = 180.0  # ~1 cảnh / 3 phút
COMMENT_MAX = 6


def spotlight_bg(out: Path) -> Path:
    """Nền xanh đêm có quầng sáng sau lưng linh vật (bên phải) + lưới mờ."""
    if out.exists():
        return out
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    base = np.array((12, 18, 38), np.float32)
    glow = np.exp(-(((xx - 1500) / 620) ** 2 + ((yy - 640) / 520) ** 2))[..., None]
    a = base + glow * np.array((48, 70, 130), np.float32)
    img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img, "RGBA")
    for x in range(48, W, 96):
        d.line([(x, 0), (x, H)], fill=(255, 255, 255, 12), width=2)
    for y in range(24, H, 96):
        d.line([(0, y), (W, y)], fill=(255, 255, 255, 12), width=2)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=92)
    return out


def slide_comment(path: Path, text: str, brand: str, demo: bool = False, label: str = "BÌNH LUẬN") -> Path:
    """Chữ bình luận bên trái (linh vật lớn đứng bên phải, dựng ở renderer): nhãn đỏ + dấu ngoặc kép + 2–4 dòng chữ lớn,
    từ quan trọng tô vàng, từng dòng trồi lên."""
    from .graphics import _lines_rise
    from .motion_text import display_font

    lay = _layers(path, brand, demo)
    tag, d = lay.canvas()
    f = _font("head", 34)
    tw = d.textlength(label, font=f)
    d.rounded_rectangle([150, 190, 150 + tw + 48, 248], 10, fill=RED + (255,))
    d.text((174, 197), label, font=f, fill=WHITE)
    lay.add(tag, "slide", 0.05)
    q, d = lay.canvas()
    d.text((140, 250), "“", font=display_font(200), fill=(255, 214, 0, 255))
    lay.add(q, "pop", 0.15)
    d0 = ImageDraw.Draw(Image.new("L", (8, 8)))
    for size in (78, 68, 58, 50):
        fl = display_font(size)
        lines = wrap(d0, text, fl, 1020)
        if len(lines) <= 4:
            break
    lines = lines[:4]
    _lines_rise(lay, lines, fl, lambda d, ln, f: 160, 400, int(fl.size * 1.2), text, start=0.3, gap=0.16)
    return lay.save()


def plan_comments(rows: list[dict], plan: dict[int, dict], taken: set[int], total: float) -> dict[int, str]:
    """Cảnh bình luận: {idx: kind gốc}. Chọn trong cảnh chữ nhấn / câu hỏi (theo kế hoạch Phòng Đạo diễn), ~1 cảnh mỗi 3 phút
    (tối đa 6), rải đều, không 30 giây đầu / cảnh cuối, cảnh ≥ 4 giây, cách slide / tranh / cờ ≥ 3 cảnh."""
    n = len(rows)
    budget = min(COMMENT_MAX, max(1, round(total / COMMENT_EVERY_S)))
    if n < 10:
        return {}
    last = rows[-1]["idx"]
    cands = [r for r in rows if (plan.get(r["idx"]) or {}).get("kind") in ("keypoint", "question") and r["start"] >= 30
             and r["idx"] != last and r["end"] - r["start"] >= 4.0]
    out: dict[int, str] = {}
    win = total / budget
    for k in range(budget):
        t = win * (k + 0.5)
        pool = [r for r in cands if abs(r["start"] - t) <= win * 0.6 and all(abs(r["idx"] - j) >= 3 for j in [*taken, *out])]
        if pool:
            r = min(pool, key=lambda r: abs(r["start"] - t))
            out[r["idx"]] = plan[r["idx"]]["kind"]
    return out
