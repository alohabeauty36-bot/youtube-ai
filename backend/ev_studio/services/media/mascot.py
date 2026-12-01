"""LINH VẬT DẪN CHUYỆN (phần 4 kiểu video giải thích — chủ kênh 01/12/2026 21:20 "làm tiếp").

Một nhân vật hoạt hình đứng góc dưới bên phải như người bình luận (như linh vật trong video mẫu), xuất hiện ở ~10% số cảnh
tư liệu: trồi lên từ mép dưới, nhún nhẹ, miệng mấp máy theo lời đọc; tư thế theo nội dung cảnh (chỉ tay vào chữ nhấn,
suy nghĩ khi đặt câu hỏi, ngạc nhiên khi có điều bất ngờ). Phụ đề các cảnh đó dịch sang trái để không bị che.

Ba nhân vật GỐC vẽ bằng code cho Vựa Tin 365 (không chép linh vật kênh khác):
- pin   : "Bé Pin" — viên pin xanh lá, nơ đỏ, tia sét trên bụng
- phich : "Phích" — rô-bốt đầu phích cắm sạc, màn hình mặt phát sáng
- set   : "Sét" — tia sét vàng tinh nghịch
Hoặc "rieng": chủ kênh tải ảnh PNG nền trong suốt của nhân vật riêng (media_library/mascot/<tư thế>.png).
"""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw

from ...config import get_settings

POSES = ("neutral", "talk", "point", "think", "surprised")
DESIGNS = {"pin": "Bé Pin", "phich": "Phích", "set": "Sét"}
CHOICES = ("tat", *DESIGNS, "rieng")
POSE_LABEL = {"neutral": "Bình thường", "talk": "Đang nói (miệng mở)", "point": "Chỉ tay", "think": "Suy nghĩ",
              "surprised": "Ngạc nhiên"}
CW, CH = 600, 720            # khung một tư thế (px, ảnh cuối)
S = 3                        # vẽ ở độ phân giải ×3 rồi thu nhỏ → nét mịn
INK = (30, 30, 38)
WHITE = (255, 255, 255)
CHEEK = (255, 128, 140, 120)
RATIO = 0.10                 # ~10% số cảnh có linh vật
H_ON_SCREEN = 560            # chiều cao nhân vật trên khung 1080p
X_RIGHT = 1890               # mép phải nhân vật
SUB_MARGIN_R = 600           # phụ đề cảnh có linh vật: chừa lề phải


# ------------------------------------------------------------------ nét vẽ dùng chung

def _p(v):  # toạ độ khung gốc → khung ×S
    return tuple(int(round(x * S)) for x in v)


def _line(d, pts, color, w, outline=True):
    pts = [_p(p) for p in pts]
    if outline:
        d.line(pts, fill=INK, width=int((w + 9) * S), joint="curve")
        for x, y in (pts[0], pts[-1]):
            r = (w + 9) * S / 2
            d.ellipse([x - r, y - r, x + r, y + r], fill=INK)
    d.line(pts, fill=color, width=int(w * S), joint="curve")
    for x, y in (pts[0], pts[-1]):
        r = w * S / 2
        d.ellipse([x - r, y - r, x + r, y + r], fill=color)


def _ellipse(d, box, fill, w=5):
    d.ellipse(_p(box), fill=fill, outline=INK, width=int(w * S))


def _rrect(d, box, r, fill, w=5):
    d.rounded_rectangle(_p(box), int(r * S), fill=fill, outline=INK, width=int(w * S))


def _poly(d, pts, fill, w=5):
    d.polygon([_p(p) for p in pts], fill=fill, outline=INK, width=int(w * S))


def _hand(d, xy, color, r=17):
    _ellipse(d, (xy[0] - r, xy[1] - r, xy[0] + r, xy[1] + r), color, 5)


