"""Tạo lại thumbnail cho một video và đặt lại lên video trên YouTube (thumbnails.set — 50 đơn vị quota/lần).

Dùng ở hai nơi: nút trên trang Kiểm duyệt (chủ kênh) và agent theo dõi CTR (agents/thumb_ctr.py).
Chỉ đổi ẢNH THUMBNAIL. Không đổi tiêu đề, mô tả, hay trạng thái riêng tư/công khai của video.
"""
from __future__ import annotations

import json
import logging
import random
from pathlib import Path

from sqlalchemy import func, select

from ..errors import BlockedByCredentials, GateBlocked
from ..models import Channel, Render, SEOVariant, Story, ThumbnailChange, YouTubeUpload, now
from ..security import audit, redact

log = logging.getLogger(__name__)

FORBIDDEN_HINT = ("YouTube từ chối đặt thumbnail. Thường do kênh chưa xác minh số điện thoại để dùng thumbnail tùy chỉnh "
                  "(vào youtube.com/verify), hoặc quyền đã cấp không đủ — bấm 'Kết nối kênh YouTube' lại.")


def uploaded_video(db, story: Story) -> YouTubeUpload | None:
    return db.scalar(select(YouTubeUpload).where(YouTubeUpload.story_id == story.id, YouTubeUpload.youtube_video_id.is_not(None))
                     .order_by(YouTubeUpload.created_at.desc()))


def history(db, story_id: str) -> list[ThumbnailChange]:
    return list(db.scalars(select(ThumbnailChange).where(ThumbnailChange.story_id == story_id).order_by(ThumbnailChange.at)))


def on_youtube(db, story_id: str) -> str | None:
    """Đường dẫn ảnh đang đặt trên YouTube (lần đăng thành công gần nhất)."""
    ch = db.scalar(select(ThumbnailChange).where(ThumbnailChange.story_id == story_id, ThumbnailChange.uploaded.is_(True))
                   .order_by(ThumbnailChange.at.desc(), ThumbnailChange.id.desc()))
    return ch.uploaded_path if ch else None


def agent_changes(db, video_id: str) -> int:
    return int(db.scalar(select(func.count(ThumbnailChange.id)).where(
        ThumbnailChange.youtube_video_id == video_id, ThumbnailChange.actor == "ctr_agent",
        ThumbnailChange.uploaded.is_(True))) or 0)


def _old_briefs(db, story: Story, r: Render) -> list[dict]:
    """Các thumbnail đã dùng (để Phòng Đạo diễn không lặp lại)."""
    out = []
    first = Path(r.path).parent / "thumbnail_brief.json"
    if first.exists():
        try:
            b = json.loads(first.read_text(encoding="utf-8"))
            out.append({"headline": b.get("headline"), "image_prompt_en": b.get("image_prompt_en")})
        except ValueError:
            pass
    for c in history(db, story.id):
        if c.headline:
            out.append({"headline": c.headline, "image_prompt_en": c.image_prompt, "ctr_pct": c.ctr_before_pct})
    seen, uniq = set(), []
    for o in out:
        k = (o.get("headline") or "").upper()
        if k and k not in seen:
            seen.add(k)
            uniq.append(o)
    return uniq[-8:]


def _client_for(db, story: Story, p):
    from ..workers.jobs import make_youtube_client

    ch = db.get(Channel, story.channel_id) if story.channel_id else None
    if ch is None:
        raise GateBlocked("Video chưa có kênh đích")
    client = make_youtube_client(db, ch, p)
    me = client.get_my_channel()
    if me["id"] != ch.youtube_channel_id:
        raise GateBlocked(f"Kênh OAuth ({me['id']}) khác kênh của video ({ch.youtube_channel_id}) — không đặt thumbnail")
    return client


def push(db, story: Story, path: Path, p=None) -> tuple[bool, str | None]:
    """Đặt ảnh lên video trên YouTube. Trả (thành công, lỗi)."""
    from ..providers import Providers

    up = uploaded_video(db, story)
    if up is None:
        return False, "Video chưa được tải lên YouTube"
    try:
        client = _client_for(db, story, p or Providers())
        client.set_thumbnail(up.youtube_video_id, path)
    except BlockedByCredentials as e:
        msg = str(e)
        return False, (FORBIDDEN_HINT + f" Chi tiết: {redact(msg)}") if "403" in msg else redact(msg)
    except Exception as e:  # noqa: BLE001 — lỗi mạng/API: báo lại, ảnh mới vẫn được lưu
        return False, f"Chưa đặt được thumbnail lên YouTube: {redact(e)}"
    up.thumbnail_set = True
    return True, None


