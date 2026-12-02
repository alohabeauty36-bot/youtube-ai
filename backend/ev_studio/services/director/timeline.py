"""Giao timeline cho người dựng: xuất bản dựng thành OpenTimelineIO (.otio — định dạng mở của Academy Software Foundation).

File .otio là JSON; app tự ghi đúng lược đồ OTIO (Timeline.1, Track.1, Clip.2, Gap.1, Marker.2…) nên KHÔNG cần cài thư viện
opentimelineio (thư viện này chưa có bản cài sẵn cho Python 3.14 trên Windows và đòi trình biên dịch C++). Test đọc lại file
bằng chính thư viện opentimelineio để bảo đảm DaVinci Resolve / Kdenlive mở được.

Mở bằng DaVinci Resolve bản miễn phí (File → Import → Timeline…), Kdenlive (File → OpenTimelineIO Import) hoặc Premiere Pro
để sửa tay như đạo diễn thật: thay một cảnh B-roll, nới/thu điểm cắt, chỉnh màu, thêm hiệu ứng — rồi xuất lại.
Các track:
  V1 Tư liệu gốc      — đúng clip/ảnh nguồn, đúng đoạn (in-point) app đã chọn cho từng cảnh
  V2 Chữ & đồ họa     — lớp chữ PNG trong suốt của từng cảnh
  V3 Cảnh app đã dựng — clip từng cảnh đã có hiệu ứng (Ken Burns, chữ chạy, linh vật) để tham chiếu / dùng thẳng
  A1 Giọng đọc · A2 Nhạc nền · A3 Hiệu ứng âm thanh;  marker = đầu mỗi đoạn văn (chương)
Đường dẫn là file trên máy chạy app; chép sang máy khác thì "Relink" lại media trong trình dựng.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)


def available() -> bool:
    return True  # bộ ghi JSON có sẵn, không phụ thuộc thư viện


def _rt(sec: float, fps: int) -> dict:
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(fps), "value": float(round(sec * fps))}


def _tr(start: float, dur: float, fps: int) -> dict:
    return {"OTIO_SCHEMA": "TimeRange.1", "duration": _rt(dur, fps), "start_time": _rt(start, fps)}


def _item(schema: str, name: str, rng: dict | None, **extra) -> dict:
    return {"OTIO_SCHEMA": schema, "metadata": extra.pop("metadata", {}), "name": name, "source_range": rng,
            "effects": [], "markers": extra.pop("markers", []), "enabled": True, "color": None, **extra}


def _ref(p: Path | str | None, avail: dict | None = None) -> dict:
    if not p:
        return {"OTIO_SCHEMA": "MissingReference.1", "metadata": {}, "name": "", "available_range": None,
                "available_image_bounds": None}
    return {"OTIO_SCHEMA": "ExternalReference.1", "metadata": {}, "name": "", "available_range": avail,
            "available_image_bounds": None, "target_url": Path(p).resolve().as_uri()}


def _clip(name: str, p, rng: dict, avail: dict | None = None, metadata: dict | None = None) -> dict:
    return _item("Clip.2", name, rng, metadata=metadata or {}, media_references={"DEFAULT_MEDIA": _ref(p, avail)},
                 active_media_reference_key="DEFAULT_MEDIA")


def _gap(dur: float, fps: int) -> dict:
    return _item("Gap.1", "", _tr(0, dur, fps))


def _track(name: str, kind: str, children: list, markers: list | None = None) -> dict:
    return _item("Track.1", name, None, markers=markers or [], children=children, kind=kind)


def export(out: Path, *, title: str, fps: int, total: float, scenes: list[dict], narration: Path | None,
           music: Path | None = None, sfx: Path | None = None, markers: list[tuple[float, str]] | None = None,
           music_len: float | None = None) -> Path | None:
    """scenes: [{start, end, bg: {kind, path, offset}, overlay, clip, label}]. Trả đường dẫn .otio hoặc None nếu không ghi được."""
    v1, v2, v3 = [], [], []
    for sc in scenes:
        d = max(1.0 / fps, sc["end"] - sc["start"])
        bg = sc.get("bg") or {}
        name = sc.get("label") or f"Cảnh {sc.get('idx', '')}"
        if bg.get("path"):
            off = float(bg.get("offset") or 0) if bg.get("kind") == "video" else 0.0
            meta = {"ev_studio": {k: bg.get(k) for k in ("kind", "motion", "reframe", "shot")}}
            v1.append(_clip(name, bg["path"], _tr(off, d, fps), metadata=meta))
        else:
            v1.append(_gap(d, fps))
        v2.append(_clip(f"Chữ · {name}", sc["overlay"], _tr(0, d, fps)) if sc.get("overlay") else _gap(d, fps))
        v3.append(_clip(f"Đã dựng · {name}", sc["clip"], _tr(0, d, fps), avail=_tr(0, d, fps))
                  if sc.get("clip") else _gap(d, fps))
    mk = [{"OTIO_SCHEMA": "Marker.2", "metadata": {}, "name": label[:60], "color": "ORANGE",
           "marked_range": _tr(t, 0, fps), "comment": ""} for t, label in markers or []]
    tracks = [_track("V1 Tư liệu gốc", "Video", v1, mk), _track("V2 Chữ & đồ họa", "Video", v2),
              _track("V3 Cảnh app đã dựng", "Video", v3)]
    for nm, p in (("A1 Giọng đọc", narration), ("A2 Nhạc nền", music), ("A3 Hiệu ứng âm thanh", sfx)):
        if not p:
            continue
        seg = music_len if p == music and music_len and music_len > 1 else total  # nhạc nền lặp lại như bản dựng
        kids, t = [], 0.0
        while t < total - 1e-3:
            d = min(seg, total - t)
            kids.append(_clip(Path(p).name, p, _tr(0, d, fps)))
            t += d
        tracks.append(_track(nm, "Audio", kids))
    tl = {"OTIO_SCHEMA": "Timeline.1", "metadata": {}, "name": title[:120], "global_start_time": _rt(0, fps),
          "tracks": _item("Stack.1", "tracks", None, children=tracks)}
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(tl, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as e:
        log.info("Không ghi được timeline OTIO: %s", e)
        return None
    return out
