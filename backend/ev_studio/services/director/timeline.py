"""Giao timeline cho người dựng: xuất bản dựng thành OpenTimelineIO (.otio — Apache-2, Academy Software Foundation).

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

import logging
from pathlib import Path

log = logging.getLogger(__name__)


def available() -> bool:
    from . import _has

    return _has("opentimelineio")


def export(out: Path, *, title: str, fps: int, total: float, scenes: list[dict], narration: Path | None,
           music: Path | None = None, sfx: Path | None = None, markers: list[tuple[float, str]] | None = None,
           music_len: float | None = None) -> Path | None:
    """scenes: [{start, end, bg: {kind, path, offset}, overlay, clip, label}]. Trả đường dẫn .otio hoặc None nếu không xuất được."""
    if not available():
        return None
    import opentimelineio as otio

    def rt(sec: float):
        return otio.opentime.RationalTime(round(sec * fps), fps)

    def tr(start: float, dur: float):
        return otio.opentime.TimeRange(rt(start), rt(dur))

    def ref(p: Path | str | None, avail: float | None = None):
        if not p:
            return otio.schema.MissingReference()
        url = otio.url_utils.url_from_filepath(str(Path(p).resolve()))
        return otio.schema.ExternalReference(target_url=url, available_range=tr(0, avail) if avail else None)

    tl = otio.schema.Timeline(name=title[:120])
    tl.global_start_time = rt(0)
    v1 = otio.schema.Track(name="V1 Tư liệu gốc", kind=otio.schema.TrackKind.Video)
    v2 = otio.schema.Track(name="V2 Chữ & đồ họa", kind=otio.schema.TrackKind.Video)
    v3 = otio.schema.Track(name="V3 Cảnh app đã dựng", kind=otio.schema.TrackKind.Video)
    for sc in scenes:
        d = max(1.0 / fps, sc["end"] - sc["start"])
        bg = sc.get("bg") or {}
        name = sc.get("label") or f"Cảnh {sc.get('idx', '')}"
        if bg.get("path"):
            off = float(bg.get("offset") or 0) if bg.get("kind") == "video" else 0.0
            v1.append(otio.schema.Clip(name=name, media_reference=ref(bg["path"]), source_range=tr(off, d),
                                       metadata={"ev_studio": {k: bg.get(k) for k in ("kind", "motion", "reframe", "shot")}}))
        else:
            v1.append(otio.schema.Gap(source_range=tr(0, d)))
        if sc.get("overlay"):
            v2.append(otio.schema.Clip(name=f"Chữ · {name}", media_reference=ref(sc["overlay"]), source_range=tr(0, d)))
        else:
            v2.append(otio.schema.Gap(source_range=tr(0, d)))
        if sc.get("clip"):
            v3.append(otio.schema.Clip(name=f"Đã dựng · {name}", media_reference=ref(sc["clip"], d), source_range=tr(0, d)))
        else:
            v3.append(otio.schema.Gap(source_range=tr(0, d)))
    tl.tracks.extend([v1, v2, v3])
    for nm, p in (("A1 Giọng đọc", narration), ("A2 Nhạc nền", music), ("A3 Hiệu ứng âm thanh", sfx)):
        if p:
            a = otio.schema.Track(name=nm, kind=otio.schema.TrackKind.Audio)
            seg = music_len if p == music and music_len and music_len > 1 else total  # nhạc nền lặp lại như bản dựng
            t = 0.0
            while t < total - 1e-3:
                d = min(seg, total - t)
                a.append(otio.schema.Clip(name=Path(p).name, media_reference=ref(p), source_range=tr(0, d)))
                t += d
            tl.tracks.append(a)
    for t, label in markers or []:
        v1.markers.append(otio.schema.Marker(name=label[:60], marked_range=tr(t, 0), color=otio.schema.MarkerColor.ORANGE))
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        otio.adapters.write_to_file(tl, str(out))
    except Exception as e:  # noqa: BLE001
        log.info("Không xuất được timeline OTIO: %s", e)
        return None
    return out
