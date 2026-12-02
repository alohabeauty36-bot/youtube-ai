"""Ngữ pháp cảnh quay — các luật người dựng phim dùng để chuỗi hình "đọc" mượt:

- CỠ CẢNH: mỗi cảnh được gắn toàn (wide) / trung (medium) / cận (close) / chi tiết (detail) / flycam (aerial). Đầu mỗi đoạn
  văn mới ưu tiên cảnh toàn "thiết lập bối cảnh" (establishing shot), rồi đi dần vào trung, cận (Phòng Đạo diễn được dặn).
- CHUYỂN ĐỘNG MÁY cho ảnh tĩnh/tranh theo cỡ cảnh: toàn/flycam → lia chậm; cận/chi tiết → đẩy máy vào (push-in); trung →
  kéo ra hoặc lia. Hai cảnh liền nhau KHÔNG chuyển động ngược chiều (lia trái rồi lia phải, đẩy vào rồi kéo ra) — kiểu cắt
  này làm mắt bị "giật". Trong một đoạn văn giữ cùng hướng lia (liên tục hướng màn hình), sang đoạn mới mới đổi hướng.
- B-roll đứng gần như im (máy quay cố định, đo bằng footage.py) được đẩy máy chậm 6% để hình luôn "thở".
"""
from __future__ import annotations

import re

SHOTS = ("wide", "medium", "close", "detail", "aerial")
SHOT_VI = {"wide": "toàn", "medium": "trung", "close": "cận", "detail": "chi tiết", "aerial": "flycam"}
OPPOSITE = {"pan_left": "pan_right", "pan_right": "pan_left", "zoom_in": "zoom_out", "zoom_out": "zoom_in"}
STATIC_MOTION = 0.004  # chênh lệch khung trung bình dưới mức này = máy quay đứng im

_PAT = [
    ("aerial", r"aerial|drone|flycam|bird.?s eye|overhead|from above"),
    ("detail", r"\bdetail\b|macro|close.?up of|plug|port\b|cable|button|screen|indicator|gauge|keys?\b|coins?\b|cells?\b"),
    ("close", r"close.?up|closeup|\bclose\b|hands?\b|face|wheel|headlights?|steering|dashboard|nozzle|tablet|smartphone|phone"),
    ("wide", r"\bwide\b|landscape|skyline|highway|city|traffic|street|parking|factory|showroom|station|aerial|field|road|"
             r"building|intersection|panorama|forest|grid|turbines|solar"),
]


def shot_of(query: str | None, given: str | None = None) -> str:
    """Cỡ cảnh: lấy từ kế hoạch Phòng Đạo diễn nếu có, không thì suy từ từ khoá tìm tư liệu."""
    if given in SHOTS:
        return given
    q = (query or "").lower()
    for shot, pat in _PAT:
        if re.search(pat, q):
            return shot
    return "medium"


def plan_moves(rows: list[dict]) -> list[str]:
    """rows: [{"kind": video|image|graphic|drawn|..., "shot", "section_start", "static"}] → chuyển động máy mỗi cảnh.
    "none" = giữ chuyển động sẵn có của clip; "push" = đẩy máy chậm cho clip đứng im."""
    out: list[str] = []
    pan_dir = "pan_right"
    prev = None
    for r in rows:
        if r.get("section_start"):
            pan_dir = OPPOSITE[pan_dir]  # đoạn mới: đổi hướng lia (giữ liên tục trong một đoạn)
        kind = r.get("kind")
        if kind == "video":
            m = "push" if r.get("static") else "none"
        elif kind in ("image", "drawn", "graphic"):
            shot = r.get("shot") or "medium"
            if shot in ("wide", "aerial"):
                m = pan_dir
            elif shot in ("close", "detail"):
                m = "zoom_in"
            else:
                m = "zoom_out" if prev != "zoom_out" else pan_dir
            if prev and OPPOSITE.get(prev) == m:  # không cắt giữa hai chuyển động ngược chiều
                m = "zoom_in" if m.startswith("pan") else pan_dir
                if OPPOSITE.get(prev) == m:
                    m = prev
        else:
            m = "none"
        out.append(m)
        if m not in ("none", "push"):
            prev = m
        elif kind == "video":
            prev = None  # clip thật ở giữa "reset" chuyển động
    return out
