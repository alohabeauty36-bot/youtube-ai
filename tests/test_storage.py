"""Dọn dữ liệu video đã lên kênh sau 24 giờ (chủ kênh 30/11/2026 18:44)."""
import os
import time
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from ev_studio.config import get_settings
from ev_studio.db import SessionLocal
from ev_studio.models import Channel, Render, Story, TTSSegment, YouTubeUpload, now
from ev_studio.services import own_essay, storage

ESSAY = "\n\n".join(["Xe điện cũ đang được nhiều gia đình cân nhắc vì giá mềm hơn xe mới khá nhiều, nhưng cần kiểm tra pin kỹ."] * 40)


def _files(root: Path, names: list[str]) -> None:
    for n in names:
        p = root / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 1000)


def test_cleanup_deletes_heavy_files_after_24h_keeps_thumbnails(seeded):
    s = get_settings()
    with SessionLocal() as db:
        res = own_essay.create(db, ESSAY, title="Xe điện cũ: có nên mua không?", resume=False)
        st = db.get(Story, res["story_id"])
        root = s.artifacts_dir / st.id
        _files(root, ["render_v1/final_1080p.mp4", "render_v1/preview_360p.mp4", "render_v1/clips/clip_000.mp4",
                      "render_v1/thumbnail_A.jpg", "render_v1/thumbnail_source.jpg", "render_v1/subtitles.vi.srt",
                      "audio_v1/narration.wav", "scenes_v1/scene_000.png", "scenes_v1/contact_sheet.jpg",
                      "scenes_v1/visual_report.json", "assets/own.jpg", "shotplan_v1.json"])
        seg = s.artifacts_dir / "_tts_cache" / f"seg_{st.id[:8]}.wav"
        _files(s.artifacts_dir, [f"_tts_cache/{seg.name}"])
        db.add(TTSSegment(script_version_id=st.current_script_version_id, idx=0, segment_key="p0s0", paragraph_idx=0, text="x",
                          tts_text="x", text_hash="h", voice="v", model_version="m", path=str(seg), duration=1, start=0, end=1,
                          qc={}))
        r = Render(story_id=st.id, script_version_id=st.current_script_version_id, path=str(root / "render_v1/final_1080p.mp4"),
                   thumbnail_paths=[str(root / "render_v1/thumbnail_A.jpg")])
        db.add(r)
        db.flush()
        ch = db.scalar(select(Channel).limit(1))
        up = YouTubeUpload(story_id=st.id, render_id=r.id, channel_id=ch.id, idempotency_key=f"clean-{st.id}",
                           status="verified", youtube_video_id=f"CLEAN-{st.id[:8]}", verified_at=now() - timedelta(hours=2))
        db.add(up)
        st.current_render_id = r.id
        db.commit()
        sid = st.id
        # mới lên kênh 2 giờ: chưa dọn
        assert sid not in [x.id for x, _ in storage.due_stories(db)]
        up.verified_at = now() - timedelta(hours=25)
        db.commit()
        assert sid in [x.id for x, _ in storage.due_stories(db)]
        out = storage.cleanup(db)
        assert out["ran"] and out["stories"] >= 1
        gone = ["render_v1/final_1080p.mp4", "render_v1/preview_360p.mp4", "render_v1/clips/clip_000.mp4", "audio_v1/narration.wav",
                "scenes_v1/scene_000.png", "assets/own.jpg"]
        kept = ["render_v1/thumbnail_A.jpg", "render_v1/thumbnail_source.jpg", "render_v1/subtitles.vi.srt",
                "scenes_v1/contact_sheet.jpg", "scenes_v1/visual_report.json", "shotplan_v1.json"]
        assert not any((root / g).exists() for g in gone) and all((root / k).exists() for k in kept)
        assert not seg.exists()  # giọng đọc từng đoạn trong kho đệm TTS chỉ video này dùng
        info = storage.cleaned_info(root)
        assert info["freed_bytes"] >= 6000 and "24 giờ" in info["reason"]
        assert sid not in [x.id for x, _ in storage.due_stories(db)]  # đã dọn: không quét lại
        from ev_studio.api.main import story_detail

        assert story_detail(db, db.get(Story, sid))["files_cleaned"]["at"]
        u = storage.usage(db)
        assert u["cleaned_videos"] >= 1 and u["enabled"] and u["after_hours"] == 24
        db.execute(Story.__table__.update().where(Story.id == sid).values(created_at=now() - timedelta(days=3)))
        db.commit()


def test_cache_prune_keeps_recently_used(tmp_path):
    s = get_settings()
    old = s.artifacts_dir / "_stock_cache" / "pixabay_video_old.mp4"
    used = s.artifacts_dir / "_stock_cache" / "pixabay_video_used.mp4"
    _files(s.artifacts_dir, ["_stock_cache/pixabay_video_old.mp4", "_stock_cache/pixabay_video_used.mp4"])
    t = time.time() - 30 * 86400
    os.utime(old, (t, t))
    os.utime(used, (t, t))
    storage.touch(used)  # vừa được dùng lại cho video mới
    res = storage.prune_cache(14)
    assert not old.exists() and used.exists() and res["files"] >= 1


def test_cleanup_switch_and_rejected(seeded, monkeypatch):
    from ev_studio.services import storage as st_mod

    monkeypatch.setattr(st_mod, "get_settings", lambda: get_settings().model_copy(update={"cleanup_enabled": False}))
    with SessionLocal() as db:
        assert storage.cleanup(db)["ran"] is False
        assert storage.cleanup(db, force=True)["ran"] is True
