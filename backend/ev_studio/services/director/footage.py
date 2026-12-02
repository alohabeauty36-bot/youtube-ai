"""Chọn KHOẢNH KHẮC ĐẸP NHẤT trong clip B-roll — việc người dựng làm đầu tiên khi xem tư liệu ("logging footage").

Clip Pixabay/Pexels thường dài 10–60 giây, có khi gồm nhiều cảnh quay nối nhau, mở/đóng bằng fade đen, có đoạn rung hay
mờ nét. Trước đây app lấy đoạn theo công thức (offset = nửa clip…) nên có thể rơi đúng vết cắt giữa hai cảnh quay của clip
gốc (hình giật giữa cảnh), đoạn tối đen hoặc đoạn đứng im.

Ở đây mỗi clip được "xem" một lần (FFmpeg giải mã 8 khung/giây ở 192×108 — nhanh, chạy CPU):
- PySceneDetect ContentDetector (BSD-3) tìm các vết cắt bên trong clip → cửa sổ được chọn không bao giờ cắt ngang vết cắt.
- OpenCV đo từng khung: độ nét (phương sai Laplacian), độ sáng, độ tương phản, độ bão hoà, chuyển động (chênh lệch khung).
- Chấm điểm mọi cửa sổ dài bằng cảnh (bước 0,25 giây): nét + đủ sáng + chuyển động vừa phải (không đứng im, không rung
  giật) + tránh 0,4 giây đầu/cuối clip (thường là fade) + (tuỳ chọn) khớp nghĩa lời đọc theo CLIP (semantic.py).
- Dùng lại clip lần 2: chọn cửa sổ KHÔNG chồng lên đoạn đã dùng.
Kết quả phân tích lưu đệm theo file (artifacts/_footage_cache), video sau dùng lại clip không phải xem lại.
"""
from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

FPS = 8.0
W, H = 192, 108
MAX_SECONDS = 120  # chỉ xem 2 phút đầu của clip rất dài
EDGE = 0.4  # giây đầu/cuối clip hay có fade
STEP = 0.25
VERSION = 2


def _key(path: Path) -> str:
    st = path.stat()
    return hashlib.sha1(f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}|{VERSION}".encode()).hexdigest()[:20]


