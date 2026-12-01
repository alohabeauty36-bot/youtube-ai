"""Chuyển cảnh LÓE SÁNG (light leak) — phần 2 kiểu video giải thích (chủ kênh 01/12/2026 17:46 "làm tiếp phần 2").

Một vệt sáng ấm (cam / hồng / vàng, lõi gần trắng) lướt ngang khung hình, sáng dần ở ~0,3 giây cuối cảnh trước và tắt dần ở
~0,5 giây đầu cảnh sau — đỉnh sáng rơi đúng điểm cắt nên che vết cắt như chuyển cảnh trong video mẫu. Vệt sáng được "nung"
thẳng vào từng clip cảnh (render_layered_clip), không đổi độ dài cảnh → khớp tuyệt đối với giọng đọc và phụ đề.

Không phải cắt cảnh nào cũng lóe (lóe nhiều sẽ rẻ tiền): vào/ra thẻ chia đoạn, vào màn kết, ngay sau cảnh mở đầu, xen một số
cảnh vào slide, và khoảng 1/5 các cắt cảnh còn lại; không bao giờ 2 lần cắt liền nhau cùng lóe.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from PIL import Image

from ...config import get_settings

LW, LH = 2880, 1080           # ảnh vệt sáng rộng hơn khung để lướt ngang không lộ mép
X0, SPEED = -760, 420          # vị trí đầu (px) và tốc độ lướt (px/giây)
OUT_D, IN_D = 0.3, 0.5         # giây sáng dần cuối cảnh trước / tắt dần đầu cảnh sau
VARIANTS = 4
MODES = ("auto", "bat", "tat")  # auto = chỉ video kiểu giải thích
EVERY = 5                       # cắt cảnh thường: khoảng 1/5 có lóe
ALWAYS_INTO = ("slide_section", "end_screen", "flag")

# bảng màu mỗi biến thể: (màu các đốm sáng), màu phủ nền
PALETTES = [
    ([(255, 150, 60), (255, 90, 120), (255, 215, 120)], (255, 190, 140)),   # cam – hồng
    ([(255, 120, 170), (190, 110, 255), (255, 200, 150)], (255, 170, 200)),  # hồng – tím
    ([(255, 205, 90), (255, 150, 50), (255, 245, 200)], (255, 215, 150)),    # vàng nắng
    ([(255, 110, 80), (255, 180, 90), (120, 200, 255)], (255, 185, 150)),    # đỏ cam – xanh nhạt
]


def mode(settings=None) -> str:
    v = getattr(settings or get_settings(), "light_leaks", "auto")
    return v if v in MODES else "auto"


def enabled_for(style: str, settings=None) -> bool:
    m = mode(settings)
    return m == "bat" or (m == "auto" and style == "giai_thich")


def leak_image(variant: int, out_dir: Path | None = None) -> Path:
    """Ảnh RGBA vệt sáng (tạo một lần, lưu trong artifacts/_leaks): các đốm sáng mờ lớn + vệt chéo, lõi gần trắng,
    phủ nhẹ một lớp màu ấm cả khung (đỉnh lóe làm sáng cả hình, che vết cắt)."""
    v = variant % VARIANTS
    d = out_dir or (get_settings().artifacts_dir / "_leaks")
    out = d / f"leak_{v}.png"
    if out.exists():
        return out
    rng = np.random.default_rng(100 + v)
    h, w = LH // 4, LW // 4  # tính ở độ phân giải thấp rồi phóng to (vệt sáng vốn rất mờ)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    colors, tint = PALETTES[v]
    inten = np.zeros((h, w), np.float32)
    rgb = np.zeros((h, w, 3), np.float32)
    for k in range(9):  # dải sáng đứng (như ánh sáng lọt qua mép phim), lệch nhẹ
        cx, cy = rng.uniform(0.15, 0.85) * w, rng.uniform(0.1, 0.9) * h
        sx, sy = rng.uniform(0.05, 0.14) * w, rng.uniform(0.7, 1.3) * h
        g = np.exp(-(((xx - cx) / sx) ** 2 + ((yy - cy) / sy) ** 2)) * rng.uniform(0.7, 1.3)
        inten += g
        rgb += g[..., None] * np.array(colors[k % len(colors)], np.float32)
    # vệt chéo (tia sáng) qua giữa
    diag = np.exp(-(((xx - w * 0.5) - (yy - h * 0.5) * 0.6) / (0.05 * w)) ** 2) * 0.8
    inten += diag
    rgb += diag[..., None] * np.array((255, 240, 220), np.float32)
    col = rgb / np.maximum(inten, 1e-3)[..., None]
    core = (0.45 * np.clip(inten - 1.6, 0, 1))[..., None]  # chỗ sáng nhất hơi ngả trắng
    col = col * (1 - core) + 255 * core
    alpha = 0.78 * (1 - np.exp(-1.1 * inten))
    tint_a = 0.16
    a = alpha + tint_a * (1 - alpha)
    col = (col * alpha[..., None] + np.array(tint, np.float32) * tint_a * (1 - alpha)[..., None]) / np.maximum(a, 1e-3)[..., None]
    img = np.dstack([np.clip(col, 0, 255), np.clip(a * 255, 0, 255)]).astype(np.uint8)
    d.mkdir(parents=True, exist_ok=True)
    Image.fromarray(img, "RGBA").resize((LW, LH), Image.BICUBIC).save(out, "PNG", compress_level=1)
    return out


def plan_cuts(kinds: list[str], durations: list[float], key: str = "") -> dict[int, int]:
    """Cắt cảnh nào lóe sáng: {i: biến thể} — i là cắt giữa cảnh i-1 và cảnh i. Chọn theo thứ tự ưu tiên:
    (1) vào thẻ chia đoạn / màn kết, ngay sau cảnh mở đầu; (2) ra khỏi thẻ chia đoạn, vào slide (một nửa);
    (3) khoảng 1/5 các cắt cảnh còn lại. Không bao giờ 2 lần cắt liền nhau cùng lóe; cảnh < 1,6 giây không lóe."""
    n = len(kinds)
    h = {i: int(hashlib.sha1(f"{key}:{i}".encode()).hexdigest()[:8], 16) for i in range(1, n)}
    ok = [i for i in range(1, n) if min(durations[i - 1], durations[i]) >= 1.6]
    tiers = [
        [i for i in ok if kinds[i] in ALWAYS_INTO or i == 1],
        [i for i in ok if kinds[i - 1] == "slide_section" or (kinds[i].startswith("slide_") and h[i] % 2 == 0)],
        [i for i in ok if h[i] % EVERY == 0],
    ]
    out: dict[int, int] = {}
    for tier in tiers:
        for i in tier:
            if i not in out and i - 1 not in out and i + 1 not in out:
                out[i] = h[i] % VARIANTS
    return dict(sorted(out.items()))


def leaks_for(idx: int, cuts: dict[int, int], durations: list[float], out_dir: Path | None = None) -> dict:
    """Vệt sáng của một cảnh: 'out' (sáng dần cuối cảnh, cắt idx+1 có lóe) và/hoặc 'in' (tắt dần đầu cảnh, cắt idx có lóe)."""
    res = {}
    dur = durations[idx]
    if idx + 1 in cuts:
        d_out = round(min(OUT_D, 0.3 * dur), 2)
        res["out"] = {"path": str(leak_image(cuts[idx + 1], out_dir)), "d": d_out, "x0": X0}
    if idx in cuts:
        d_prev = round(min(OUT_D, 0.3 * durations[idx - 1]), 2) if idx > 0 else 0.0
        res["in"] = {"path": str(leak_image(cuts[idx], out_dir)), "d": round(min(IN_D, 0.35 * dur), 2),
                     "x0": round(X0 + SPEED * d_prev, 1)}  # nối tiếp vị trí vệt sáng ở cảnh trước
    return res


def filters(leaks: dict, duration: float, base: str, first_input: int) -> tuple[str, str, list[str]]:
    """Chuỗi filter FFmpeg phủ vệt sáng lên [base]. Trả (filter, nhãn cuối, danh sách tham số input cần thêm)."""
    parts, inputs, last, k = [], [], base, first_input
    fps = get_settings().render_fps
    for side in ("out", "in"):
        lk = leaks.get(side)
        if not lk:
            continue
        inputs += ["-loop", "1", "-framerate", str(fps), "-i", lk["path"]]
        d = float(lk["d"])
        if side == "out":
            st = max(0.0, duration - d)
            ch = f"[{k}:v]format=rgba,fade=t=in:st={st:.3f}:d={d:.3f}:alpha=1"
            x = f"{lk['x0']}+{SPEED}*(t-{st:.3f})"
            en = f"gte(t,{st:.3f})"
        else:
            ch = f"[{k}:v]format=rgba,fade=t=out:st=0:d={d:.3f}:alpha=1"
            x = f"{lk['x0']}+{SPEED}*t"
            en = f"lte(t,{d:.3f})"
        lab = f"lk{side}"
        parts.append(f"{ch}[{lab}];[{last}][{lab}]overlay=x='{x}':y=0:format=auto:eof_action=repeat:enable='{en}'[{lab}o]")
        last = f"{lab}o"
        k += 1
    return ";".join(parts), last, inputs