def regenerate(db, story: Story, *, actor: str, reason: str | None = None, upload: bool = False, variant: int = 0,
               ctr_pct: float | None = None, impressions: int | None = None, p=None) -> dict:
    """Thiết kế lại thumbnail A/B (góc nhìn khác các bản cũ). `upload=True` → đặt luôn bản `variant` lên video trên YouTube."""
    from ..providers import Providers
    from ..workers.jobs import build_thumbnails, current_script, thumbnail_brain, thumbnail_inputs
    from . import thumbnail

    p = p or Providers()
    r = db.get(Render, story.current_render_id) if story.current_render_id else None
    if r is None:
        raise GateBlocked("Video chưa dựng xong nên chưa có thumbnail để làm lại")
    sv = current_script(db, story)
    v = db.scalar(select(SEOVariant).where(SEOVariant.render_id == r.id).order_by(SEOVariant.created_at.desc()))
    content = sv.content
    title = v.selected_title if v else content["title_options"][content["selected_title_index"]]["title"]
    options = [t["title"] for t in ((v.title_options if v else None) or content.get("title_options") or []) if t.get("title") != title]
    old = _old_briefs(db, story, r)
    n = int(db.scalar(select(func.count(ThumbnailChange.id)).where(ThumbnailChange.story_id == story.id,
                                                                   ThumbnailChange.action != "upload")) or 0) + 1
    seed = random.randint(1000, 999_999)
    inp = thumbnail_inputs(db, story, sv, r)
    brief = thumbnail.make_brief(title=title, topic=story.topic, hook=inp["hook"], scene_en=inp["scene_en"], pillar=story.pillar,
                                 brain=thumbnail_brain(story, p), story_id=story.id,
                                 redo={"old": old, "ctr_pct": ctr_pct, "impressions": impressions, "title_options": options,
                                       "seed": n})
    paths, full = build_thumbnails(db, story, inp, brief, prefix=f"thumbnail_r{n}", seed=seed)
    r.thumbnail_paths = [str(x) for x in paths]
    up = uploaded_video(db, story)
    change = ThumbnailChange(story_id=story.id, youtube_video_id=up.youtube_video_id if up else None, actor=actor,
                             action="regenerate_upload" if upload else "regenerate", reason=reason, ctr_before_pct=ctr_pct,
                             impressions_before=impressions, headline=brief["headline"], highlight=brief["highlight"],
                             image_prompt=brief["image_prompt_en"], source=brief.get("source"), paths=r.thumbnail_paths,
                             is_demo=story.is_demo)
    db.add(change)
    if upload:
        chosen = paths[min(max(variant, 0), len(paths) - 1)]
        ok, err = push(db, story, chosen, p)
        change.uploaded, change.error = ok, err
        change.uploaded_path = str(chosen) if ok else None
    db.flush()
    audit(db, actor, "thumbnail.regenerate", "story", story.id, headline=brief["headline"], uploaded=change.uploaded,
          ctr_before=ctr_pct, reason=reason or "", error=change.error or "")
    return {"ok": True, "change_id": change.id, "headline": brief["headline"], "highlight": brief["highlight"],
            "source": brief.get("source"), "ai_background": bool(full.get("ai_background")), "ai_note": full.get("ai_note"),
            "uploaded": change.uploaded, "upload_error": change.error, "video_id": change.youtube_video_id}


def upload_existing(db, story: Story, *, actor: str, index: int = 0, reason: str | None = None, p=None) -> dict:
    """Đặt một ảnh đang có (A hoặc B) lên video. Video chưa tải lên → đưa ảnh đó lên đầu để dùng khi tải lên."""
    r = db.get(Render, story.current_render_id) if story.current_render_id else None
    if r is None or not r.thumbnail_paths:
        raise GateBlocked("Chưa có thumbnail")
    if not 0 <= index < len(r.thumbnail_paths):
        raise GateBlocked("Không có ảnh thumbnail này")
    path = Path(r.thumbnail_paths[index])
    up = uploaded_video(db, story)
    if up is None:
        r.thumbnail_paths = [str(path)] + [x for i, x in enumerate(r.thumbnail_paths) if i != index]
        db.flush()
        return {"ok": True, "uploaded": False, "selected_for_upload": True,
                "note": "Video chưa tải lên YouTube: ảnh này sẽ được dùng khi tải lên."}
    ok, err = push(db, story, path, p)
    brief_file = path.with_name(path.name.rsplit("_", 1)[0] + "_brief.json")
    b = {}
    if brief_file.exists():
        try:
            b = json.loads(brief_file.read_text(encoding="utf-8"))
        except ValueError:
            b = {}
    change = ThumbnailChange(story_id=story.id, youtube_video_id=up.youtube_video_id, actor=actor, action="upload",
                             reason=reason, headline=b.get("headline"), highlight=b.get("highlight"),
                             image_prompt=b.get("image_prompt_en"), source=b.get("source"), paths=[str(path)],
                             uploaded=ok, uploaded_path=str(path) if ok else None, error=err, is_demo=story.is_demo)
    db.add(change)
    db.flush()
    audit(db, actor, "thumbnail.upload", "story", story.id, video_id=up.youtube_video_id, uploaded=ok, error=err or "")
    return {"ok": ok, "uploaded": ok, "upload_error": err, "video_id": up.youtube_video_id, "at": now().isoformat()}
