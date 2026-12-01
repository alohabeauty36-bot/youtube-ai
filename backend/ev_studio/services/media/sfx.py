"""HIỆU ỨNG ÂM THANH khớp hình (chủ kênh 02/12/2026 "làm tiếp") — như các kênh video giải thích: tiếng "vút" khi lóe sáng
chuyển cảnh, "bóp" khi icon bật lên, "tích" khi số đếm, "bùm" trầm khi vào thẻ chia đoạn, "boing" khi linh vật trồi lên,
"tách" + chuông ở nút Đăng ký màn kết.

Mọi âm thanh TỔNG HỢP bằng code (numpy, sóng sin + nhiễu lọc) → không có bản quyền, không cần tải file. Các tiếng được đặt
đúng thời điểm trên một rãnh âm thanh dài bằng video (sfx.wav, 48 kHz stereo) rồi trộn nhỏ dưới giọng đọc ở bước compose.
"""
from __future__ import annotations

import wave
from functools import lru_cache
from pathlib import Path

import numpy as np

from ...config import get_settings

SR = 48000
MODES = ("auto", "bat", "tat")  # auto = chỉ video kiểu giải thích


def mode(settings=None) -> str:
    v = getattr(settings or get_settings(), "sound_effects", "auto")
    return v if v in MODES else "auto"


def enabled_for(style: str, settings=None) -> bool:
    m = mode(settings)
    return m == "bat" or (m == "auto" and style == "giai_thich")


# ------------------------------------------------------------------ tổng hợp âm thanh (mono float32, -1..1)

def _t(d: float) -> np.ndarray:
    return np.arange(int(d * SR), dtype=np.float32) / SR


def _lowpass(x: np.ndarray, cutoff: np.ndarray | float) -> np.ndarray:
    """Lọc thông thấp một cực, tần số cắt thay đổi theo thời gian (vòng lặp ngắn, âm thanh < 1,5 giây)."""
    c = np.broadcast_to(np.asarray(cutoff, dtype=np.float32), x.shape)
    a = 1 - np.exp(-2 * np.pi * c / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc += a[i] * (x[i] - acc)
        y[i] = acc
    return y


def _norm(x: np.ndarray, peak: float = 0.9) -> np.ndarray:
    m = float(np.max(np.abs(x))) or 1.0
    return (x / m * peak).astype(np.float32)


@lru_cache(maxsize=None)
def sound(name: str) -> np.ndarray:
    rng = np.random.default_rng(sum(map(ord, name)))  # cố định giữa các lần chạy
    if name == "whoosh":  # nhiễu qua lọc quét lên rồi xuống, to dần rồi nhỏ dần
        d = 0.75
        t = _t(d)
        p = t / d
        env = np.sin(np.pi * p) ** 2
        noise = rng.standard_normal(len(t)).astype(np.float32)
        cut = 300 + 5200 * np.sin(np.pi * p) ** 1.5
        x = _lowpass(noise, cut) - 0.6 * _lowpass(noise, 120)
        return _norm(x * env, 0.8)
    if name == "pop":  # bong bóng: sin hạ cao độ nhanh + tiếng tách nhỏ
        t = _t(0.14)
        f = 700 * np.exp(-t * 22) + 220
        x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 32)
        x[:60] += rng.standard_normal(60).astype(np.float32) * np.linspace(0.5, 0, 60)
        return _norm(x, 0.85)
    if name == "tick":
        t = _t(0.035)
        return _norm(np.sin(2 * np.pi * 2300 * t) * np.exp(-t * 160), 0.6)
    if name == "hit":  # "bùm" trầm: sin 55 Hz hạ dần + nhiễu lọc thấp
        t = _t(1.1)
        f = 90 * np.exp(-t * 6) + 45
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 4.0)
        thump = _lowpass(rng.standard_normal(len(t)).astype(np.float32), 400) * np.exp(-t * 18) * 3
        return _norm(body + thump, 0.95)
    if name == "boing":  # lò xo: cao độ lên xuống + rung
        t = _t(0.42)
        f = 260 + 180 * np.sin(2 * np.pi * 2.2 * t) * np.exp(-t * 3) + 120 * t
        vib = 1 + 0.04 * np.sin(2 * np.pi * 28 * t)
        x = np.sin(2 * np.pi * np.cumsum(f * vib) / SR) * np.exp(-t * 7)
        return _norm(x, 0.7)
    if name == "click":
        t = _t(0.05)
        n = rng.standard_normal(len(t)).astype(np.float32)
        return _norm((n - _lowpass(n, 2500)) * np.exp(-t * 120), 0.7)
    if name == "ding":  # chuông: các họa âm không chẵn, tắt dần
        t = _t(1.3)
        x = sum(a * np.sin(2 * np.pi * 1320 * r * t) * np.exp(-t * k)
                for a, r, k in ((1.0, 1.0, 3.2), (0.5, 2.76, 5.0), (0.25, 5.4, 8.0), (0.15, 8.93, 11.0)))
        return _norm(x * (1 - np.exp(-t * 900)), 0.6)
    raise KeyError(name)


