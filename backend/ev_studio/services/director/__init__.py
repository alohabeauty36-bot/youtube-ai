"""Bộ công cụ ĐẠO DIỄN DỰNG PHIM (02/12/2026) — các thư viện mã nguồn mở miễn phí giúp video dựng như người làm phim thật.

| Việc của đạo diễn / dựng phim                 | Công cụ (repo, giấy phép)                                   | Module      |
|-----------------------------------------------|-------------------------------------------------------------|-------------|
| Chọn KHOẢNH KHẮC ĐẸP NHẤT trong mỗi clip B-roll | PySceneDetect (BSD-3) + OpenCV (Apache-2) + FFmpeg         | footage.py  |
| Hình KHỚP NGHĨA lời đọc (không chỉ khớp tag)  | OpenCLIP (MIT) — tuỳ chọn, cài bằng --with-director-ai      | semantic.py |
| Ngữ pháp cảnh quay: cỡ cảnh, hướng máy        | luật dựng phim (không cần thư viện)                         | grammar.py  |
| Cắt theo NHỊP NHẠC + cắt trước câu (pre-lap)  | librosa (ISC) nếu có, không thì bộ dò nhịp numpy            | rhythm.py   |
| Chỉnh màu đồng bộ + "look" điện ảnh (LUT 3D)  | FFmpeg lut3d + LUT .cube tự sinh (không bản quyền)          | grade.py    |
| Làm đẹp giọng đọc + chuẩn âm lượng YouTube    | FFmpeg (EQ, de-esser, compressor, loudnorm EBU R128 2 lượt) | audio.py    |
| Phụ đề khớp TỪNG TỪ theo giọng đọc            | stable-ts (MIT) + faster-whisper (MIT) — tuỳ chọn           | align.py    |
| Giao timeline cho người dựng sửa tay          | OpenTimelineIO (Apache-2) → DaVinci Resolve / Kdenlive      | timeline.py |

Mọi công cụ đều có đường lùi: thiếu thư viện / thiếu model / lỗi → app dựng như trước, ghi lý do vào báo cáo đạo diễn
(render_v<N>/director_report.json), không bao giờ chặn video.
"""
from __future__ import annotations

import importlib.util


def _has(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


TOOLS = [
    # (khoá, tên hiển thị, module python, nhóm cài)
    ("scenedetect", "PySceneDetect — tìm điểm cắt trong clip tư liệu", "scenedetect", "core"),
    ("opencv", "OpenCV — đo độ nét, sáng, chuyển động từng khung", "cv2", "core"),
    ("otio", "OpenTimelineIO — xuất timeline cho DaVinci Resolve", "opentimelineio", "core"),
    ("librosa", "librosa — dò nhịp nhạc (không có thì dùng bộ dò numpy)", "librosa", "director-ai"),
    ("open_clip", "OpenCLIP — chấm điểm hình khớp nghĩa lời đọc", "open_clip", "director-ai"),
    ("stable_ts", "stable-ts — căn phụ đề theo từng từ", "stable_whisper", "director-ai"),
    ("faster_whisper", "faster-whisper — model nhận giọng cho stable-ts", "faster_whisper", "director-ai"),
]


def status() -> dict:
    """Công cụ nào đã cài (cho trang Thiết lập → Đạo diễn dựng phim → Kiểm tra)."""
    tools = [{"key": k, "label": lbl, "installed": _has(mod), "group": grp} for k, lbl, mod, grp in TOOLS]
    missing_ai = [t["key"] for t in tools if t["group"] == "director-ai" and not t["installed"] and t["key"] != "librosa"]
    return {"tools": tools, "core_ok": all(t["installed"] for t in tools if t["group"] == "core"),
            "ai_ok": not missing_ai,
            "hint": None if not missing_ai else
            "Cài phần AI của bộ đạo diễn (chấm hình khớp nghĩa + phụ đề từng từ): Windows bấm đúp start-dao-dien-ai.bat, "
            "hoặc chạy: python run.py --with-director-ai (tải thêm ~1 GB lần đầu)."}
