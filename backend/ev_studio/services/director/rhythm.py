"""Nhịp dựng: đặt điểm cắt cảnh như người dựng thật.

1. CẮT TRƯỚC CÂU (pre-lap): hình đổi ~0,12 giây TRƯỚC khi câu mới bắt đầu, trong khoảng lặng giữa hai câu — mắt người xem
   nhận cảnh mới đúng lúc tai nghe ý mới. Cắt đúng/sau âm đầu tiên của câu tạo cảm giác hình "chậm" hơn tiếng.
2. CẮT THEO NHỊP NHẠC: có nhạc nền thì điểm cắt nằm trong khoảng lặng được kéo về PHÁCH nhạc gần nhất (±0,3 giây) — dựng
   "on the beat" làm video có nhịp mà người xem cảm được dù không để ý.
Không bao giờ phá luật độ dài cảnh (3–9 giây; 45 giây đầu ≤ 5 giây).

Dò nhịp: librosa (ISC) nếu đã cài; không thì bộ dò numpy (spectral flux → tempo bằng tự tương quan → lưới phách khớp pha).
"""
from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

PRE = 0.12        # giây cắt trước câu
SNAP = 0.30       # kéo về phách trong phạm vi ±SNAP
MIN_PAUSE = 0.18  # khoảng lặng tối thiểu để dời điểm cắt
SR = 22050
HOP = 512


def _load_mono(path: Path, seconds: float = 240) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-t", f"{seconds}", "-i", str(path), "-ac", "1", "-ar", str(SR),
                        "-f", "f32le", "-"], capture_output=True, timeout=300)
    return np.frombuffer(r.stdout, np.float32)


def onset_envelope(y: np.ndarray) -> np.ndarray:
    n_fft = 2048
    if y.size < n_fft * 2:
        return np.zeros(0, np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::HOP]
    spec = np.log1p(10 * np.abs(np.fft.rfft(frames * np.hanning(n_fft), axis=1)))
    flux = np.maximum(0, np.diff(spec, axis=0)).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    flux -= np.convolve(flux, np.ones(16) / 16, mode="same")  # bỏ nền chậm
    return np.maximum(flux, 0).astype(np.float32)


def numpy_beats(y: np.ndarray) -> list[float]:
    env = onset_envelope(y)
    if env.size < 64 or env.max() <= 0:
        return []
    fr = SR / HOP
    ac = np.correlate(env, env, mode="full")[env.size - 1:]
    lags = np.arange(ac.size)
    lo, hi = int(fr * 60 / 200), min(ac.size - 1, int(fr * 60 / 60))
    if hi <= lo:
        return []
    bpm = 60 * fr / np.maximum(lags[lo:hi], 1)
    weight = np.exp(-0.5 * (np.log2(bpm / 120.0) / 0.9) ** 2)  # ưu tiên quanh 120 BPM
    period = lo + int(np.argmax(ac[lo:hi] * weight))
    phase = max(range(period), key=lambda p: env[p::period].sum())
    beats = []
    for c in range(phase, env.size, period):  # chỉnh từng phách về đỉnh gần nhất (±10% chu kỳ)
        a, b = max(0, c - period // 10), min(env.size, c + period // 10 + 1)
        beats.append((a + int(np.argmax(env[a:b]))) / fr)
    return [round(b, 3) for b in beats]


def beats(path: Path, cache_dir: Path | None = None) -> list[float]:
    """Thời điểm các phách (giây) trong file nhạc; lưu đệm theo file."""
    path = Path(path)
    cf = None
    if cache_dir is not None:
        st = path.stat()
        cache_dir.mkdir(parents=True, exist_ok=True)
        cf = cache_dir / (hashlib.sha1(f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:20] + ".json")
        if cf.exists():
            try:
                return json.loads(cf.read_text(encoding="utf-8"))
            except ValueError:
                pass
    out: list[float] = []
    try:
        import librosa

        y, sr = librosa.load(str(path), sr=SR, mono=True, duration=240)
        _, bt = librosa.beat.beat_track(y=y, sr=sr, units="time")
        out = [round(float(b), 3) for b in np.atleast_1d(bt)]
    except Exception as e:  # noqa: BLE001 — không có librosa / lỗi → bộ dò numpy
        log.debug("librosa không dùng được (%s) → dò nhịp numpy", e)
    if not out:
        try:
            out = numpy_beats(_load_mono(path))
        except Exception as e:  # noqa: BLE001
            log.info("Không dò được nhịp nhạc %s: %s", path.name, e)
            out = []
    if cf is not None:
        cf.write_text(json.dumps(out), encoding="utf-8")
    return out


def timeline_beats(music_beats: list[float], music_len: float, total: float) -> np.ndarray:
    """Nhạc nền được lặp lại từ giây 0 (renderer.compose) → phách trên trục thời gian video."""
    if not music_beats or music_len <= 0:
        return np.zeros(0)
    one = np.asarray([b for b in music_beats if b < music_len])
    k = int(total // music_len) + 1
    return np.concatenate([one + i * music_len for i in range(k)])


def refine_cuts(scenes: list, segs: list[dict], limits, *, beat_times: np.ndarray | None = None,
                min_s: float = 3.0) -> dict:
    """Dời điểm cắt giữa các cảnh (SceneSpec: start, end, segment_keys) — sửa tại chỗ. limits(t) → (target, max, split).
    Trả thống kê {"prelap": n, "on_beat": n}."""
    seg_by_key = {s["segment_key"]: s for s in segs}
    stats = {"prelap": 0, "on_beat": 0}
    bt = beat_times if beat_times is not None else np.zeros(0)
    for i in range(len(scenes) - 1):
        a, b = scenes[i], scenes[i + 1]
        t = a.end
        last = seg_by_key.get(a.segment_keys[-1]) if a.segment_keys else None
        first = seg_by_key.get(b.segment_keys[0]) if b.segment_keys else None
        same_seg = bool(a.segment_keys and b.segment_keys and a.segment_keys[-1] == b.segment_keys[0])
        if same_seg or last is None or first is None:  # cảnh tách giữa một câu dài: chỉ kéo về phách gần
            lo, hi, want = t - SNAP, t + SNAP, t
        else:
            lo, hi = last["end"] + 0.04, first["start"]
            if hi - lo < MIN_PAUSE:
                continue
            want = max(lo, hi - PRE)
        new, kind = want, "prelap"
        if bt.size:
            near = bt[(bt >= lo) & (bt <= hi)]
            if near.size:
                new, kind = float(near[np.argmin(np.abs(near - want))]), "on_beat"
        if abs(new - t) < 0.02:
            continue
        da, db = new - a.start, b.end - new

        def ok(d_new, d_old, mx):  # không dưới 3 giây; không vượt trần (trừ khi cảnh vốn đã dài hơn và nay ngắn lại)
            return d_new >= min_s - 1e-6 and (d_new <= mx + 1e-6 or d_new <= d_old + 1e-6)

        if not (ok(da, a.end - a.start, limits(a.start)[1]) and ok(db, b.end - b.start, limits(new)[1])):
            continue
        a.end = b.start = round(new, 3)
        stats[kind] += 1
    return stats
