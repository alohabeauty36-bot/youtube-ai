"""Hình KHỚP NGHĨA lời đọc bằng OpenCLIP (MIT, github.com/mlfoundations/open_clip) — tuỳ chọn.

Kho Pixabay/Pexels trả tư liệu theo tag do người đăng gõ, nên "electric car charging" có thể ra ảnh ổ cắm điện trong nhà.
CLIP "nhìn" từng khung hình (1 khung/giây) và chấm mức khớp với mô tả cảnh tiếng Anh của Phòng Đạo diễn:
- chọn TƯ LIỆU khớp nhất trong các tư liệu cùng từ khoá (storyboard.pick_background);
- chọn ĐOẠN khớp nhất trong clip (footage.best_window).
Chạy CPU (ViT-B-32 ~ 30–60 ms/khung). Lần đầu tải model (~600 MB) từ Hugging Face. Vector ảnh lưu đệm theo file.
Chưa cài (python run.py --with-director-ai) hoặc tải model lỗi → app dùng điểm tag như trước.
"""
from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

_LOCK = threading.Lock()
_MODEL: dict = {}
_FAILED: dict[str, str] = {}


def available() -> bool:
    from . import _has

    return _has("open_clip") and _has("torch")


def _load(spec: str):
    name, _, pretrained = (spec or "ViT-B-32/laion2b_s34b_b79k").partition("/")
    with _LOCK:
        if spec in _MODEL:
            return _MODEL[spec]
        if spec in _FAILED:
            raise RuntimeError(_FAILED[spec])
        try:
            import open_clip
            import torch

            model, _, preprocess = open_clip.create_model_and_transforms(name, pretrained=pretrained or "laion2b_s34b_b79k")
            model.eval()
            tok = open_clip.get_tokenizer(name)
            _MODEL[spec] = (model, preprocess, tok, torch)
            return _MODEL[spec]
        except Exception as e:  # noqa: BLE001 — thiếu mạng / model → không thử lại trong phiên này
            _FAILED[spec] = f"Không tải được OpenCLIP {spec}: {e}"
            raise RuntimeError(_FAILED[spec]) from e


class Matcher:
    """Chấm điểm khớp nghĩa (cosine CLIP) giữa mô tả cảnh và khung hình tư liệu."""

    def __init__(self, spec: str, cache_dir: Path):
        self.spec = spec
        self.cache_dir = cache_dir
        self.model, self.preprocess, self.tok, self.torch = _load(spec)
        self._text: dict[str, np.ndarray] = {}
        self._img: dict[str, np.ndarray] = {}

    def text_vec(self, q: str) -> np.ndarray:
        if q not in self._text:
            with self.torch.no_grad():
                t = self.model.encode_text(self.tok([f"a photo of {q}", f"stock footage of {q}"]))
                t = t / t.norm(dim=-1, keepdim=True)
                v = t.mean(dim=0)
                self._text[q] = (v / v.norm()).cpu().numpy().astype(np.float32)
        return self._text[q]

    def frames_vec(self, path: Path, media_type: str) -> np.ndarray:
        """Vector mỗi giây của video (hoặc 1 vector cho ảnh); lưu đệm .npy theo file + model."""
        key = str(path)
        if key in self._img:
            return self._img[key]
        st = path.stat()
        h = hashlib.sha1(f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}|{self.spec}".encode()).hexdigest()[:20]
        cf = self.cache_dir / f"{h}.npy"
        if cf.exists():
            self._img[key] = np.load(cf)
            return self._img[key]
        from PIL import Image

        if media_type == "video":
            from .footage import decode

            frames = decode(path, fps=1.0, w=288, h=162, seconds=90)
            ims = [Image.fromarray(f[..., ::-1]) for f in frames]
        else:
            ims = [Image.open(path).convert("RGB")]
        if not ims:
            return np.zeros((0, 1), np.float32)
        with self.torch.no_grad():
            x = self.torch.stack([self.preprocess(im) for im in ims])
            v = self.model.encode_image(x)
            v = (v / v.norm(dim=-1, keepdim=True)).cpu().numpy().astype(np.float32)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        np.save(cf, v)
        self._img[key] = v
        return v

    def per_second(self, query: str, path: Path, media_type: str) -> list[float]:
        v = self.frames_vec(path, media_type)
        if not v.size:
            return []
        return [float(x) for x in v @ self.text_vec(query)]

    def score(self, query: str, path: Path, media_type: str) -> float:
        s = self.per_second(query, path, media_type)
        if not s:
            return 0.0
        top = sorted(s, reverse=True)[: max(1, len(s) // 3)]  # khớp ở 1/3 đoạn tốt nhất là đủ (cảnh chỉ dùng vài giây)
        return float(np.mean(top))


def matcher(settings, artifacts_dir: Path) -> tuple[Matcher | None, str | None]:
    """(Matcher, None) hoặc (None, lý do không dùng)."""
    mode = getattr(settings, "semantic_match", "auto")
    if mode == "tat":
        return None, "Tắt trong Thiết lập"
    if not available():
        return None, "Chưa cài OpenCLIP (python run.py --with-director-ai)"
    try:
        return Matcher(getattr(settings, "semantic_model", "") or "ViT-B-32/laion2b_s34b_b79k", artifacts_dir / "_clip_cache"), None
    except Exception as e:  # noqa: BLE001
        log.info("%s", e)
        return None, str(e)[:200]