def _face(d, cx, cy, pose, k=1.0, glow=None):
    """Mắt to + lông mày + má hồng + miệng theo tư thế. glow: mắt phát sáng kiểu màn hình (rô-bốt)."""
    big = 1.18 if pose == "surprised" else 1.0
    ex, ew, eh = 46 * k, 30 * k * big, 36 * k * big
    look = {"think": (-9 * k, -10 * k), "point": (-10 * k, 0)}.get(pose, (0, 0))
    for sx in (-1, 1):
        x = cx + sx * ex
        if glow:
            d.ellipse(_p((x - ew * 0.8, cy - eh * 0.9, x + ew * 0.8, cy + eh * 0.9)), fill=glow)
            d.ellipse(_p((x - ew * 0.35 + look[0] * 0.5, cy - eh * 0.45 + look[1] * 0.5, x - ew * 0.05 + look[0] * 0.5,
                          cy - eh * 0.1 + look[1] * 0.5)), fill=WHITE)
        else:
            _ellipse(d, (x - ew, cy - eh, x + ew, cy + eh), WHITE, 4.5 * k)
            pr = (13 if pose != "surprised" else 10) * k
            px, py = x + look[0] + 3 * k * (-sx if pose == "talk" else 0), cy + look[1] + 4 * k
            d.ellipse(_p((px - pr, py - pr, px + pr, py + pr)), fill=INK)
            d.ellipse(_p((px - pr * 0.25 - 4 * k, py - pr * 0.6 - 3 * k, px + pr * 0.25 - 4 * k, py - pr * 0.1 - 3 * k)), fill=WHITE)
        # lông mày
        by = cy - eh - 16 * k - (10 * k if pose == "surprised" else 0)
        tilt = {"think": (6 * k if sx < 0 else -8 * k), "surprised": -4 * k * sx * -1}.get(pose, 0)
        _line(d, [(x - 18 * k, by + tilt * (1 if sx < 0 else 0)), (x + 18 * k, by + tilt * (0 if sx < 0 else 1))], INK,
              7 * k, outline=False)
    if not glow:
        for sx in (-1, 1):
            d.ellipse(_p((cx + sx * 78 * k - 16 * k, cy + 30 * k, cx + sx * 78 * k + 16 * k, cy + 44 * k)), fill=CHEEK)
    my = cy + 58 * k
    mcol = glow or INK
    if pose in ("talk", "point"):
        _ellipse(d, (cx - 24 * k, my - 14 * k, cx + 24 * k, my + 22 * k), (150, 30, 50) if not glow else (10, 20, 30), 4.5 * k)
        d.ellipse(_p((cx - 13 * k, my + 4 * k, cx + 13 * k, my + 18 * k)), fill=(255, 120, 140) if not glow else glow)
    elif pose == "surprised":
        _ellipse(d, (cx - 13 * k, my - 10 * k, cx + 13 * k, my + 20 * k), (120, 20, 40) if not glow else (10, 20, 30), 4.5 * k)
    elif pose == "think":
        _line(d, [(cx - 16 * k, my + 4 * k), (cx - 2 * k, my), (cx + 14 * k, my + 6 * k)], mcol, 6 * k, outline=False)
    else:
        d.arc(_p((cx - 26 * k, my - 22 * k, cx + 26 * k, my + 12 * k)), 20, 160, fill=mcol, width=int(7 * k * S))


def _arms(d, pose, l_sh, r_sh, color):
    """Hai tay theo tư thế. l_sh/r_sh: vai trái/phải (trên khung)."""
    lx, ly = l_sh
    rx, ry = r_sh
    if pose == "point":  # tay trái giơ chỉ sang trái (về phía chữ / nội dung)
        hand = (lx - 150, ly - 120)
        _line(d, [l_sh, (lx - 80, ly - 60), hand], color, 18)
        _line(d, [hand, (hand[0] - 34, hand[1] - 18)], color, 10)  # ngón trỏ
        _hand(d, hand, color)
        _line(d, [r_sh, (rx + 30, ry + 70), (rx + 20, ry + 120)], color, 18)
        _hand(d, (rx + 20, ry + 128), color)
    elif pose == "think":  # tay phải chống cằm, tay trái khoanh
        _line(d, [r_sh, (rx + 10, ry + 70), (rx - 70, ry - 2)], color, 18)
        _hand(d, (rx - 76, ry - 8), color)
        _line(d, [l_sh, (lx + 10, ly + 80), (lx + 90, ly + 70)], color, 18)
        _hand(d, (lx + 96, ly + 70), color)
    elif pose == "surprised":  # hai tay giơ lên
        _line(d, [l_sh, (lx - 60, ly - 40), (lx - 80, ly - 120)], color, 18)
        _hand(d, (lx - 82, ly - 128), color, 19)
        _line(d, [r_sh, (rx + 60, ry - 40), (rx + 80, ry - 120)], color, 18)
        _hand(d, (rx + 82, ry - 128), color, 19)
    elif pose == "talk":  # một tay mở ra như đang giải thích
        _line(d, [l_sh, (lx - 70, ly + 40), (lx - 120, ly - 10)], color, 18)
        _hand(d, (lx - 128, ly - 16), color, 19)
        _line(d, [r_sh, (rx + 30, ry + 70), (rx + 20, ry + 120)], color, 18)
        _hand(d, (rx + 20, ry + 128), color)
    else:
        _line(d, [l_sh, (lx - 30, ly + 70), (lx - 20, ly + 120)], color, 18)
        _hand(d, (lx - 20, ly + 128), color)
        _line(d, [r_sh, (rx + 30, ry + 70), (rx + 20, ry + 120)], color, 18)
        _hand(d, (rx + 20, ry + 128), color)


