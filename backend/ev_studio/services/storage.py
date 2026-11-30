"""Dọn dữ liệu nặng của video đã lên kênh (chủ kênh 30/11/2026 18:44: "video nào làm xong úp lên kênh rồi thì xóa dữ liệu sau 24h
để không làm tốn bộ nhớ").

Mỗi giờ (và nút "Dọn ngay" ở trang Phân tích & chi phí):
- Video đã tải lên YouTube và đọc lại thành công (YouTubeUpload.verified_at) quá `cleanup_after_hours` giờ (mặc định 24):
  XOÁ file MP4 (bản 1080p, bản xem trước, clip từng cảnh), âm thanh (WAV giọng đọc từng đoạn + bản ghép), ảnh xem trước từng
  cảnh / lớp chữ, tư liệu đã chép riêng cho video. GIỮ: thumbnail + ảnh nguồn thumbnail (agent CTR còn đổi được thumbnail),
  phụ đề .srt, file JSON nhỏ (kế hoạch cảnh, báo cáo hình ảnh, dải ảnh), và toàn bộ dữ liệu trong DB (kịch bản, SEO, lịch sử).
- Video đã bỏ (REJECTED) quá `cleanup_rejected_days` ngày: dọn y như trên.
- Kho đệm dùng chung (_stock_cache video/ảnh Pixabay·Pexels, _ai_cache ảnh AI): xoá file không được dùng lại trong
  `cache_keep_days` ngày (mặc định 14) — app chạm lại mtime mỗi lần dùng.
Không bao giờ đụng tới thư mục thư viện của chủ kênh (media_library) hay video đang làm dở.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import time
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ScriptVersion, Story, TTSSegment, YouTubeUpload, now

log = logging.getLogger(__name__)
MARKER = "CLEANED.json"
HEAVY_EXT = {".mp4", ".mov", ".webm", ".mkv", ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".part"}
KEEP_NAMES = {"contact_sheet.jpg", "thumbnail_source.jpg"}


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def dir_size(root: Path) -> int:
    total = 0
    for dp, _, fs in os.walk(root):
        for f in fs:
            total += _size(Path(dp) / f)
    return total


def touch(path: Path) -> None:
    """Đánh dấu file kho đệm vừa được dùng lại (để không bị dọn)."""
    try:
        os.utime(path, None)
    except OSError:
        pass


def cleaned_info(story_dir: Path) -> dict | None:
    m = story_dir / MARKER
    try:
        return json.loads(m.read_text(encoding="utf-8")) if m.exists() else None
    except ValueError:
        return {"at": None}


def _is_thumb(p: Path, thumbs: set[str]) -> bool:
    return str(p.resolve()) in thumbs or p.name.startswith("thumbnail") or p.name in KEEP_NAMES


def clean_story(session: Session, story: Story, reason: str) -> dict:
    """Xoá file nặng của một video. Idempotent: chạy lại chỉ xoá phần còn sót."""
    from ..models import Render

    s = get_settings()
    root = s.artifacts_dir / story.id
    freed, files = 0, 0
    thumbs = set()
    for r in session.scalars(select(Render).where(Render.story_id == story.id)):
        thumbs |= {str(Path(x).resolve()) for x in (r.thumbnail_paths or [])}
    if root.exists():
        for dp, dirs, fs in os.walk(root, topdown=False):
            d = Path(dp)
            for f in fs:
                p = d / f
                if p.name == MARKER or _is_thumb(p, thumbs):
                    continue
                heavy = p.suffix.lower() in HEAVY_EXT
                in_scenes = d.name.startswith("scenes_v") and p.suffix.lower() in (".png", ".jpg", ".jpeg")
                in_assets = "assets" in d.relative_to(root).parts
                in_clips = "clips" in d.relative_to(root).parts
                if heavy or in_scenes or in_assets or in_clips:
                    freed += _size(p)
                    files += 1
                    p.unlink(missing_ok=True)
            if d != root and not any(d.iterdir()):
                d.rmdir()
    # giọng đọc từng đoạn nằm ở kho đệm TTS: xoá đoạn chỉ video này dùng
    cache_root = (s.artifacts_dir / "_tts_cache").resolve()
    cleaned = _cleaned_ids(session)
    svids = [x for (x,) in session.execute(select(ScriptVersion.id).where(ScriptVersion.story_id == story.id))]
    if svids:
        for seg in session.scalars(select(TTSSegment).where(TTSSegment.script_version_id.in_(svids))):
            p = Path(seg.path)
            try:
                if cache_root not in p.resolve().parents:
                    continue
            except OSError:
                continue
            others = session.scalar(select(TTSSegment.id).join(ScriptVersion, ScriptVersion.id == TTSSegment.script_version_id)
                                    .where(TTSSegment.path == seg.path, ScriptVersion.story_id != story.id,
                                           ScriptVersion.story_id.not_in(cleaned)).limit(1))
            if others is None and p.exists():
                freed += _size(p)
                files += 1
                p.unlink(missing_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    prev = cleaned_info(root) or {}
    info = {"at": now().isoformat(), "reason": reason, "freed_bytes": int(prev.get("freed_bytes") or 0) + freed,
            "files": int(prev.get("files") or 0) + files}
    (root / MARKER).write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    return {"story_id": story.id, "freed_bytes": freed, "files": files}


def _cleaned_ids(session: Session) -> list[str]:
    root = get_settings().artifacts_dir
    return [p.parent.name for p in root.glob(f"*/{MARKER}")]


def due_stories(session: Session) -> list[tuple[Story, str]]:
    s = get_settings()
    cut = now() - timedelta(hours=float(s.cleanup_after_hours))
    out: list[tuple[Story, str]] = []
    rows = session.execute(select(Story, YouTubeUpload.verified_at).join(YouTubeUpload, YouTubeUpload.story_id == Story.id)
                           .where(YouTubeUpload.verified_at.is_not(None), YouTubeUpload.verified_at <= cut)).all()
    seen = set()
    for st, _ in rows:
        if st.id not in seen:
            seen.add(st.id)
            out.append((st, f"đã lên kênh quá {s.cleanup_after_hours:g} giờ"))
    if s.cleanup_rejected_days > 0:
        cut2 = now() - timedelta(days=float(s.cleanup_rejected_days))
        for st in session.scalars(select(Story).where(Story.state == "REJECTED", Story.updated_at <= cut2)):
            if st.id not in seen:
                seen.add(st.id)
                out.append((st, f"video đã bỏ quá {s.cleanup_rejected_days:g} ngày"))
    root = s.artifacts_dir
    return [(st, why) for st, why in out if (root / st.id).exists() and _needs_clean(root / st.id)]


def _needs_clean(d: Path) -> bool:
    """Còn file nặng chưa dọn? (thư mục đã dọn sẽ được bỏ qua — không quét lại mỗi giờ)."""
    info = cleaned_info(d)
    if info is None:
        return True
    for dp, _, fs in os.walk(d):
        for f in fs:
            if Path(f).suffix.lower() in HEAVY_EXT:
                return True
    return False


def prune_cache(days: float) -> dict:
    s = get_settings()
    cut = time.time() - days * 86400
    freed, files = 0, 0
    for name in ("_stock_cache", "_ai_cache"):
        root = s.artifacts_dir / name
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.is_file():
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_mtime < cut:
                    freed += st.st_size
                    files += 1
                    p.unlink(missing_ok=True)
    return {"freed_bytes": freed, "files": files}


def cleanup(session: Session, force: bool = False) -> dict:
    """Một lượt dọn. force=True: chạy cả khi tắt công tắc (nút "Dọn ngay")."""
    s = get_settings()
    if not (s.cleanup_enabled or force):
        return {"ran": False, "reason": "Đang tắt tự dọn dữ liệu"}
    done, freed, files = [], 0, 0
    for st, why in due_stories(session):
        try:
            r = clean_story(session, st, why)
        except Exception as e:  # noqa: BLE001 — một video lỗi không chặn video khác
            log.warning("Dọn dữ liệu video %s lỗi: %s", st.id, e, extra={"evcs_story_id": st.id})
            continue
        done.append(r)
        freed += r["freed_bytes"]
        files += r["files"]
    cache = prune_cache(float(s.cache_keep_days)) if s.cache_keep_days > 0 else {"freed_bytes": 0, "files": 0}
    total = freed + cache["freed_bytes"]
    if total:
        log.info("Dọn dữ liệu: %d video, giải phóng %.1f MB", len(done), total / 1e6)
    return {"ran": True, "stories": len(done), "freed_bytes": total, "files": files + cache["files"], "cache": cache,
            "details": done[:50]}


def usage(session: Session) -> dict:
    s = get_settings()
    root = s.artifacts_dir
    total = dir_size(root) if root.exists() else 0
    caches = {n: dir_size(root / n) for n in ("_stock_cache", "_ai_cache", "_tts_cache") if (root / n).exists()}
    due = due_stories(session)
    cleaned = _cleaned_ids(session)
    freed = 0
    for sid in cleaned:
        freed += int((cleaned_info(root / sid) or {}).get("freed_bytes") or 0)
    try:
        disk = shutil.disk_usage(root if root.exists() else root.parent)
        free = disk.free
    except OSError:
        free = None
    return {"artifacts_bytes": total, "caches": caches, "due_now": len(due), "cleaned_videos": len(cleaned),
            "freed_total_bytes": freed, "disk_free_bytes": free, "enabled": s.cleanup_enabled,
            "after_hours": s.cleanup_after_hours, "rejected_days": s.cleanup_rejected_days, "cache_keep_days": s.cache_keep_days}