def decode(path: Path, fps: float = FPS, w: int = W, h: int = H, seconds: float = MAX_SECONDS) -> np.ndarray:
    """Khung hình BGR nhỏ (n, h, w, 3) uint8 — giải mã bằng FFmpeg, không cần backend video của OpenCV."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-t", f"{seconds}", "-i", str(path), "-an", "-vf",
                        f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
                        "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, timeout=600)
    buf = np.frombuffer(r.stdout, np.uint8)
    n = buf.size // (w * h * 3)
    return buf[: n * w * h * 3].reshape(n, h, w, 3) if n else np.zeros((0, h, w, 3), np.uint8)


def _gray(f: np.ndarray) -> np.ndarray:
    return (0.114 * f[..., 0] + 0.587 * f[..., 1] + 0.299 * f[..., 2]).astype(np.float32) / 255.0


def frame_metrics(frames: np.ndarray) -> dict[str, list[float]]:
    """Độ nét, sáng, tương phản, bão hoà, chuyển động cho từng khung (0..1, đã chuẩn hoá thô)."""
    try:
        import cv2
    except Exception:  # noqa: BLE001 — không có OpenCV: tính bằng numpy
        cv2 = None
    sharp, luma, contrast, sat, motion = [], [], [], [], []
    prev = None
    for f in frames:
        g = _gray(f)
        if cv2 is not None:
            lap = cv2.Laplacian(g, cv2.CV_32F)
            hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV)
            s = float(hsv[..., 1].mean()) / 255.0
        else:
            lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
            mx, mn = f.max(axis=2).astype(np.float32), f.min(axis=2).astype(np.float32)
            s = float(((mx - mn) / np.maximum(mx, 1)).mean())
        sharp.append(min(1.0, float(lap.var()) * 40))
        luma.append(float(g.mean()))
        contrast.append(float(g.std()))
        sat.append(s)
        motion.append(float(np.abs(g - prev).mean()) if prev is not None else 0.0)
        prev = g
    if len(motion) > 1:
        motion[0] = motion[1]
    return {"sharp": sharp, "luma": luma, "contrast": contrast, "sat": sat, "motion": motion}


def detect_cuts(frames: np.ndarray, fps: float = FPS) -> list[float]:
    """Vết cắt bên trong clip (giây) bằng PySceneDetect ContentDetector; không có thư viện → so sánh histogram HSV thô."""
    try:
        import scenedetect
        from scenedetect import ContentDetector

        det = ContentDetector(threshold=27.0, min_scene_len=max(2, int(fps * 0.5)))
        new_api = tuple(int(x) for x in scenedetect.__version__.split(".")[:2]) >= (0, 7)
        cuts = []
        for n, f in enumerate(frames):
            if new_api:
                from scenedetect import FrameTimecode

                cuts += det.process_frame(FrameTimecode(n, fps), f)
            else:
                cuts += det.process_frame(n, f)
        out = []
        for c in cuts:
            n = getattr(c, "frame_num", None)
            n = c.get_frames() if n is None and hasattr(c, "get_frames") else (n if n is not None else int(c))
            out.append(round(n / fps, 3))
        return sorted(set(out))
    except Exception as e:  # noqa: BLE001
        log.debug("PySceneDetect không dùng được (%s) → dò vết cắt bằng histogram", e)
    out, prev = [], None
    for n, f in enumerate(frames):
        h = np.histogram(f.reshape(-1, 3).mean(axis=1), bins=32, range=(0, 255))[0].astype(np.float32)
        h /= max(1.0, h.sum())
        if prev is not None and float(np.abs(h - prev).sum()) > 0.9:
            out.append(round(n / fps, 3))
        prev = h
    return out


def analyze(path: Path, cache_dir: Path | None = None) -> dict | None:
    """Phân tích một clip (có lưu đệm). None nếu không đọc được."""
    path = Path(path)
    if not path.exists():
        return None
    cf = None
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cf = cache_dir / f"{_key(path)}.json"
        if cf.exists():
            try:
                return json.loads(cf.read_text(encoding="utf-8"))
            except ValueError:
                pass
    try:
        frames = decode(path)
    except Exception as e:  # noqa: BLE001
        log.info("Không giải mã được %s để chọn khoảnh khắc: %s", path.name, e)
        return None
    if len(frames) < 4:
        return None
    m = frame_metrics(frames)
    res = {"fps": FPS, "n": len(frames), "duration": round(len(frames) / FPS, 3), "cuts": detect_cuts(frames),
           **{k: [round(x, 4) for x in v] for k, v in m.items()}}
    if cf is not None:
        cf.write_text(json.dumps(res), encoding="utf-8")
    return res


def _motion_pref(m: float) -> float:
    """Chuyển động vừa phải là đẹp nhất: đứng im hơi kém, rung/lia gắt rất kém."""
    if m < 0.004:
        return 0.55
    if m < 0.05:
        return 1.0
    if m < 0.09:
        return 0.7
    return 0.25


def _exposure(lum: float) -> float:
    if lum < 0.08 or lum > 0.93:
        return 0.0
    if lum < 0.18:
        return (lum - 0.08) / 0.10
    if lum > 0.82:
        return (0.93 - lum) / 0.11
    return 1.0


def window_scores(a: dict, need: float, sem: list[float] | None = None) -> list[tuple[float, float]]:
    """[(offset, điểm 0..1)] cho mọi cửa sổ dài `need` giây. Cửa sổ chứa vết cắt bị phạt nặng."""
    fps, n = a["fps"], a["n"]
    dur = a["duration"]
    w = max(1, int(round(need * fps)))
    if n <= w:
        return [(0.0, 0.3)]
    sharp, luma, motion, con = (np.asarray(a[k], np.float32) for k in ("sharp", "luma", "motion", "contrast"))
    cs = {k: np.concatenate([[0.0], np.cumsum(v)]) for k, v in (("s", sharp), ("c", con))}
    expo = np.asarray([_exposure(x) for x in luma], np.float32)
    mpref = np.asarray([_motion_pref(x) for x in motion], np.float32)
    ce, cm = np.concatenate([[0.0], np.cumsum(expo)]), np.concatenate([[0.0], np.cumsum(mpref)])
    out = []
    t = 0.0
    while t + need <= dur + 1e-6:
        i = int(round(t * fps))
        j = min(n, i + w)
        if j - i < 1:
            break
        k = j - i
        sc = (0.32 * min(1.0, (cs["s"][j] - cs["s"][i]) / k * 1.6) + 0.28 * (ce[j] - ce[i]) / k
              + 0.25 * (cm[j] - cm[i]) / k + 0.15 * min(1.0, (cs["c"][j] - cs["c"][i]) / k * 4))
        if expo[i:j].min() == 0:  # có khung đen / cháy sáng (fade) trong cửa sổ
            sc *= 0.5
        if any(t + 0.05 < c < t + need - 0.05 for c in a.get("cuts") or []):
            sc *= 0.2  # cắt ngang một vết cắt của clip gốc → hình giật giữa cảnh
        if t < EDGE or t + need > dur - EDGE:
            sc *= 0.85
        if sem:  # khớp nghĩa lời đọc (CLIP, mỗi giây một điểm): trung bình các giây cửa sổ phủ
            lo, hi = int(t), min(len(sem), int(np.ceil(t + need - 1e-6)))
            if hi > lo:
                sc = 0.6 * sc + 0.4 * max(0.0, min(1.0, (float(np.mean(sem[lo:hi])) - 0.15) / 0.2))
        out.append((round(t, 2), float(sc)))
        t += STEP
    return out or [(0.0, 0.3)]


def best_window(a: dict | None, need: float, used: list[tuple[float, float]] | None = None,
                sem: list[float] | None = None) -> tuple[float, float] | None:
    """(offset, điểm) của đoạn đẹp nhất dài `need` giây, không chồng quá 30% lên đoạn đã dùng. None nếu chưa phân tích."""
    if not a:
        return None
    used = used or []
    cands = window_scores(a, need, sem)

    def overlap(t):
        return max((max(0.0, min(t + need, u1) - max(t, u0)) / need for u0, u1 in used), default=0.0)

    free = [(t, s) for t, s in cands if overlap(t) <= 0.3]
    pool = free or sorted(cands, key=lambda x: overlap(x[0]))[: max(1, len(cands) // 4)]
    return max(pool, key=lambda x: x[1])


def window_stats(a: dict | None, offset: float, need: float) -> dict | None:
    """Độ sáng / tương phản / bão hoà trung bình của đoạn sẽ lên hình — để chỉnh màu đồng bộ (grade.py)."""
    if not a:
        return None
    i = int(offset * a["fps"])
    j = max(i + 1, min(a["n"], int((offset + need) * a["fps"])))
    pick = {k: float(np.mean(a[k][i:j])) if a[k][i:j] else None for k in ("luma", "contrast", "sat", "motion")}
    return pick if pick["luma"] is not None else None


def image_stats(path: Path) -> dict | None:
    """Như window_stats cho ảnh tĩnh."""
    try:
        from PIL import Image

        with Image.open(path) as im:
            f = np.asarray(im.convert("RGB").resize((W, H)))[..., ::-1]
        m = frame_metrics(f[None, ...])
        return {"luma": m["luma"][0], "contrast": m["contrast"][0], "sat": m["sat"][0], "motion": 0.0}
    except Exception:  # noqa: BLE001
        return None