def _legs(d, xs, top, color, shoe=(52, 56, 70)):
    for x in xs:
        _line(d, [(x, top), (x, top + 70)], color, 22)
        _rrect(d, (x - 30, top + 62, x + 34, top + 96), 16, shoe)


# ------------------------------------------------------------------ 3 nhân vật

def _pin(d, pose):
    green, dark = (46, 204, 113), (30, 160, 90)
    cx = 300
    _legs(d, (250, 350), 560, green)
    _rrect(d, (270, 118, 330, 158), 12, (120, 128, 140))           # cực pin
    _rrect(d, (190, 150, 410, 590), 70, green, 7)                     # thân pin
    d.rounded_rectangle(_p((214, 430, 386, 566)), int(48 * S), fill=dark)  # vạch sạc dưới bụng
    _poly(d, [(312, 444), (276, 506), (302, 506), (288, 556), (330, 486), (304, 486), (318, 444)], (255, 214, 0), 4)
    _poly(d, [(300, 394), (256, 372), (256, 418)], (220, 40, 50), 4)  # nơ đỏ
    _poly(d, [(300, 394), (344, 372), (344, 418)], (220, 40, 50), 4)
    _ellipse(d, (288, 382, 312, 406), (190, 30, 40), 4)
    _arms(d, pose, (196, 390), (404, 390), green)
    _face(d, cx, 262, pose, 1.0)


def _phich(d, pose):
    blue, steel = (52, 152, 219), (176, 186, 198)
    _legs(d, (255, 345), 575, blue)
    _rrect(d, (232, 40, 262, 132), 8, steel)                         # 2 chân phích làm ăng-ten
    _rrect(d, (338, 40, 368, 132), 8, steel)
    _rrect(d, (205, 400, 395, 590), 46, blue, 7)                     # thân
    _line(d, [(395, 540), (440, 560), (470, 520), (455, 488)], (60, 66, 80), 12)  # dây sạc vòng sau lưng
    _rrect(d, (150, 120, 450, 410), 84, blue, 7)                     # đầu
    _rrect(d, (186, 168, 414, 372), 58, (24, 32, 48), 5)             # màn hình mặt
    _ellipse(d, (282, 470, 318, 506), (255, 214, 0), 4)              # nút đèn trên ngực
    _arms(d, pose, (207, 440), (393, 440), blue)
    _face(d, 300, 248, pose, 0.92, glow=(92, 235, 255))


def _set(d, pose):
    yel, org = (255, 205, 40), (245, 150, 30)
    _legs(d, (262, 340), 560, org)
    bolt = [(330, 70), (170, 340), (282, 340), (220, 600), (420, 300), (306, 300), (380, 70)]
    _poly(d, bolt, yel, 8)
    _poly(d, [(352, 92), (236, 300), (262, 300), (330, 120)], (255, 236, 140), 0)  # vệt sáng
    _arms(d, pose, (236, 372), (376, 372), org)
    _face(d, 300, 300, pose, 0.82)


DRAW = {"pin": _pin, "phich": _phich, "set": _set}


