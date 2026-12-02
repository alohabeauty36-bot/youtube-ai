"""Chỉnh màu như phòng hậu kỳ: (1) đồng bộ độ sáng / bão hoà giữa các clip từ nhiều nguồn, (2) phủ một "look" chung bằng
LUT 3D để cả video có một tông màu thống nhất (thứ phân biệt video "dựng" với video "ghép").

LUT .cube được app TỰ SINH bằng numpy (không dùng LUT tải về → không lo bản quyền). Muốn dùng LUT riêng (nhiều gói LUT
miễn phí trên mạng), chép file .cube vào media_library/luts/ rồi ghi tên file ở Thiết lập → Đạo diễn dựng phim.
Chỉ áp cho nền tư liệu (video/ảnh/tranh) — chữ, slide, logo giữ đúng màu thương hiệu.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

LOOKS = ("dien_anh", "am_ap", "lanh_cong_nghe", "tin_tuc", "tu_nhien", "tat")
LOOK_LABELS = {
    "dien_anh": "Điện ảnh (bóng đổ xanh ngọc, da/ánh sáng cam ấm, tương phản chữ S)",
    "am_ap": "Phim tài liệu ấm (nắng vàng, đen hơi nâng, mềm)",
    "lanh_cong_nghe": "Công nghệ lạnh (xanh lạnh, tương phản cao, sạch)",
    "tin_tuc": "Tin tức trung tính (rõ, tươi vừa phải)",
    "tu_nhien": "Tự nhiên (chỉ đồng bộ sáng/màu giữa các clip, không phủ look)",
    "tat": "Tắt chỉnh màu (như trước)",
}
SIZE = 33


def _smooth(x: np.ndarray, k: float) -> np.ndarray:
    s = x * x * (3 - 2 * x)
    return x + (s - x) * k


def transform(rgb: np.ndarray, look: str) -> np.ndarray:
    """rgb (..., 3) trong 0..1 → rgb sau look."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    out = rgb.copy()
    if look == "dien_anh":
        ws, wh = (1 - lum) ** 2, lum ** 2
        out[..., 0] += -0.045 * ws + 0.05 * wh
        out[..., 1] += 0.01 * ws + 0.012 * wh
        out[..., 2] += 0.05 * ws - 0.05 * wh
        out = _smooth(np.clip(out, 0, 1), 0.35)
        sat = 0.94
    elif look == "am_ap":
        out[..., 0] *= 1.045
        out[..., 2] *= 0.93
        out = 0.035 + out * 0.955  # đen hơi nâng kiểu phim
        out = _smooth(np.clip(out, 0, 1), 0.15)
        sat = 1.02
    elif look == "lanh_cong_nghe":
        out[..., 0] *= 0.95
        out[..., 2] *= 1.05
        out = _smooth(np.clip(out, 0, 1), 0.45)
        sat = 0.97
    elif look == "tin_tuc":
        out = _smooth(out, 0.25)
        sat = 1.08
    else:
        return np.clip(out, 0, 1)
    lum2 = 0.2126 * out[..., 0] + 0.7152 * out[..., 1] + 0.0722 * out[..., 2]
    out = lum2[..., None] + (out - lum2[..., None]) * sat
    return np.clip(out, 0, 1)


def make_lut(look: str, strength: float, out: Path) -> Path:
    """Ghi LUT 3D .cube (33³). strength 0..1 trộn với LUT gốc (0 = không đổi)."""
    if out.exists():
        return out
    ax = np.linspace(0, 1, SIZE, dtype=np.float32)
    b, g, r = np.meshgrid(ax, ax, ax, indexing="ij")  # thứ tự .cube: R chạy nhanh nhất
    ident = np.stack([r, g, b], axis=-1)
    res = ident + (transform(ident, look) - ident) * max(0.0, min(1.0, strength))
    lines = [f'TITLE "EV Studio {look} {strength:.2f}"', f"LUT_3D_SIZE {SIZE}", "DOMAIN_MIN 0 0 0", "DOMAIN_MAX 1 1 1"]
    lines += [f"{x:.5f} {y:.5f} {z:.5f}" for x, y, z in res.reshape(-1, 3)]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="ascii")
    tmp.replace(out)
    return out


def lut_for(settings, artifacts_dir: Path, library_dir: Path | None = None) -> Path | None:
    """LUT của video theo Thiết lập: file riêng của chủ kênh (media_library/luts/<tên>) hoặc LUT tự sinh theo look."""
    own = (getattr(settings, "color_lut_file", "") or "").strip()
    if own and library_dir is not None:
        p = Path(own) if Path(own).is_absolute() else library_dir / "luts" / own
        if p.exists() and p.suffix.lower() == ".cube":
            return p
    look = getattr(settings, "color_look", "dien_anh")
    if look not in LOOKS or look in ("tu_nhien", "tat"):
        return None
    st = float(getattr(settings, "color_look_strength", 0.6))
    return make_lut(look, st, artifacts_dir / "_luts" / f"{look}_{int(round(st * 100)):03d}.cube")


def unify(stats: dict | None) -> str:
    """eq= đưa clip về độ sáng / bão hoà chung (clip tối được nâng, clip nhạt được tươi lại) — sửa nhẹ, có giới hạn."""
    if not stats or stats.get("luma") is None:
        return "eq=saturation=1.04:contrast=1.03"
    lum, con, sat = stats["luma"], stats.get("contrast") or 0.2, stats.get("sat") or 0.35
    br = max(-0.07, min(0.07, (0.45 - lum) * 0.45))
    ct = max(0.96, min(1.12, 1.0 + (0.21 - con) * 0.8))
    sa = max(0.88, min(1.22, 1.0 + (0.36 - sat) * 0.9))
    return f"eq=brightness={br:.3f}:contrast={ct:.3f}:saturation={sa:.3f}"


def chain(stats: dict | None, lut: Path | None, *, vignette: bool, grain: bool, esc) -> str:
    """Chuỗi filter FFmpeg (không có dấu phẩy đầu) cho nền tư liệu. esc = hàm escape đường dẫn của renderer."""
    parts = [unify(stats)]
    if lut is not None:
        parts.append(f"lut3d=file='{esc(lut)}':interp=tetrahedral")
    if vignette:
        parts.append("vignette=angle=0.38:mode=forward")
    if grain:
        parts.append("noise=alls=5:allf=t")
    return ",".join(parts)