VOLUME = {"whoosh": 0.55, "pop": 0.42, "tick": 0.22, "hit": 0.6, "boing": 0.35, "click": 0.4, "ding": 0.35}


# ------------------------------------------------------------------ sự kiện theo cảnh

def events(scenes: list, cuts: dict[int, int], durations: list[float]) -> list[tuple[float, str]]:
    """Danh sách (giây, tên âm) theo hình: lóe sáng ở điểm cắt, slide / số liệu / linh vật / màn kết theo lớp hiệu ứng."""
    from .motion_text import load_layers

    ev: list[tuple[float, str]] = []
    starts = [sc.start_seconds for sc in scenes]
    for i in cuts:  # đỉnh tiếng "vút" rơi đúng điểm cắt (âm dài 0,75 giây, đỉnh ở giữa)
        if 0 < i < len(starts):
            ev.append((starts[i] - 0.38, "whoosh"))
    for sc in scenes:
        t0, kind, pl = sc.start_seconds, sc.visual_type, sc.payload or {}
        layers = load_layers(Path(pl["overlay"])) if pl.get("overlay") else None
        if kind == "slide_section":
            ev.append((t0 + 0.05, "hit"))
        elif kind in ("slide_icons", "slide_compare", "end_screen"):
            for ly in layers or []:
                if ly.get("anim") == "pop":
                    ev.append((t0 + float(ly.get("delay") or 0) + 0.05, "pop"))
        elif kind == "slide_bullets":
            for ly in layers or []:
                if ly.get("anim") == "rise" and float(ly.get("delay") or 0) > 0.2:
                    ev.append((t0 + float(ly["delay"]) + 0.05, "click"))
        if kind in ("slide_stat", "stat"):
            for ly in layers or []:
                if ly.get("anim") == "count":
                    d0 = float(ly.get("delay") or 0)
                    ev += [(t0 + d0 + k * 0.07, "tick") for k in range(11)]
        if kind == "end_screen":
            ev += [(t0 + 0.85, "click"), (t0 + 1.32, "ding")]
        if (pl.get("bg") or {}).get("mascot"):
            ev.append((t0 + 0.12, "boing"))
    return sorted((max(0.0, t), n) for t, n in ev)


def build_track(ev: list[tuple[float, str]], total: float, out: Path, gain_db: float = -8.0) -> Path:
    """Rãnh hiệu ứng dài bằng video: đặt từng âm tại thời điểm của nó (stereo; tiếng "vút" lướt trái → phải)."""
    n = int((total + 1.5) * SR)
    track = np.zeros((n, 2), np.float32)
    g = 10 ** (gain_db / 20)
    for t, name in ev:
        x = sound(name) * VOLUME.get(name, 0.4) * g
        i = int(t * SR)
        if i >= n:
            continue
        x = x[: n - i]
        if name == "whoosh":
            pan = np.linspace(0, 1, len(x), dtype=np.float32)
            track[i:i + len(x), 0] += x * np.cos(pan * np.pi / 2) * 1.2
            track[i:i + len(x), 1] += x * np.sin(pan * np.pi / 2) * 1.2
        else:
            track[i:i + len(x)] += x[:, None]
    track = np.clip(track, -0.98, 0.98)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((track * 32767).astype("<i2").tobytes())
    return out