def draw(design: str, pose: str) -> Image.Image:
    img = Image.new("RGBA", (CW * S, CH * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    DRAW[design](d, pose)
    if pose == "think":  # bong bóng "?" nhỏ
        _ellipse(d, (440, 70, 540, 170), WHITE, 5)
        d.text(_p((470, 78)), "?", fill=INK, font=_qfont())
    return img.resize((CW, CH), Image.LANCZOS)  # khung cố định: mọi tư thế cùng tỉ lệ, cùng vị trí chân


def _qfont():
    from PIL import ImageFont

    from ...config import FONT_DIR

    try:
        return ImageFont.truetype(str(FONT_DIR / "InterDisplay-ExtraBold.otf"), 80 * S)
    except OSError:
        return ImageFont.load_default()


# ------------------------------------------------------------------ chọn nhân vật / tư thế

def choice(settings=None) -> str:
    v = getattr(settings or get_settings(), "mascot", "tat")
    return v if v in CHOICES else "tat"


def custom_dir(settings=None) -> Path:
    return (settings or get_settings()).media_library_dir / "mascot"


def custom_poses(settings=None) -> dict[str, Path]:
    d = custom_dir(settings)
    return {p: d / f"{p}.png" for p in POSES if (d / f"{p}.png").exists()}


def pose_image(pose: str, settings=None, design: str | None = None) -> Path | None:
    """Ảnh một tư thế của linh vật đang chọn (vẽ sẵn → artifacts/_mascot; riêng → ảnh chủ kênh, thiếu tư thế thì dùng
    'neutral'). Linh vật tắt / ảnh riêng chưa có 'neutral' → None."""
    s = settings or get_settings()
    c = design or choice(s)
    if c == "tat":
        return None
    if c == "rieng":
        cp = custom_poses(s)
        return cp.get(pose) or cp.get("neutral")
    out = s.artifacts_dir / "_mascot" / f"{c}_{pose}.png"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        draw(c, pose).save(out, "PNG")
    return out


SURPRISE = re.compile(r"\b(bat ngo|khong ngo|soc|that ra|su that la|nguoc doi|ky la|dang kinh ngac)\b")


def pose_for(kind: str, text: str) -> str:
    from ..ranker import strip_accents

    t = strip_accents(text or "")
    if kind == "question" or (text or "").strip().endswith("?"):
        return "think"
    if "!" in (text or "") or SURPRISE.search(t):
        return "surprised"
    if kind == "keypoint":
        return "point"
    return "talk"


def plan_scenes(rows: list[dict], taken: set[int] | None = None) -> dict[int, str]:
    """Cảnh nào có linh vật: {idx: tư thế}. rows: [{idx, kind, text, start, end}] theo thứ tự.
    ~10% số cảnh, chỉ cảnh tư liệu (broll / keypoint / question — không slide, không tranh chibi, không mở đầu/kết),
    cảnh ≥ 3,5 giây, cách nhau ≥ 4 cảnh, rải đều; ưu tiên cảnh câu hỏi / chữ nhấn."""
    n = len(rows)
    if n < 8:
        return {}
    budget = max(1, round(RATIO * n))
    total = rows[-1]["end"]
    ok = [r for r in rows[1:-1] if r["kind"] in ("broll", "keypoint", "question") and r["end"] - r["start"] >= 3.5
          and r["start"] >= 10]
    out: dict[int, str] = {}
    win = total / budget
    for k in range(budget):
        t = win * (k + 0.5)
        pool = [r for r in ok if abs(r["start"] - t) <= win * 0.6 and all(abs(r["idx"] - j) >= 4 for j in [*out, *(taken or ())])]
        if not pool:
            continue
        r = min(pool, key=lambda r: abs(r["start"] - t) - (win * 0.3 if r["kind"] == "question" else 0))
        pose = pose_for(r["kind"], r["text"])
        prev = out[max(out)] if out else None
        if pose == prev and pose in ("talk", "point"):  # đổi tư thế để không lặp
            pose = "talk" if pose == "point" else "point"
        out[r["idx"]] = pose
    return dict(sorted(out.items()))


def layer_for(pose: str, settings=None, height: int = 0, x_right: int = 0) -> dict | None:
    """Thông tin dựng cảnh: ảnh tư thế (+ ảnh miệng mở để mấp máy), vị trí góc dưới phải, phần chân khuất dưới mép.
    height / x_right: cỡ và mép phải khác mặc định (cảnh bình luận dùng linh vật lớn)."""
    height = height or H_ON_SCREEN
    x_right = x_right or X_RIGHT
    s = settings or get_settings()
    base = pose_image(pose, s)
    if base is None:
        return None
    flap = None
    if pose in ("talk", "neutral", "point"):  # miệng mấp máy: xen kẽ ảnh 'neutral' (miệng khép) và tư thế miệng mở
        closed = pose_image("neutral", s)
        if closed is not None and Path(closed) != Path(base):
            flap = str(closed)
    out_dir = s.artifacts_dir / "_mascot" / "scaled"
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    with Image.open(base) as im0:
        k = height / im0.height
    for p in [base] + ([flap] if flap else []):
        q = out_dir / f"{Path(p).parent.name}_{Path(p).stem}_{height}.png"
        if not q.exists() or q.stat().st_mtime < Path(p).stat().st_mtime:
            with Image.open(p) as im:
                im.convert("RGBA").resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS).save(q)
        paths.append(q)
    with Image.open(paths[0]) as im:
        w, h = im.size
    return {"path": str(paths[0]), "flap": str(paths[1]) if len(paths) > 1 else None, "pose": pose,
            "x": x_right - w, "y": 1080 - h + int(h * 0.08)}


def filters(m: dict, duration: float, base: str, first_input: int, fps: int) -> tuple[str, str, list[str]]:
    """FFmpeg: linh vật trồi lên từ mép dưới (0,45 giây, giảm tốc), nhún nhẹ theo nhịp, miệng mấp máy, mờ dần cuối cảnh."""
    inputs, parts = [], []
    k = first_input
    e = "(1-pow(1-min(max((t-0.1)/0.45,0),1),3))"
    y = f"{m['y']}+300*(1-{e})+6*sin(2*PI*t*1.3)"
    fade = f",fade=t=out:st={max(0.0, duration - 0.35):.2f}:d=0.3:alpha=1" if duration > 2.2 else ""
    inputs += ["-loop", "1", "-framerate", str(fps), "-i", m["path"]]
    parts.append(f"[{k}:v]format=rgba{fade}[ms];[{base}][ms]overlay=x={m['x']}:y='{y}':format=auto:eof_action=repeat[msv]")
    last = "msv"
    if m.get("flap"):  # khung miệng khép phủ lên ~ nửa thời gian, nhịp không đều như đang nói
        k += 1
        inputs += ["-loop", "1", "-framerate", str(fps), "-i", m["flap"]]
        en = "gt(sin(2*PI*t*3.1)+0.6*sin(2*PI*t*5.3),0.15)"
        parts.append(f"[{k}:v]format=rgba{fade}[mf];[{last}][mf]overlay=x={m['x']}:y='{y}':format=auto:eof_action=repeat:"
                     f"enable='{en}'[mfv]")
        last = "mfv"
    return ";".join(parts), last, inputs


COMMENT_H, COMMENT_X = 860, 1880  # cảnh bình luận: linh vật lớn bên phải

THUMB_POSES = {"A": "surprised", "B": "point"}  # thumbnail A/B: ngạc nhiên / chỉ vào chữ


def sticker(pose: str, height: int, settings=None, outline: int = 12) -> Image.Image | None:
    """Linh vật dạng "sticker" cho thumbnail: cắt sát nhân vật, viền trắng dày + bóng đổ để nổi trên mọi nền."""
    from PIL import ImageFilter

    p = pose_image(pose, settings)
    if p is None:
        return None
    im = Image.open(p).convert("RGBA")
    box = im.getchannel("A").point(lambda v: 255 if v > 10 else 0).getbbox()
    if not box:
        return None
    im = im.crop(box)
    k = height / im.height
    im = im.resize((max(1, int(im.width * k)), height), Image.LANCZOS)
    pad = outline * 3
    canvas = Image.new("RGBA", (im.width + 2 * pad, im.height + 2 * pad), (0, 0, 0, 0))
    a = Image.new("L", canvas.size, 0)
    a.paste(im.getchannel("A"), (pad, pad))
    ring = a.filter(ImageFilter.MaxFilter(outline * 2 + 1))
    shadow = ring.filter(ImageFilter.GaussianBlur(outline))
    canvas.paste((0, 0, 0, 150), (outline // 2, outline), shadow)                 # bóng đổ
    canvas.paste((255, 255, 255, 255), (0, 0), ring)                              # viền trắng
    canvas.alpha_composite(im, (pad, pad))
    return canvas


def busy_ranges(scenes) -> list[tuple[float, float]]:
    """Khoảng thời gian có linh vật (để phụ đề chừa lề phải)."""
    out = []
    for sc in scenes:
        if ((sc.payload or {}).get("bg") or {}).get("mascot"):
            out.append((sc.start_seconds, sc.end_seconds))
    return out


def preview_sheet(out: Path, design: str) -> Path:
    """Ảnh xem trước 5 tư thế của một nhân vật (trang Thiết lập)."""
    imgs = [draw(design, p) for p in POSES]
    h = 380
    imgs = [im.resize((max(1, int(im.width * h / im.height)), h), Image.LANCZOS) for im in imgs]
    W = sum(im.width for im in imgs) + 40 * (len(imgs) + 1)
    sheet = Image.new("RGB", (W, h + 80), (236, 238, 242))
    x = 40
    for im in imgs:
        sheet.paste(im, (x, 40), im)
        x += im.width + 40
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, "JPEG", quality=90)
    return out
