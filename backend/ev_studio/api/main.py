"""FastAPI — API nội bộ (mục L). KHÔNG có endpoint/hành động publish công khai."""
from __future__ import annotations

import html
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..build_info import code_fingerprint
from ..config import get_settings
from ..db import init_db
from ..errors import BlockedByCredentials, EVStudioError, GateBlocked
from ..models import (
    AppSetting, Asset, AuditLog, Channel, Claim, CostUsage, ErrorLog, Job, NewsItem, Render, ResearchPack, ReviewEvent, Scene,
    ScriptVersion, SEOVariant, Source, Story, TelegramMessage, TTSSegment, YouTubeUpload, now,
)
from ..security import audit, encrypt_str, redact, setup_logging, sign_link, verify_link
from ..state_machine import StoryState as S
from .deps import Actor, current_actor, get_db, is_trusted_local, require_owner

log = logging.getLogger(__name__)
CODE_BUILD = code_fingerprint()  # phiên bản mã đang chạy trong bộ nhớ; run.py so sánh để phát hiện máy chủ cũ


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    init_db()
    from ..demo import purge_demo_if_production

    purge_demo_if_production()  # APP_MODE=production trong .env mà DB còn dữ liệu DEMO → xoá
    from ..services.telegram.callbacks import start_polling
    from ..workers.schedules import start_scheduler

    start_scheduler()
    start_polling()  # tự bật khi có bot token + production (cấu hình đổi được lúc chạy)
    yield
    from ..workers.schedules import stop_scheduler

    stop_scheduler()


app = FastAPI(title="EV Creator Studio API", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[get_settings().frontend_base_url, "http://localhost:3000"],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(EVStudioError)
async def _evs_err(request: Request, exc: EVStudioError):
    from fastapi.responses import JSONResponse

    code = 409 if isinstance(exc, GateBlocked) else 424 if isinstance(exc, BlockedByCredentials) else 400
    return JSONResponse({"detail": redact(exc), "reasons": getattr(exc, "reasons", None)}, status_code=code)


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    """Lỗi không lường trước ở API → ghi vào Nhật ký lỗi, trả 500 gọn (không lộ traceback ra trình duyệt)."""
    from fastapi.responses import JSONResponse

    log.error("API %s %s lỗi: %s", request.method, request.url.path, redact(f"{type(exc).__name__}: {exc}"), exc_info=exc,
              extra={"evcs_source": "api", "evcs_details": {"method": request.method, "path": request.url.path}})
    return JSONResponse({"detail": f"Lỗi máy chủ ({type(exc).__name__}). Xem chi tiết ở trang Nhật ký lỗi."}, status_code=500)


# ------------------------------------------------------------------ serializers

def media_url(story_id: str, kind: str) -> str:
    return f"/api/media/{story_id}/{kind}?t={sign_link('media', f'{story_id}/{kind}', 6 * 3600)}"


def ser_news(n: NewsItem, with_claims: bool = True) -> dict:
    d = {k: getattr(n, k) for k in ("id", "title", "url", "canonical_url", "publisher", "published_at", "event_at",
                                    "effective_from", "effective_to", "pillar", "score", "score_breakdown", "score_reasons",
                                    "status", "duplicate_of", "block_reason", "trust_tier", "model_names", "entities",
                                    "supporting_sources", "contradictions", "is_demo", "raw_excerpt", "flags")}
    d["supporting_sources"] = [{k: v for k, v in x.items() if k != "text"} for x in (n.supporting_sources or [])]
    if with_claims:
        d["claims"] = [ser_claim(c) for c in n.claims]
    return d


def ser_claim(c: Claim) -> dict:
    return {k: getattr(c, k) for k in ("id", "claim_key", "text", "claim_type", "subject", "value", "unit", "date_scope",
                                       "source_url", "source_ids", "evidence_excerpt", "status", "is_key", "sensitive",
                                       "volatile", "verification_reason", "editor_note", "freshness_checked_at")}


def ser_story(st: Story) -> dict:
    from ..services.next_steps import next_steps

    from ..workers import autoops

    out = _ser_story_fields(st)
    out["attention"] = None
    if st.state in ("NEEDS_REVIEW", "FAILED_RETRYABLE", "FAILED_PERMANENT"):
        why = " ".join([*(st.blockers or []), st.last_error or ""])
        out["attention"] = ("owner" if autoops.needs_owner(st) or autoops.diagnose(why) == "credentials" or not autoops.heal_on()
                            else "healing")
    out["heal_max"] = get_settings().auto_heal_max_attempts
    out["next_steps"] = next_steps(st.state, st.blockers, st.last_error, attention=out["attention"],
                                   attempts=st.auto_heal_attempts, max_attempts=out["heal_max"],
                                   awaiting_script_approval=bool(st.current_script_version_id and not st.script_approved_by
                                                                 and st.mode != "AUTOPILOT_PRIVATE"))
    return out


def _ser_story_fields(st: Story) -> dict:
    return {k: getattr(st, k) for k in ("id", "news_item_id", "parent_story_id", "revision", "pillar", "topic", "core_question",
                                        "editorial_notes", "state", "resume_state", "mode", "autopilot_authorized",
                                        "upload_requested_by", "script_approved_by", "channel_id", "current_script_version_id",
                                        "current_render_id", "last_error", "blockers", "is_demo", "created_at", "updated_at",
                                        "freshness_checked_at", "publish_after", "publish_hold", "auto_heal_attempts")}


def story_detail(db: Session, st: Story) -> dict:
    from ..workers.executor import is_running

    out = ser_story(st)
    out["running"] = is_running(st.id)
    out["news"] = ser_news(st.news_item) if st.news_item else None
    rp = db.scalar(select(ResearchPack).where(ResearchPack.story_id == st.id).order_by(ResearchPack.version.desc()))
    out["research_pack"] = {"id": rp.id, "version": rp.version, "content": rp.content, "is_demo": rp.is_demo, "model": rp.model} if rp else None
    svs = list(db.scalars(select(ScriptVersion).where(ScriptVersion.story_id == st.id).order_by(ScriptVersion.version.desc())))
    out["scripts"] = [{"id": v.id, "version": v.version, "created_by": v.created_by, "created_at": v.created_at, "word_count": v.word_count,
                       "qa_passed": v.qa_passed, "actual_audio_seconds": v.actual_audio_seconds, "change_note": v.change_note,
                       "is_demo": v.is_demo} for v in svs]
    cur = db.get(ScriptVersion, st.current_script_version_id) if st.current_script_version_id else None
    out["script"] = {"id": cur.id, "version": cur.version, "content": cur.content, "qa": cur.qa, "qa_passed": cur.qa_passed,
                     "actual_audio_seconds": cur.actual_audio_seconds, "is_demo": cur.is_demo} if cur else None
    if cur:
        segs = list(db.scalars(select(TTSSegment).where(TTSSegment.script_version_id == cur.id).order_by(TTSSegment.idx)))
        out["segments"] = [{"idx": t.idx, "key": t.segment_key, "text": t.text, "start": t.start, "end": t.end, "duration": t.duration,
                            "qc": t.qc, "cache_hit": t.cache_hit, "voice": t.voice, "url": media_url(st.id, f"segment_{t.idx}")}
                           for t in segs]
        if segs:
            out["audio_url"] = media_url(st.id, "audio")
        scenes = list(db.scalars(select(Scene).where(Scene.story_id == st.id, Scene.script_version_id == cur.id).order_by(Scene.idx)))
        out["scenes"] = [{"idx": sc.idx, "start": sc.start_seconds, "end": sc.end_seconds, "visual_type": sc.visual_type,
                          "asset_ids": sc.asset_ids, "claim_ids": sc.claim_ids, "caption": sc.payload.get("caption"),
                          "payload": {"bg": {"kind": (sc.payload.get("bg") or {}).get("kind"),
                                             "mascot": ((sc.payload.get("bg") or {}).get("mascot") or {}).get("pose")},
                                      "query": sc.payload.get("query"), "country": sc.payload.get("country")},
                          "image_url": media_url(st.id, f"scene_{sc.idx}")} for sc in scenes]
    out["assets"] = [{"id": a.id, "provider": a.provider, "source_url": a.source_url, "creator": a.creator,
                      "review_status": a.review_status, "rejection_reason": a.rejection_reason, "is_illustration": a.is_illustration,
                      "scene_description": a.scene_description, "is_demo": a.is_demo, "media_type": a.media_type,
                      "license": {"name": a.license.license_name, "url": a.license.license_url, "commercial": a.license.allowed_commercial,
                                  "attribution": a.license.attribution_text, "proof": a.license.permission_proof} if a.license else None}
                     for a in db.scalars(select(Asset).where(Asset.story_id == st.id))]
    r = db.get(Render, st.current_render_id) if st.current_render_id else None
    if r:
        out["render"] = {"id": r.id, "sha256": r.sha256, "duration": r.duration, "width": r.width, "height": r.height, "qa": r.qa,
                         "qa_passed": r.qa_passed, "is_demo": r.is_demo, "video_url": media_url(st.id, "video"),
                         "preview_url": media_url(st.id, "preview"), "srt_url": media_url(st.id, "srt"),
                         "thumbnails": [_thumb_url(st.id, i, x) for i, x in enumerate(r.thumbnail_paths or [])]}
        rd = Path(r.path).parent
        if (rd / "timeline.otio").exists():
            out["render"]["timeline_url"] = media_url(st.id, "timeline")
        if (rd / "director_report.json").exists():
            try:
                out["render"]["director"] = json.loads((rd / "director_report.json").read_text(encoding="utf-8"))
            except ValueError:
                pass
        v = db.scalar(select(SEOVariant).where(SEOVariant.render_id == r.id).order_by(SEOVariant.created_at.desc()))
        out["seo"] = {"id": v.id, "title_options": v.title_options, "selected_index": v.selected_index, "description": v.description,
                      "tags": v.tags, "chapters": v.chapters} if v else None
        if v:
            from ..services.hooks import score_titles, title_style
            from ..workers.jobs import title_keywords

            out["seo"]["title_scores"] = score_titles(v.title_options, title_keywords(st))
            out["seo"]["title_style"] = title_style()
    if cur:
        from ..workers.jobs import visual_report

        vr = visual_report(st, cur)
        if vr:
            vr = {k: v_ for k, v_ in vr.items() if k != "contact_sheet"}
            vr["contact_sheet_url"] = media_url(st.id, "contact_sheet")
        out["visual"] = vr
        from ..workers.jobs import plan_summary

        out["plan"] = plan_summary(st, cur)
    ups = list(db.scalars(select(YouTubeUpload).where(YouTubeUpload.story_id == st.id)))
    out["uploads"] = [{"id": u.id, "status": u.status, "youtube_video_id": u.youtube_video_id, "privacy_requested": u.privacy_status_requested,
                       "privacy_observed": u.privacy_status_observed, "verified_at": u.verified_at, "attempts": u.attempts,
                       "error": u.error, "is_demo": u.is_demo,
                       "studio_url": f"https://studio.youtube.com/video/{u.youtube_video_id}/edit" if u.youtube_video_id else None}
                      for u in ups]
    out["telegram"] = [{"chat_id": m.chat_id, "status": m.status, "attempts": m.attempts, "error": m.error, "is_demo": m.is_demo,
                        "created_at": m.created_at} for m in db.scalars(select(TelegramMessage).where(TelegramMessage.story_id == st.id))]
    out["jobs"] = [{"id": j.id, "job_type": j.job_type, "status": j.status, "attempts": j.attempts, "error": j.error,
                    "duration_seconds": j.duration_seconds, "created_at": j.created_at, "history": j.history}
                   for j in db.scalars(select(Job).where(Job.story_id == st.id).order_by(Job.created_at))]
    out["reviews"] = [{"action": e.action, "actor": e.actor, "via": e.via, "note": e.note, "created_at": e.created_at,
                       "new_story_id": e.new_story_id} for e in db.scalars(select(ReviewEvent).where(ReviewEvent.story_id == st.id))]
    ch = db.get(Channel, st.channel_id) if st.channel_id else None
    out["channel"] = {"id": ch.id, "title": ch.title, "youtube_channel_id": ch.youtube_channel_id, "is_demo": ch.is_demo} if ch else None
    out["thumbnail"] = thumbnail_info(db, st, r)
    from ..services import web_claude as wc

    req = wc.pending(db, st)
    out["web_request"] = wc.ser(db, req, with_prompt=True) if req else None
    from ..services.storage import cleaned_info

    out["files_cleaned"] = cleaned_info(get_settings().artifacts_dir / st.id)
    return out


def _thumb_url(sid: str, i: int, path: str) -> str:
    try:  # đổi ảnh → đổi URL, trình duyệt không hiện ảnh cũ trong cache
        ver = Path(path).stat().st_mtime_ns
    except OSError:
        ver = 0
    return media_url(sid, f"thumbnail_{i}") + f"&v={ver}"


def thumbnail_info(db: Session, st: Story, r: Render | None) -> dict:
    from ..agents.thumb_ctr import story_ctr
    from ..services import thumbnail_refresh as tr

    s = get_settings()
    live = tr.on_youtube(db, st.id)
    paths = (r.thumbnail_paths or []) if r else []
    return {"on_youtube_index": next((i for i, x in enumerate(paths) if x == live), None), "on_youtube_known": bool(live),
            "can_push": tr.uploaded_video(db, st) is not None, "ctr": story_ctr(db, st.id),
            "threshold_pct": s.thumb_ctr_threshold_pct, "agent_enabled": s.thumb_ctr_watch,
            "history": [{"at": c.at, "actor": c.actor, "action": c.action, "reason": c.reason, "headline": c.headline,
                         "ctr_before_pct": c.ctr_before_pct, "impressions_before": c.impressions_before, "uploaded": c.uploaded,
                         "error": c.error, "source": c.source} for c in reversed(tr.history(db, st.id))][:20]}


def get_story(db: Session, story_id: str) -> Story:
    st = db.get(Story, story_id)
    if st is None:
        raise HTTPException(404, "Không tìm thấy story")
    return st


# ------------------------------------------------------------------ system

@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    from ..services.renderer import ffmpeg_available

    s = get_settings()
    db.execute(select(1))
    return {"status": "ok", "mode": s.app_mode, "ffmpeg": ffmpeg_available(), "time": now(), "build": CODE_BUILD}


@app.get("/api/system/integrations")
def integrations(actor: Actor = Depends(current_actor)):
    s = get_settings()

    def st(ok: bool, demo: bool) -> str:
        return "DEMO" if demo else ("CONFIGURED" if ok else "BLOCKED_BY_CREDENTIALS")

    vieneu_installed = True
    try:
        import vieneu  # noqa: F401
    except ImportError:
        vieneu_installed = False
    return {
        "mode": s.app_mode,
        "anthropic": st(bool(s.anthropic_api_key), s.is_demo and not s.anthropic_api_key and s.writer_provider != "anthropic"),
        "anthropic_model": s.anthropic_model,
        "tts": st(vieneu_installed or s.tts_provider == "vieneu_http", s.is_demo and s.tts_provider in ("auto", "demo")),
        "tts_provider": s.tts_provider, "voice": s.vieneu_voice,
        "youtube": st(bool(s.google_client_secrets_json or (s.google_client_secrets_file and Path(s.google_client_secrets_file).exists())), s.is_demo),
        "telegram": st(bool(s.telegram_bot_token and s.allowed_chat_ids), s.is_demo),
        "pixabay": st(bool(s.pixabay_api_key), s.is_demo),
        # Pexels dừng cấp key mới → chỉ là nguồn phụ cho ai còn key cũ, thiếu key không phải lỗi
        "pexels": "DEMO" if s.is_demo else _optional(True, bool(s.pexels_api_key)),
        # ảnh AI là tuỳ chọn: thiếu key chỉ là "chưa nhập", video vẫn làm được bằng tư liệu khác
        "cloudflare": _optional(s.ai_image_provider in ("auto", "cloudflare"), bool(s.cloudflare_account_id and s.cloudflare_api_token)),
        "fal": _optional(s.ai_image_provider in ("auto", "fal"), bool(s.fal_api_key)),
        "ai_image_provider": s.ai_image_provider,
        "privacy_policy": ("Mọi video tải lên ở trạng thái RIÊNG TƯ (private). Chỉ công khai khi chủ kênh duyệt, hoặc khi bật Tự động hoàn toàn "
                           "và hết thời gian chờ mà không bấm Dừng trên Telegram."),
    }


def _optional(enabled: bool, ok: bool) -> str:
    return "OFF" if not enabled else ("CONFIGURED" if ok else "NOT_SET")


# ------------------------------------------------------------------ sources & news

class SourceIn(BaseModel):
    name: str
    domain: str
    feed_url: str | None = None
    trust_tier: int = Field(2, ge=1, le=3)
    allowed: bool = True
    blocked: bool = False


@app.get("/api/sources")
def list_sources(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    return [{k: getattr(x, k) for k in ("id", "name", "domain", "feed_url", "kind", "trust_tier", "allowed", "blocked",
                                        "last_fetched_at", "is_demo")} for x in db.scalars(select(Source))]


@app.post("/api/sources")
def add_source(body: SourceIn, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from urllib.parse import urlparse

    if body.feed_url:
        u = urlparse(body.feed_url.strip())
        if u.scheme not in ("http", "https") or not u.netloc:
            raise HTTPException(422, "URL feed phải bắt đầu bằng http:// hoặc https://")
        body.feed_url = body.feed_url.strip()
        body.domain = body.domain or u.hostname or ""
    if db.scalar(select(Source.id).where(Source.feed_url == body.feed_url, Source.feed_url.is_not(None))):
        raise HTTPException(409, "Nguồn RSS này đã có trong danh sách")
    src = Source(**body.model_dump(), kind="rss" if body.feed_url else "manual")
    db.add(src)
    audit(db, actor.name, "source.add", "source", None, domain=body.domain)
    db.commit()
    return {"id": src.id}


@app.patch("/api/sources/{sid}")
def patch_source(sid: str, body: dict = Body(...), db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    src = db.get(Source, sid)
    if src is None:
        raise HTTPException(404)
    for k in ("allowed", "blocked", "trust_tier", "feed_url", "name"):
        if k in body:
            setattr(src, k, body[k])
    if "feed_url" in body and src.kind != "fixture":
        src.kind = "rss" if (src.feed_url or "").strip() else "manual"
    audit(db, actor.name, "source.update", "source", sid, **{k: str(v) for k, v in body.items()})
    db.commit()
    return {"ok": True}


@app.post("/api/sources/scan")
def scan(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..services.ingest import run_scan, scan_writer

    s = get_settings()
    if s.is_demo:
        from ..demo import seed_demo

        seed_demo(db)
    writer, warn = scan_writer()  # thiếu key Claude vẫn quét được tin, chỉ chưa tách claim
    stats = run_scan(db, writer=writer, actor=actor.name, warnings=[warn] if warn else None)
    db.commit()
    return stats


@app.get("/api/news")
def news(pillar: str | None = None, status: str | None = None, db: Session = Depends(get_db),
         actor: Actor = Depends(current_actor)):
    q = select(NewsItem).order_by(NewsItem.score.desc(), NewsItem.fetched_at.desc())
    if pillar:
        q = q.where(NewsItem.pillar == pillar)
    if status:
        q = q.where(NewsItem.status == status)
    used = {n for (n,) in db.execute(select(Story.news_item_id))}
    return [ser_news(n) | {"has_story": n.id in used} for n in db.scalars(q.limit(200))]


@app.patch("/api/news/{nid}")
def patch_news(nid: str, body: dict = Body(...), db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    n = db.get(NewsItem, nid)
    if not n:
        raise HTTPException(404)
    if body.get("status") in ("dismissed", "research", "shortlist", "reference"):
        if body["status"] == "shortlist" and any(c.status in ("unverified", "contested") and c.is_key for c in n.claims):
            raise HTTPException(409, "Còn claim trọng yếu chưa xác minh — không thể đưa vào shortlist")
        n.status = body["status"]
    audit(db, actor.name, "news.update", "news_item", nid, status=body.get("status"))
    db.commit()
    return ser_news(n)


class ClaimPatch(BaseModel):
    status: Literal["verified", "reported", "unverified", "removed", "contested", "inference"] | None = None
    source_url: str | None = None
    editor_note: str | None = None


@app.patch("/api/claims/{cid}")
def patch_claim(cid: str, body: ClaimPatch, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    c = db.get(Claim, cid)
    if not c:
        raise HTTPException(404)
    if body.status == "verified":
        url = body.source_url or c.source_url
        if not url or not url.startswith("http"):
            raise HTTPException(409, "Xác minh thủ công cần source_url hợp lệ")
        if not body.editor_note:
            raise HTTPException(409, "Ghi chú lý do xác minh (editor_note) là bắt buộc")
        c.source_url = url
        c.verification_reason = f"Biên tập viên {actor.name} xác minh thủ công: {body.editor_note}"
    if body.status:
        c.status = body.status
    if body.editor_note:
        c.editor_note = body.editor_note
    audit(db, actor.name, "claim.update", "claim", cid, status=c.status, source_url=c.source_url or "")
    db.commit()
    return ser_claim(c)


# ------------------------------------------------------------------ stories

class StoryIn(BaseModel):
    news_item_id: str
    pillar: Literal["P1", "P2", "P3"] | None = None
    core_question: str | None = None
    editorial_notes: str = ""


@app.post("/api/stories")
def create_story(body: StoryIn, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    n = db.get(NewsItem, body.news_item_id)
    if not n:
        raise HTTPException(404, "Không tìm thấy tin")
    if n.status in ("blocked", "duplicate"):
        raise HTTPException(409, f"Tin đang ở trạng thái {n.status}: {n.block_reason or 'trùng'} — không sản xuất")
    ch = db.scalar(select(Channel).where(Channel.selected.is_(True)))
    st = Story(news_item_id=n.id, pillar=body.pillar or n.pillar or "P1", topic=n.title.replace("[DEMO] ", ""),
               core_question=body.core_question or "", editorial_notes=body.editorial_notes, mode="MANUAL",
               channel_id=ch.id if ch else None, is_demo=n.is_demo)
    db.add(st)
    audit(db, actor.name, "story.create", "story", None, news=n.id)
    db.commit()
    return ser_story(st)


@app.get("/api/stories")
def list_stories(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..workers.executor import is_running

    return [ser_story(s) | {"running": is_running(s.id)} for s in db.scalars(select(Story).order_by(Story.created_at.desc()).limit(200))]


@app.get("/api/stories/{sid}")
def get_story_detail(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    return story_detail(db, get_story(db, sid))


def _submit(st: Story, actor: Actor, stop_at: str | None = None) -> dict:
    from ..workers.executor import submit_pipeline

    return {"story_id": st.id, "submitted": submit_pipeline(st.id, actor.name, stop_at), "state": st.state}


class HoldIn(BaseModel):
    hold: bool = True


@app.post("/api/stories/{sid}/hold")
def hold_story(sid: str, body: HoldIn = Body(default=HoldIn()), db: Session = Depends(get_db),
               actor: Actor = Depends(current_actor)):
    """Dừng (hoặc cho phép lại) việc TỰ công khai có hẹn giờ của một video. Không có endpoint nào công khai trực tiếp."""
    from ..workers.autoops import hold

    st = get_story(db, sid)
    if not body.hold and actor.role != "owner":
        raise HTTPException(403, "Chỉ chủ kênh được cho phép tự công khai lại")
    return hold(db, st, actor.name, body.hold)


@app.post("/api/stories/{sid}/run")
def run_story(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Chạy tiếp tới điểm dừng kế tiếp (chờ duyệt script / chờ bấm upload / hoàn tất). Chủ kênh bấm → app tự xử lý lại từ đầu."""
    st = get_story(db, sid)
    if st.auto_heal_attempts:
        st.auto_heal_attempts = 0
        db.commit()
    return _submit(st, actor)


class DismissIn(BaseModel):
    note: str | None = None


@app.post("/api/stories/{sid}/dismiss")
def dismiss_story(sid: str, body: DismissIn = Body(default=DismissIn()), db: Session = Depends(get_db),
                  actor: Actor = Depends(current_actor)):
    """Bỏ một video đang dừng (Cần người xử lý / Lỗi) → REJECTED; tin gốc không bị Autopilot chọn lại. Không đụng YouTube."""
    from ..models import ReviewEvent
    from ..state_machine import InvalidTransition, StoryState
    from ..workers.executor import is_running
    from ..workers.jobs import transition

    from ..services.next_steps import STOP_STATES

    st = get_story(db, sid)
    if st.state not in STOP_STATES:
        raise HTTPException(409, f"Chỉ bỏ được video đang dừng hoặc lỗi (hiện: {st.state}). Video đã tải lên thì dùng nút Loại ở trang Duyệt.")
    if is_running(st.id):
        raise HTTPException(409, "Video đang chạy, đợi chạy xong rồi mới bỏ được")
    try:
        transition(db, st, StoryState.REJECTED, actor.name, body.note or "Chủ kênh bỏ video")
    except InvalidTransition:
        raise HTTPException(409, f"Không bỏ được video ở trạng thái {st.state} (chỉ bỏ được video đang dừng hoặc lỗi; "
                                 "video đã tải lên thì dùng nút Loại ở trang Duyệt)") from None
    db.add(ReviewEvent(story_id=st.id, action="dismissed", actor=actor.name, via="dashboard", note=body.note))
    if st.news_item is not None and st.news_item.status == "shortlist":
        st.news_item.status = "dismissed"
    audit(db, actor.name, "story.dismissed", "story", st.id, note=body.note or "")
    db.commit()
    return {"story_id": st.id, "state": st.state}


@app.post("/api/stories/{sid}/research")
def research(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    st = get_story(db, sid)
    if st.state not in (S.DISCOVERED.value, S.RESEARCHING.value, S.FACT_CHECK_PENDING.value, S.NEEDS_REVIEW.value):
        raise HTTPException(409, f"Không thể research ở trạng thái {st.state}")
    return _submit(st, actor, stop_at=S.SCRIPT_DRAFT.value)


@app.post("/api/stories/{sid}/generate-script")
def generate_script(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..providers import Providers
    from ..workers.jobs import script_job

    st = get_story(db, sid)
    if st.state != S.SCRIPT_DRAFT.value:
        if st.state in (S.DISCOVERED.value, S.RESEARCHING.value, S.FACT_CHECK_PENDING.value):
            return _submit(st, actor, stop_at=S.SCRIPT_APPROVED_FOR_RENDER.value)
        raise HTTPException(409, f"Sinh script mới chỉ ở SCRIPT_DRAFT (hiện {st.state})")
    from ..services import web_claude as wc

    if wc.on(st):  # Claude web: không gọi API — soạn prompt để chủ kênh dán vào claude.ai
        req = wc.request(db, st)
        db.commit()
        return {"qa_passed": False, "waiting_web": True, "web_request": wc.ser(db, req)}
    try:
        res = script_job(db, st, Providers())
    except GateBlocked as e:
        db.commit()
        return {"qa_passed": False, "reasons": e.reasons, "story": ser_story(st)}
    db.commit()
    return {"qa_passed": True, **res}


class ScriptPatch(BaseModel):
    spoken_script: str | None = None
    selected_title_index: int | None = Field(None, ge=0, le=2)
    title_options: list[dict] | None = None
    rewrite_paragraph_index: int | None = None
    rewrite_instruction: str | None = None
    change_note: str = "Biên tập viên chỉnh sửa"


@app.patch("/api/scripts/{svid}")
def patch_script(svid: str, body: ScriptPatch, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Mọi chỉnh sửa tạo version mới (immutable). Story quay về SCRIPT_DRAFT, cần duyệt lại."""
    from ..providers import Providers
    from ..services.script_qa import paragraphs
    from ..workers.jobs import latest_pack, save_script_version
    from ..workers.orchestrator import transition

    sv = db.get(ScriptVersion, svid)
    if not sv:
        raise HTTPException(404)
    st = db.get(Story, sv.story_id)
    if st.state in {x.value for x in (S.UPLOADING, S.UPLOADED_PRIVATE, S.TELEGRAM_NOTIFIED, S.EDITOR_REVIEW, S.APPROVED_PRIVATE,
                                      S.REVISION_REQUESTED, S.REJECTED, S.PUBLISHED_MANUALLY_OBSERVED)}:
        raise HTTPException(409, "Video đã upload private — hãy dùng 'Yêu cầu sửa' để tạo phiên bản mới")
    content = dict(sv.content)
    if body.rewrite_paragraph_index is not None:
        paras = paragraphs(content["spoken_script"])
        if not 0 <= body.rewrite_paragraph_index < len(paras):
            raise HTTPException(400, "Chỉ số đoạn không hợp lệ")
        from ..workers.jobs import record_cost

        w = Providers().get_writer()
        rp = latest_pack(db, st)
        db.commit()  # nhả khoá ghi trước khi gọi AI (Ban Tài chính cần ghi sổ cái)
        new_p, usage = w.rewrite_paragraph({"pillar": st.pillar, "research_pack": rp.content, "core_question": st.core_question,
                                            "story_id": st.id},
                                           paras[body.rewrite_paragraph_index], body.rewrite_instruction or "viết gọn hơn")
        record_cost(db, st, "RewriteParagraph", usage, w.is_demo)
        teaser = content.get("closing_teaser", "")
        paras[body.rewrite_paragraph_index] = new_p
        content["spoken_script"] = "\n\n".join(paras)
        if teaser and not content["spoken_script"].rstrip().endswith(teaser):
            content["closing_teaser"] = paras[-1].split(". ")[-1]
    if body.spoken_script is not None:
        content["spoken_script"] = body.spoken_script
    if body.title_options is not None:
        content["title_options"] = body.title_options
    if body.selected_title_index is not None:
        content["selected_title_index"] = body.selected_title_index
    if st.state != S.SCRIPT_DRAFT.value:
        transition(db, st, S.SCRIPT_DRAFT, actor.name, "Chỉnh sửa kịch bản")
    st.script_approved_by = None
    try:
        res = save_script_version(db, st, content, created_by=actor.name, model=None, is_demo=sv.is_demo, change_note=body.change_note)
        ok, reasons = True, []
    except GateBlocked as e:
        ok, reasons, res = False, e.reasons, {}
    audit(db, actor.name, "script.edit", "script_version", st.current_script_version_id)
    db.commit()
    return {"qa_passed": ok, "reasons": reasons, "script_version_id": st.current_script_version_id, **res}


@app.post("/api/scripts/{svid}/approve")
def approve_script(svid: str, force: bool = False, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Duyệt kịch bản hiện hành. `force=true`: chủ kênh bỏ qua Script QA cho riêng bản này (ghi nhật ký)."""
    from ..workers.orchestrator import transition

    sv = db.get(ScriptVersion, svid)
    if not sv:
        raise HTTPException(404)
    st = db.get(Story, sv.story_id)
    if st.current_script_version_id != sv.id:
        raise HTTPException(409, "Chỉ duyệt được bản hiện hành")
    if not sv.qa_passed:
        from ..workers.jobs import _override_script

        if not _override_script(sv, by=f"{actor.name} (bấm Bỏ qua kiểm tra)", force=force):
            raise HTTPException(409, "Script QA chưa đạt" if not force else "Kịch bản rỗng — không thể bỏ qua kiểm tra")
        audit(db, actor.name, "script.qa_override", "script_version", sv.id)
    if st.state == S.NEEDS_REVIEW.value:
        transition(db, st, S.SCRIPT_DRAFT, actor.name, "Biên tập viên xử lý")
    st.script_approved_by = actor.name
    audit(db, actor.name, "script.approve", "script_version", sv.id)
    if not sv.is_demo:
        from ..agents import learning

        learning.on_script_approved(db, st, sv)  # bản đã duyệt → ví dụ mẫu cho các phòng ban
    db.commit()
    return _submit(st, actor)


@app.post("/api/stories/{sid}/tts")
def tts(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    st = get_story(db, sid)
    if st.state not in (S.SCRIPT_APPROVED_FOR_RENDER.value, S.SCRIPT_DRAFT.value, S.NEEDS_REVIEW.value, S.FAILED_RETRYABLE.value):
        raise HTTPException(409, f"TTS không khả dụng ở {st.state}")
    return _submit(st, actor, stop_at=S.TTS_DONE.value)


@app.post("/api/stories/{sid}/tts/sample")
def tts_sample(sid: str, voice: str | None = None, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..providers import get_tts
    from ..services.tts.base import chunk_script
    from ..services.tts.pipeline import make_sample
    from ..workers.jobs import current_script, get_setting, story_dir

    s = get_settings()
    st = get_story(db, sid)
    sv = current_script(db, st)
    v = voice or get_setting(db, "voice", s.vieneu_voice)
    out = story_dir(st) / "sample_30s.wav"
    m = make_sample(chunk_script(sv.spoken_script), get_tts(), v, out, s.artifacts_dir / "_tts_cache")
    return {"duration": m.duration, "voice": v, "url": media_url(st.id, "sample")}


@app.get("/api/voices")
def voices(actor: Actor = Depends(current_actor)):
    from ..providers import get_tts

    try:
        t = get_tts()
        return {"provider": t.name, "is_demo": t.is_demo, "voices": t.list_voices(),
                "notice": getattr(t, "NOTICE", None) if t.is_demo else None}
    except BlockedByCredentials as e:
        from ..services.tts.adapters import VIENEU_V3TURBO_PRESETS

        return {"provider": "unavailable", "error": str(e), "voices": [{"label": v, "voice_id": v} for v in VIENEU_V3TURBO_PRESETS]}


@app.get("/api/voices/test-audio")
def voice_test_audio(t: str = Query(...)):
    if not verify_link("media", "tts-test", t):
        raise HTTPException(403, "Link hết hạn hoặc không hợp lệ")
    p = get_settings().artifacts_dir / "_tts_test" / "test.wav"
    if not p.exists():
        raise HTTPException(404, "Chưa có câu đọc thử — bấm 'Kiểm tra' ở mục Giọng đọc")
    return FileResponse(p, media_type="audio/wav", headers={"Cache-Control": "no-store"})


class ThumbPreviewIn(BaseModel):
    title: str = Field("Sạc miễn phí đến 2027: người mua xe điện được lợi thật hay có bẫy?", max_length=200)
    prompt: str | None = Field(None, max_length=4000)  # prompt đang gõ (chưa lưu); None = prompt đã lưu


@app.post("/api/thumbnail/preview")
def thumbnail_preview(body: ThumbPreviewIn = Body(default=ThumbPreviewIn()), db: Session = Depends(get_db),
                      actor: Actor = Depends(require_owner)):
    """Tạo thử thumbnail A/B theo prompt mẫu (tab Thiết lập → Thumbnail). Ảnh AI tốn 1 lượt Cloudflare (miễn phí) hoặc ~0,003 USD fal."""
    import time as _t

    from ..config import reset_settings_cache
    from ..providers import get_writer
    from ..services import thumbnail as th

    reset_settings_cache()
    s = get_settings()
    brain = None
    if not s.is_demo:
        try:
            brain = getattr(get_writer(s), "brain", None)
        except Exception:  # noqa: BLE001 — chưa có Claude: vẫn tạo thử được bằng prompt mẫu
            brain = None
    brief = th.make_brief(title=body.title, topic=body.title, scene_en="electric car at a busy charging station at night",
                          pillar="P1", brain=brain, template=body.prompt)
    out = s.artifacts_dir / "_thumb_test"
    bg, note = th.ai_background(brief, s.artifacts_dir / "_ai_cache", db, None, seed=int(_t.time()) % 100000)
    brand = s.channel_brand or "Vựa Tin 365"
    from ..services.media import mascot as ms

    stick = {v: ms.sticker(pose, 560) for v, pose in ms.THUMB_POSES.items()} if ms.choice() != "tat" else {}
    for v in ("A", "B"):
        th.make_thumbnail(out / f"preview_{v}.jpg", body.title, bg, v, False, False, mascot=stick.get(v), headline=brief["headline"],
                          highlight=brief["highlight"], brand=brand, ai_label=bool(bg))
    tok = sign_link("media", "thumb-test", 3600)
    stamp = int(_t.time())
    return {"brief": brief, "ai_background": bool(bg), "note": None if bg else note,
            "images": [f"/api/thumbnail/preview-image?v={v}&t={tok}&s={stamp}" for v in ("A", "B")]}


# ------------------------------------------------------------------ linh vật dẫn chuyện (media/mascot.py)

def _mascot_url(kind: str, pose: str) -> str:
    import time as _t

    return f"/api/mascot/image?k={kind}&pose={pose}&t={sign_link('media', f'mascot/{kind}/{pose}', 3600)}&s={int(_t.time())}"


@app.get("/api/mascot")
def mascot_info(actor: Actor = Depends(current_actor)):
    from ..services.media import mascot as ms

    custom = ms.custom_poses()
    return {"choice": ms.choice(), "poses": ms.POSE_LABEL,
            "designs": [{"key": k, "name": v, "preview": _mascot_url(k, "sheet")} for k, v in ms.DESIGNS.items()],
            "custom": {p: _mascot_url("rieng", p) for p in custom},
            "custom_ready": "neutral" in custom}


@app.get("/api/mascot/image")
def mascot_image(k: str = Query(...), pose: str = Query(...), t: str = Query(...)):
    from ..services.media import mascot as ms

    if not verify_link("media", f"mascot/{k}/{pose}", t):
        raise HTTPException(403, "Link hết hạn hoặc không hợp lệ")
    if k in ms.DESIGNS and pose == "sheet":
        p = ms.preview_sheet(get_settings().artifacts_dir / "_mascot" / f"sheet_{k}.jpg", k) \
            if not (get_settings().artifacts_dir / "_mascot" / f"sheet_{k}.jpg").exists() \
            else get_settings().artifacts_dir / "_mascot" / f"sheet_{k}.jpg"
    elif k == "rieng" and pose in ms.POSES:
        p = ms.custom_poses().get(pose)
    else:
        p = None
    if not p or not Path(p).exists():
        raise HTTPException(404, "Không có ảnh")
    return FileResponse(p, headers={"Cache-Control": "no-store"})


@app.post("/api/mascot/upload/{pose}")
async def mascot_upload(pose: str, request: Request, actor: Actor = Depends(require_owner)):
    """Tải ảnh PNG nền trong suốt một tư thế của linh vật riêng (bắt buộc 'neutral'; thiếu tư thế khác thì dùng 'neutral')."""
    import io

    from PIL import Image

    from ..services.media import mascot as ms

    if pose not in ms.POSES:
        raise HTTPException(400, f"Tư thế phải là một trong: {', '.join(ms.POSES)}")
    form = await request.form()
    f = form.get("file")
    if f is None or not hasattr(f, "read"):
        raise HTTPException(400, "Chưa chọn file ảnh")
    raw = await f.read()
    if len(raw) > 15 * 1024 * 1024:
        raise HTTPException(400, "Ảnh quá lớn (tối đa 15 MB)")
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGBA")
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "Không đọc được ảnh — hãy dùng PNG nền trong suốt")
    alpha = im.getchannel("A")
    if alpha.getextrema()[0] == 255:
        raise HTTPException(400, "Ảnh không có nền trong suốt — hãy xuất PNG nền trong suốt (transparent) để nhân vật không bị khung")
    box = alpha.point(lambda v: 255 if v > 8 else 0).getbbox()
    if box:
        im = im.crop(box)
    if im.height > 1000:
        im = im.resize((max(1, int(im.width * 1000 / im.height)), 1000), Image.LANCZOS)
    # đặt vào khung cố định tỉ lệ 600×720 (chân chạm đáy, căn giữa) → mọi tư thế cùng cỡ
    k = min(560 / im.width, 680 / im.height)
    im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
    canvas = Image.new("RGBA", (ms.CW, ms.CH), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((ms.CW - im.width) // 2, ms.CH - im.height - 10))
    d = ms.custom_dir()
    d.mkdir(parents=True, exist_ok=True)
    canvas.save(d / f"{pose}.png")
    from ..db import SessionLocal

    with SessionLocal() as db:
        audit(db, actor.name, "mascot.upload", "mascot", pose)
        db.commit()
    return {"ok": True, "pose": pose, "url": _mascot_url("rieng", pose)}


@app.delete("/api/mascot/custom/{pose}")
def mascot_delete(pose: str, actor: Actor = Depends(require_owner)):
    from ..services.media import mascot as ms

    if pose not in ms.POSES:
        raise HTTPException(400, "Tư thế không hợp lệ")
    (ms.custom_dir() / f"{pose}.png").unlink(missing_ok=True)
    return {"ok": True}


@app.get("/api/thumbnail/preview-image")
def thumbnail_preview_image(v: Literal["A", "B"] = Query("A"), t: str = Query(...)):
    if not verify_link("media", "thumb-test", t):
        raise HTTPException(403, "Link hết hạn hoặc không hợp lệ")
    p = get_settings().artifacts_dir / "_thumb_test" / f"preview_{v}.jpg"
    if not p.exists():
        raise HTTPException(404, "Chưa có ảnh tạo thử")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class ThumbRegenIn(BaseModel):
    upload: bool = False  # tạo xong đặt luôn lên video trên YouTube
    variant: int = Field(0, ge=0, le=1)  # 0 = ảnh A (nền AI), 1 = ảnh B (nền từ video)


@app.post("/api/stories/{sid}/thumbnail/regenerate")
def thumbnail_regenerate(sid: str, body: ThumbRegenIn = Body(default=ThumbRegenIn()), db: Session = Depends(get_db),
                         actor: Actor = Depends(require_owner)):
    """Thiết kế lại thumbnail A/B (góc nhìn khác bản cũ, chuẩn CTR). Chỉ đổi ảnh — không đổi tiêu đề, mô tả, quyền riêng tư."""
    from ..agents.thumb_ctr import story_ctr
    from ..services import thumbnail_refresh as tr

    st = get_story(db, sid)
    m = story_ctr(db, sid) or {}
    res = tr.regenerate(db, st, actor=actor.name, reason="Chủ kênh bấm tạo lại", upload=body.upload, variant=body.variant,
                        ctr_pct=m.get("ctr_pct"), impressions=m.get("impressions"))
    db.commit()
    return res


# ------------------------------------------------------------------ Claude web (chủ kênh dán prompt vào claude.ai)

@app.get("/api/claude-web")
def claude_web_list(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Video đang chờ bài từ Claude web (kèm prompt) + 20 lần dán gần nhất."""
    from ..models import WebScriptRequest
    from ..services import web_claude as wc

    s = get_settings()
    done = list(db.scalars(select(WebScriptRequest).where(WebScriptRequest.status.in_(["done", "cancelled"]))
                           .order_by(WebScriptRequest.created_at.desc()).limit(20)))
    preparing = list(db.scalars(select(WebScriptRequest).where(WebScriptRequest.status.in_(["preparing", "failed"]))
                                .order_by(WebScriptRequest.created_at.desc()).limit(20)))
    return {"enabled": wc.on(), "mode": s.script_writer, "is_demo": s.is_demo, "telegram": bool(s.telegram_bot_token and s.allowed_chat_ids),
            "claude_url": wc.CLAUDE_URL, "waiting": [wc.ser(db, r, with_prompt=True) for r in wc.waiting(db)],
            "recent": [wc.ser(db, r) for r in done], "preparing": [wc.ser(db, r) for r in preparing]}


@app.get("/api/storage")
def storage_usage(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Dung lượng dữ liệu video trên máy + số video sắp được dọn."""
    from ..services.storage import usage

    return usage(db)


@app.post("/api/storage/cleanup")
def storage_cleanup_now(db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Dọn ngay: video đã lên kênh quá hạn + kho đệm lâu không dùng."""
    from ..services.storage import cleanup

    res = cleanup(db, force=True)
    audit(db, actor.name, "storage.cleanup", "system", None, stories=res.get("stories"), freed=res.get("freed_bytes"))
    db.commit()
    return res


class OwnEssayIn(BaseModel):
    essay: str = Field(..., min_length=50, max_length=200_000)
    title: str = Field("", max_length=100)
    topic: str = Field("", max_length=400)
    pillar: Literal["auto", "P1", "P2", "P3"] = "auto"
    visual_style: Literal["auto", "stock", "hoat_hinh", "giai_thich"] = "auto"  # auto = theo Thiết lập


@app.get("/api/own-essay")
def own_essay_list(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Video làm từ bài luận chủ kênh dán sẵn (mới nhất trước)."""
    from ..services import own_essay

    return {"recent": own_essay.recent(db), "min_words": own_essay.estimate("")["min_words"],
            "visual_style": get_settings().visual_style,
            "words_per_second": own_essay.WORDS_PER_SECOND}


@app.post("/api/own-essay")
def own_essay_create(body: OwnEssayIn, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Bài luận có sẵn → video: lưu làm kịch bản (không gọi AI viết), làm giọng đọc, hình ảnh, dựng, tải RIÊNG TƯ."""
    from ..services import own_essay

    try:
        return own_essay.create(db, body.essay, title=body.title, topic=body.topic,
                                pillar=None if body.pillar == "auto" else body.pillar, actor=actor.name,
                                style=None if body.visual_style == "auto" else body.visual_style)
    except own_essay.EssayError as e:
        raise HTTPException(400, str(e)) from None


class TopicIn(BaseModel):
    topic: str = Field(..., min_length=4, max_length=400)
    notes: str = Field("", max_length=8000)
    pillar: Literal["auto", "P1", "P2", "P3"] = "auto"
    web_research: bool = True
    visual_style: Literal["auto", "stock", "hoat_hinh", "giai_thich"] = "auto"


@app.post("/api/claude-web/topic")
def claude_web_topic(body: TopicIn, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Chủ kênh nhập chủ đề → app tìm tư liệu, soạn prompt Claude web (chạy nền ~1–3 phút) → chờ dán bài → làm video."""
    from ..services import topic_video, web_claude as wc

    try:
        req = topic_video.create(db, body.topic, notes=body.notes, pillar=None if body.pillar == "auto" else body.pillar,
                                 web_research=body.web_research, actor=actor.name, via="web",
                                 style=None if body.visual_style == "auto" else body.visual_style)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    topic_video.start(req.id)
    return wc.ser(db, req)


@app.post("/api/claude-web/{rid}/retry")
def claude_web_retry(rid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Soạn lại prompt cho chủ đề tự nhập bị lỗi (vd. mất mạng khi tìm tư liệu)."""
    from ..models import WebScriptRequest
    from ..services import topic_video

    req = db.get(WebScriptRequest, rid)
    if req is None or req.status not in ("preparing", "failed"):
        raise HTTPException(404, "Không có yêu cầu cần soạn lại")
    req.status, req.error = "preparing", None
    db.commit()
    return {"queued": topic_video.start(req.id)}


class ClaudeWebAnswerIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=400_000)


@app.post("/api/claude-web/{rid}/answer")
def claude_web_answer(rid: str, body: ClaudeWebAnswerIn, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Chủ kênh dán câu trả lời của Claude web → lưu kịch bản, làm video tiếp."""
    from ..models import WebScriptRequest
    from ..services import web_claude as wc

    req = db.get(WebScriptRequest, rid)
    if req is None:
        raise HTTPException(404, "Không tìm thấy yêu cầu")
    try:
        return wc.submit(db, req, body.text, actor=actor.name, via="web")
    except wc.AnswerError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/claude-web/{rid}/cancel")
def claude_web_cancel(rid: str, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Huỷ yêu cầu (vd. muốn để Claude API viết): video quay về chạy lại theo cài đặt hiện tại."""
    from ..models import WebScriptRequest
    from ..services import web_claude as wc

    req = db.get(WebScriptRequest, rid)
    if req is None or req.status not in ("waiting", "failed", "preparing"):
        raise HTTPException(404, "Không có yêu cầu đang chờ")
    wc.cancel(db, req, actor.name)
    st = db.get(Story, req.story_id)
    st.blockers = [b for b in (st.blockers or []) if not b.startswith(wc.WAIT_NOTE)]
    from ..services.topic_video import is_topic

    if is_topic(st.news_item):  # chủ đề tự nhập: huỷ = bỏ luôn video này
        from ..state_machine import InvalidTransition
        from ..workers.orchestrator import transition

        try:
            transition(db, st, S.REJECTED, actor.name, "Chủ kênh huỷ chủ đề tự nhập")
        except InvalidTransition:  # video chưa dựng gì (đang ở bước kịch bản): bỏ thẳng, không tính vào chỉ tiêu ngày
            st.state, st.resume_state = S.REJECTED.value, None
            audit(db, actor.name, "story.dismissed", "story", st.id, note="Huỷ chủ đề tự nhập")
    db.commit()
    return {"ok": True}


@app.post("/api/stories/{sid}/claude-web")
def claude_web_request(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Soạn (lại) prompt Claude web cho video đang ở bước kịch bản, kể cả khi đang dùng Claude API."""
    from ..services import web_claude as wc

    st = get_story(db, sid)
    if st.state not in (S.SCRIPT_DRAFT.value, S.NEEDS_REVIEW.value):
        raise HTTPException(409, f"Chỉ soạn prompt ở bước kịch bản (hiện {st.state})")
    if st.is_demo:
        raise HTTPException(409, "Video DEMO dùng bộ viết DEMO")
    req = wc.request(db, st)
    db.commit()
    return wc.ser(db, req, with_prompt=True)


class TitlePickIn(BaseModel):
    index: int = Field(..., ge=0, le=2)


@app.post("/api/stories/{sid}/seo/title")
def seo_pick_title(sid: str, body: TitlePickIn, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Chủ kênh chọn tiêu đề khác trong 3 phương án. Chưa tải lên: dùng khi tải lên. Đã tải lên: đổi trên YouTube Studio."""
    st = get_story(db, sid)
    r = db.get(Render, st.current_render_id) if st.current_render_id else None
    v = db.scalar(select(SEOVariant).where(SEOVariant.render_id == r.id).order_by(SEOVariant.created_at.desc())) if r else None
    if v is None:
        raise HTTPException(409, "Video chưa có SEO (chưa dựng xong)")
    if body.index >= len(v.title_options or []):
        raise HTTPException(400, "Không có tiêu đề này")
    old = v.selected_index
    v.selected_index = body.index
    audit(db, actor.name, "seo.title_pick", "story", sid, old=old, new=body.index, title=v.title_options[body.index]["title"])
    uploaded = db.scalar(select(YouTubeUpload).where(YouTubeUpload.story_id == sid, YouTubeUpload.youtube_video_id.is_not(None)))
    db.commit()
    return {"selected_index": v.selected_index, "title": v.title_options[body.index]["title"],
            "note": "Video đã lên YouTube: tiêu đề mới chỉ lưu trong app — đổi trên YouTube Studio để áp dụng." if uploaded
            else "Sẽ dùng tiêu đề này khi tải lên."}


class ThumbUploadIn(BaseModel):
    index: int = Field(0, ge=0, le=1)


@app.post("/api/stories/{sid}/thumbnail/upload")
def thumbnail_upload(sid: str, body: ThumbUploadIn = Body(default=ThumbUploadIn()), db: Session = Depends(get_db),
                     actor: Actor = Depends(require_owner)):
    """Đặt ảnh A hoặc B đang có lên video trên YouTube (video chưa tải lên → chọn ảnh này để dùng khi tải lên)."""
    from ..services import thumbnail_refresh as tr

    st = get_story(db, sid)
    res = tr.upload_existing(db, st, actor=actor.name, index=body.index, reason="Chủ kênh chọn ảnh")
    db.commit()
    return res


@app.get("/api/thumbnails/ctr")
def thumbnails_ctr(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..agents.thumb_ctr import last_run

    s = get_settings()
    return {"last": last_run(db), "config": {k: getattr(s, k) for k in (
        "thumb_ctr_watch", "thumb_ctr_threshold_pct", "thumb_ctr_min_impressions", "thumb_ctr_cooldown_days",
        "thumb_ctr_max_changes", "thumb_ctr_max_per_run")}}


@app.post("/api/thumbnails/ctr/run")
def thumbnails_ctr_run(db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Chạy agent CTR ngay: đọc CTR từng video, video dưới ngưỡng → thumbnail mới được đặt lên YouTube."""
    from ..agents.thumb_ctr import ctr_watch

    return ctr_watch(db, actor=actor.name)


@app.get("/api/golden-hours")
def golden_hours_get(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Agent Giờ vàng: điểm từng giờ trong tuần, giờ sẽ chọn nếu một video xong bây giờ, các video đang hẹn giờ công khai."""
    from ..agents.golden_hours import overview

    return overview(db)


@app.post("/api/golden-hours/run")
def golden_hours_run(db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Nghiên cứu lại giờ vàng ngay từ số liệu kênh hiện có."""
    from ..agents.golden_hours import learn, overview

    learn(db, actor=actor.name)
    return overview(db)


@app.post("/api/stories/{sid}/assets/search")
def assets_search(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..providers import Providers
    from ..workers.jobs import media_job

    st = get_story(db, sid)
    res = media_job(db, st, Providers())
    db.commit()
    return res


class AssetPatch(BaseModel):
    review_status: Literal["approved", "rejected"]
    license_name: str | None = None
    license_url: str | None = None
    allowed_commercial: bool | None = None
    attribution_text: str | None = None
    permission_proof: str | None = None
    note: str | None = None


@app.patch("/api/assets/{aid}")
def patch_asset(aid: str, body: AssetPatch, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..models import AssetLicense
    from ..services.media.license_gate import evaluate

    a = db.get(Asset, aid)
    if not a:
        raise HTTPException(404)
    lic = a.license or AssetLicense()
    for k in ("license_name", "license_url", "allowed_commercial", "attribution_text", "permission_proof"):
        if getattr(body, k) is not None:
            setattr(lic, k, getattr(body, k))
    a.license = lic
    if body.review_status == "approved":
        dec = evaluate({"provider": a.provider, "license_name": lic.license_name, "allowed_commercial": lic.allowed_commercial,
                        "attribution_required": lic.attribution_required, "attribution_text": lic.attribution_text,
                        "permission_proof": lic.permission_proof, "source_url": a.source_url})
        if dec.status != "approved":
            raise HTTPException(409, f"Không thể duyệt: {dec.reason}")
    a.review_status = body.review_status
    a.rejection_reason = body.note if body.review_status == "rejected" else None
    audit(db, actor.name, f"asset.{body.review_status}", "asset", aid, note=body.note or "")
    db.commit()
    return {"ok": True, "review_status": a.review_status}


@app.post("/api/stories/{sid}/render")
def render(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    st = get_story(db, sid)
    if st.state not in (S.TTS_DONE.value, S.ASSETS_READY.value, S.RENDERING.value, S.NEEDS_REVIEW.value, S.FAILED_RETRYABLE.value,
                        S.FAILED_PERMANENT.value):
        raise HTTPException(409, f"Render không khả dụng ở {st.state}")
    return _submit(st, actor, stop_at=S.QA_PENDING.value)


@app.post("/api/stories/{sid}/qa")
def qa(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    st = get_story(db, sid)
    if st.state not in (S.QA_PENDING.value, S.NEEDS_REVIEW.value):
        raise HTTPException(409, f"QA không khả dụng ở {st.state}")
    return _submit(st, actor, stop_at=S.READY_TO_UPLOAD.value)


@app.post("/api/stories/{sid}/upload-private")
def upload_private(sid: str, confirm_private: bool = Body(..., embed=True), db: Session = Depends(get_db),
                   actor: Actor = Depends(require_owner)):
    """Tải lên YouTube ở trạng thái RIÊNG TƯ (idempotent). Không có tham số privacy — luôn 'private'."""
    from ..workers.jobs import upload_gate

    if confirm_private is not True:
        raise HTTPException(400, "Phải xác nhận upload ở chế độ RIÊNG TƯ")
    st = get_story(db, sid)
    if st.state in {x.value for x in (S.UPLOADED_PRIVATE, S.TELEGRAM_NOTIFIED, S.EDITOR_REVIEW, S.APPROVED_PRIVATE)}:
        up = db.scalar(select(YouTubeUpload).where(YouTubeUpload.story_id == st.id))
        return {"already_uploaded": True, "youtube_video_id": up.youtube_video_id if up else None, "privacy": "private"}
    st.upload_requested_by = actor.name
    if st.state == S.READY_TO_UPLOAD.value:
        reasons = upload_gate(db, st)
        reasons = [r for r in reasons if not r.startswith("freshness_check")]  # pipeline sẽ tự chạy lại freshness
        if reasons:
            db.rollback()
            raise HTTPException(409, {"message": "Gate chặn upload", "reasons": reasons})
    audit(db, actor.name, "upload_private.requested", "story", sid)
    db.commit()
    ch = db.get(Channel, st.channel_id) if st.channel_id else None
    return _submit(st, actor) | {"privacy": "private", "channel": ch.title if ch else None}


@app.post("/api/stories/{sid}/review")
def review(sid: str, action: Literal["approve", "request_revision", "reject"] = Body(..., embed=True),
           note: str | None = Body(None, embed=True), db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Duyệt/đòi sửa/loại — KHÔNG thay đổi privacy trên YouTube."""
    from ..workers.jobs import apply_review

    st = get_story(db, sid)
    res = apply_review(db, st, action, actor.name, "dashboard", note)
    db.commit()
    return res


@app.post("/api/stories/{sid}/refresh-status")
def refresh_status(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..providers import Providers
    from ..workers.jobs import refresh_status_job

    st = get_story(db, sid)
    res = refresh_status_job(db, st, Providers())
    db.commit()
    return res | {"state": st.state}


@app.get("/api/stories/{sid}/preview")
def preview(sid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    st = get_story(db, sid)
    if not st.current_render_id:
        raise HTTPException(404, "Chưa có bản dựng")
    return {"preview_url": media_url(sid, "preview"), "video_url": media_url(sid, "video"),
            "review_link": f"/api/review/{sid}?t={sign_link('review', sid)}"}


# ------------------------------------------------------------------ media (signed)

def _media_path(db: Session, st: Story, kind: str) -> Path:
    from ..workers.jobs import story_dir

    r = db.get(Render, st.current_render_id) if st.current_render_id else None
    sv = db.get(ScriptVersion, st.current_script_version_id) if st.current_script_version_id else None
    if kind == "video" and r:
        return Path(r.path)
    if kind == "preview" and r:
        return Path(r.preview_path)
    if kind == "srt" and r:
        return Path(r.subtitle_srt_path)
    if kind == "timeline" and r:  # timeline DaVinci Resolve / Kdenlive (director/timeline.py)
        return Path(r.path).parent / "timeline.otio"
    if kind.startswith("thumbnail_") and r:
        return Path(r.thumbnail_paths[int(kind.split("_")[1])])
    if kind == "audio" and sv:
        return story_dir(st) / f"audio_v{sv.version}" / "narration.wav"
    if kind == "sample":
        return story_dir(st) / "sample_30s.wav"
    if kind.startswith("segment_") and sv:
        t = db.scalar(select(TTSSegment).where(TTSSegment.script_version_id == sv.id, TTSSegment.idx == int(kind.split("_")[1])))
        if t:
            return Path(t.path)
    if kind == "contact_sheet" and sv:
        return story_dir(st) / f"scenes_v{sv.version}" / "contact_sheet.jpg"
    if kind.startswith("scene_") and sv:
        sc = db.scalar(select(Scene).where(Scene.story_id == st.id, Scene.script_version_id == sv.id, Scene.idx == int(kind.split("_")[1])))
        if sc:
            return Path(sc.image_path)
    raise HTTPException(404)


@app.get("/api/media/{sid}/{kind}")
def media(sid: str, kind: str, t: str = Query(...), db: Session = Depends(get_db)):
    if not verify_link("media", f"{sid}/{kind}", t):
        raise HTTPException(403, "Link hết hạn hoặc không hợp lệ")
    p = _media_path(db, get_story(db, sid), kind)
    root = get_settings().artifacts_dir.resolve()
    if not p.exists() or root not in p.resolve().parents:
        raise HTTPException(404)
    return FileResponse(p)


@app.get("/api/review/{sid}", response_class=HTMLResponse)
def review_page(sid: str, t: str = Query(...), db: Session = Depends(get_db)):
    """Trang preview có ký (link gửi Telegram). Chỉ xem — không có nút công khai."""
    if not verify_link("review", sid, t):
        raise HTTPException(403, "Link xem trước hết hạn hoặc không hợp lệ")
    d = story_detail(db, get_story(db, sid))
    e = html.escape
    claims = "".join(f"<li><b>{e(c['claim_key'])}</b> [{e(c['status'])}] {e(c['text'])} — <a href='{e(c['source_url'] or '#')}'>{e(c['source_url'] or 'thiếu nguồn')}</a></li>"
                     for c in (d["news"] or {}).get("claims", []))
    seo_ = d.get("seo") or {}
    title = seo_.get("title_options", [{}])[seo_.get("selected_index", 0)].get("title", d["topic"]) if seo_ else d["topic"]
    up = (d["uploads"] or [{}])[0]
    demo = "<p style='color:#e74c3c'><b>DEMO — dữ liệu giả lập, không có upload thật</b></p>" if d["is_demo"] else ""
    vid = f"<video controls width='100%' src='{e(d['render']['preview_url'])}'></video>" if d.get("render") else ""
    return f"""<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Xem trước: {e(title)}</title><body style="font-family:sans-serif;max-width:900px;margin:auto;padding:16px;background:#0c1421;color:#eef">
{demo}<h2>{e(title)}</h2><p>Trạng thái: <b>{e(d['state'])}</b> · YouTube: <b>RIÊNG TƯ</b> · ID: {e(str(up.get('youtube_video_id')))}</p>
{vid}<h3>Mô tả</h3><pre style="white-space:pre-wrap">{e(seo_.get('description', ''))}</pre><h3>Claim & nguồn</h3><ul>{claims}</ul>
<p>Việc công khai chỉ thực hiện thủ công trên YouTube Studio.</p></body></html>"""


# ------------------------------------------------------------------ jobs, settings, channels

@app.get("/api/jobs/{jid}")
def job(jid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    j = db.get(Job, jid)
    if not j:
        raise HTTPException(404)
    return {k: getattr(j, k) for k in ("id", "story_id", "job_type", "idempotency_key", "status", "attempts", "max_attempts",
                                       "output", "error", "history", "started_at", "finished_at", "duration_seconds")}


@app.get("/api/jobs")
def jobs(story_id: str | None = None, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    q = select(Job).order_by(Job.created_at.desc()).limit(200)
    if story_id:
        q = q.where(Job.story_id == story_id)
    return [{k: getattr(j, k) for k in ("id", "story_id", "job_type", "status", "attempts", "error", "created_at", "duration_seconds")}
            for j in db.scalars(q)]


SETTING_KEYS = {"autopilot_enabled": False, "scan_schedule_enabled": False, "voice": None}


@app.get("/api/settings")
def get_settings_api(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    s = get_settings()
    vals = {k: (db.get(AppSetting, k).value if db.get(AppSetting, k) else d) for k, d in SETTING_KEYS.items()}
    vals["voice"] = vals["voice"] or s.vieneu_voice
    return vals | {"mode": s.app_mode, "scan_interval_hours": s.scan_interval_hours, "max_videos_per_week": s.max_videos_per_week,
                   "score_autopilot": s.score_autopilot, "duration_range": [s.duration_min_seconds, s.duration_max_seconds],
                   "full_auto": s.full_auto, "auto_publish_delay_minutes": s.auto_publish_delay_minutes,
                   "auto_heal_max_attempts": s.auto_heal_max_attempts,
                   "golden_hours_enabled": s.golden_hours_enabled,
                   "privacy": (f"tải lên RIÊNG TƯ, tự công khai sau {s.auto_publish_delay_minutes} phút"
                               + (" vào giờ vàng kế tiếp" if s.golden_hours_enabled else "") + " nếu không bấm Dừng"
                               if s.full_auto and s.auto_publish_delay_minutes > 0 else "private (chủ kênh tự công khai)")}


@app.patch("/api/settings")
def patch_settings(body: dict = Body(...), db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from ..workers.jobs import set_setting

    for k, v in body.items():
        if k not in SETTING_KEYS:
            raise HTTPException(400, f"Không hỗ trợ thiết lập {k}")
        if k == "autopilot_enabled" and v:
            ch = db.scalar(select(Channel).where(Channel.selected.is_(True)))
            if not ch:
                raise HTTPException(409, "Chọn kênh đích trước khi bật Autopilot Private")
        set_setting(db, k, v)
        audit(db, actor.name, "settings.update", "settings", k, value=str(v))
    db.commit()
    return get_settings_api(db, actor)


@app.post("/api/autopilot/tick")
def autopilot_now(db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from ..workers.executor import submit_callable
    from ..workers.jobs import autopilot_tick

    def run():
        from ..db import SessionLocal

        with SessionLocal() as s2:
            return autopilot_tick(s2)

    return {"submitted": submit_callable("autopilot", run)}


@app.get("/api/settings/channels")
def channels(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    return [{"id": c.id, "youtube_channel_id": c.youtube_channel_id, "title": c.title, "selected": c.selected, "is_demo": c.is_demo,
             "scopes": c.scopes, "connected": bool(c.oauth_token_encrypted) or c.is_demo, "token_refreshed_at": c.token_refreshed_at}
            for c in db.scalars(select(Channel))]


@app.post("/api/settings/channels/{cid}/select")
def select_channel(cid: str, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    s = get_settings()
    target = db.get(Channel, cid)
    if not target:
        raise HTTPException(404)
    if s.youtube_expected_channel_id and target.youtube_channel_id != s.youtube_expected_channel_id:
        raise HTTPException(409, "Kênh khác YOUTUBE_EXPECTED_CHANNEL_ID")
    for c in db.scalars(select(Channel)):
        c.selected = c.id == cid
    audit(db, actor.name, "channel.select", "channel", cid)
    db.commit()
    return {"ok": True}


OAUTH_PKCE_PREFIX = "oauth_pkce:"
OAUTH_PKCE_TTL = 900  # giây — bằng hạn của state đã ký


def _pkce_key(state: str) -> str:
    import hashlib

    return OAUTH_PKCE_PREFIX + hashlib.sha256(state.encode()).hexdigest()[:40]


@app.get("/api/oauth/google/start")
def oauth_start(db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from datetime import timedelta

    from ..models import AppSetting
    from ..services.youtube.client import make_oauth_flow

    state = sign_link("oauth", "google", OAUTH_PKCE_TTL)
    flow = make_oauth_flow(get_settings(), state)
    url, _ = flow.authorization_url(access_type="offline", include_granted_scopes="true", prompt="consent select_account")
    # lưu code_verifier (mã hoá) để bước callback dùng lại; dọn các phiên cũ đã hết hạn
    cutoff = (now() - timedelta(seconds=OAUTH_PKCE_TTL)).timestamp()
    for row in db.scalars(select(AppSetting).where(AppSetting.key.like(OAUTH_PKCE_PREFIX + "%"))):
        if not isinstance(row.value, dict) or row.value.get("at", 0) < cutoff:
            db.delete(row)
    if getattr(flow, "code_verifier", None):
        db.merge(AppSetting(key=_pkce_key(state), value={"v": encrypt_str(flow.code_verifier), "at": now().timestamp()}))
    db.commit()
    return {"authorization_url": url}


def _oauth_fail(msg: str):
    from urllib.parse import quote

    log.warning("Kết nối kênh YouTube thất bại: %s", msg, extra={"evcs_source": "youtube"})
    return RedirectResponse(f"{get_settings().public_base_url.rstrip('/')}/settings/?oauth_error={quote(msg)}#youtube")


@app.get("/api/oauth/google/callback")
def oauth_callback(state: str, code: str | None = None, error: str | None = None, db: Session = Depends(get_db)):
    from ..models import AppSetting
    from ..security import decrypt_str
    from ..services.youtube.client import GoogleYouTubeClient, make_oauth_flow

    s = get_settings()
    if not verify_link("oauth", "google", state):
        raise HTTPException(403, "OAuth state không hợp lệ/hết hạn (CSRF)")
    row = db.get(AppSetting, _pkce_key(state))
    verifier = decrypt_str(row.value["v"]) if row and isinstance(row.value, dict) and row.value.get("v") else None
    if row:
        db.delete(row)  # dùng một lần
        db.commit()
    if error or not code:
        return _oauth_fail("Bạn chưa đồng ý cấp quyền trên Google" + (f" ({error})" if error else "") + ". Bấm 'Kết nối kênh YouTube' để thử lại.")
    flow = make_oauth_flow(s, state, code_verifier=verifier)
    try:
        flow.fetch_token(code=code)
    except Exception as e:  # noqa: BLE001 — invalid_grant: mã đã dùng/hết hạn, phiên cũ, đồng hồ máy lệch…
        return _oauth_fail(f"Google từ chối đổi mã lấy token ({redact(e)}). Bấm 'Kết nối kênh YouTube' lại một lần nữa; "
                           "không tải lại (F5) trang sau khi Google chuyển về.")
    creds = flow.credentials
    me = GoogleYouTubeClient(creds).get_my_channel()
    if s.youtube_expected_channel_id and me["id"] != s.youtube_expected_channel_id:
        return _oauth_fail(f"Bạn đã chọn kênh '{me['title']}' ({me['id']}) nhưng ID kênh đích là {s.youtube_expected_channel_id}. "
                           "Kết nối lại và chọn đúng kênh.")
    ch = db.scalar(select(Channel).where(Channel.youtube_channel_id == me["id"])) or Channel(youtube_channel_id=me["id"], title=me["title"])
    ch.title, ch.oauth_token_encrypted, ch.scopes, ch.token_refreshed_at = me["title"], encrypt_str(creds.to_json()), list(creds.scopes or []), now()
    db.add(ch)
    audit(db, "owner", "channel.oauth_connected", "channel", me["id"], title=me["title"])
    db.commit()
    return RedirectResponse(f"{s.public_base_url.rstrip('/')}/settings/?connected={me['id']}#youtube")


@app.post("/api/telegram/webhook")
def telegram_webhook(update: dict = Body(...), x_telegram_bot_api_secret_token: str | None = Header(default=None),
                     db: Session = Depends(get_db)):
    import hmac as _h

    from ..providers import get_telegram
    from ..services.telegram.callbacks import handle_callback

    s = get_settings()
    if not s.telegram_webhook_secret or not x_telegram_bot_api_secret_token or not _h.compare_digest(
            x_telegram_bot_api_secret_token, s.telegram_webhook_secret.get_secret_value()):
        raise HTTPException(403)
    if "callback_query" in update:
        return handle_callback(db, update["callback_query"], get_telegram())
    if "message" in update:  # câu trả lời Claude web chủ kênh dán cho bot
        from ..services.web_claude import handle_message

        return handle_message(db, update["message"], get_telegram())
    return {"ok": True}


@app.get("/api/costs")
def costs(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    rows = db.execute(select(CostUsage.service, CostUsage.unit_type, func.sum(CostUsage.units), func.sum(CostUsage.estimated_usd),
                             func.max(CostUsage.is_demo)).group_by(CostUsage.service, CostUsage.unit_type)).all()
    per_story = db.execute(select(CostUsage.story_id, func.sum(CostUsage.estimated_usd)).group_by(CostUsage.story_id)).all()
    jobs_t = db.execute(select(Job.job_type, func.count(Job.id), func.sum(Job.duration_seconds)).group_by(Job.job_type)).all()
    return {"by_service": [{"service": a, "unit_type": b, "units": c, "usd": round(d or 0, 4), "is_demo": bool(e)} for a, b, c, d, e in rows],
            "by_story": [{"story_id": a, "usd": round(b or 0, 4)} for a, b in per_story],
            "compute": [{"job_type": a, "runs": b, "seconds": round(c or 0, 1)} for a, b, c in jobs_t]}


# ------------------------------------------------------------------ Ban Tài chính + bộ não phòng ban


@app.get("/api/budget")
def budget_status(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..agents import budget
    from ..models import BudgetLedger

    st = budget.status(db)
    st["recent"] = [{"at": r.at, "department": r.department, "provider": r.provider, "model": r.model, "status": r.status,
                     "usd": round(r.usd, 5), "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
                     "cache_read_tokens": r.cache_read_tokens, "story_id": r.story_id}
                    for r in db.scalars(select(BudgetLedger).order_by(BudgetLedger.id.desc()).limit(30))]
    return st


@app.get("/api/agents")
def agents_status(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..agents.brain import get_skill
    from ..agents.departments import DEPARTMENTS, FINANCE, LEVELS, level_of, teacher_model
    from ..agents.learning import memory_stats
    from ..agents.memory import lessons, style_guide
    from ..agents.teachers import LocalStudent

    s = get_settings()
    mem = memory_stats(db)
    student = LocalStudent(s.local_llm_url, s.local_llm_model) if s.local_llm_url else None
    student_ok = bool(student and student.available())
    out = []
    for code, d in DEPARTMENTS.items():
        sk = get_skill(db, code)
        recent = list(sk.recent or [])
        lv = level_of(recent, sk.student_passes, sk.graduated, s)
        out.append({
            "code": code, "name": d.name, "role": d.role, "teacher_model": teacher_model(s, d), "learns": d.learns,
            "mode": sk.mode, "level": lv, "level_name": LEVELS[lv], "graduated": sk.graduated,
            "pass_rate": round(sum(recent) / len(recent), 3) if recent else None, "window": len(recent),
            "teacher_calls": sk.teacher_calls, "student_attempts": sk.student_attempts, "student_passes": sk.student_passes,
            "student_live": sk.student_live, "cache_hits": sk.cache_hits, "saved_usd": round(sk.saved_usd, 4),
            "similarity_avg": sk.similarity_avg, "memories": mem.get(code, {}),
            "lessons": lessons(db, code, 5), "style_guide": style_guide(db, code),
            "last_reflect_at": sk.last_reflect_at,
        })
    from ..agents.essay import teacher_styles

    styles = teacher_styles(db)
    for d in out:
        if d["code"] == "bai_luan":
            d["styles"] = styles
            d["teacher_strategy"] = s.essay_teacher_strategy
    db.commit()
    return {"departments": out, "finance": FINANCE, "teacher_strategy": s.teacher_strategy,
            "teachers": {"anthropic": bool(s.anthropic_api_key), "openai": bool(s.openai_api_key and s.openai_model)},
            "student": {"configured": bool(s.local_llm_url), "available": student_ok, "model": s.local_llm_model,
                        "url": s.local_llm_url},
            "graduation": {"window": s.agent_graduation_window, "min": s.agent_graduation_min,
                           "rate": s.agent_graduation_rate, "audit_rate": s.agent_audit_rate,
                           "master_min_passes": s.agent_master_min_passes, "master_rate": s.agent_master_rate,
                           "master_audit_rate": s.agent_master_audit_rate}}


class AgentModeIn(BaseModel):
    mode: Literal["auto", "teacher_only", "student_only"]


@app.post("/api/agents/{code}/mode")
def agent_mode(code: str, body: AgentModeIn, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from ..agents.brain import get_skill
    from ..agents.departments import DEPARTMENTS

    if code not in DEPARTMENTS:
        raise HTTPException(404, "Không có phòng ban này")
    get_skill(db, code).mode = body.mode
    audit(db, actor.name, "agent.mode", "agent", code, mode=body.mode)
    db.commit()
    return {"code": code, "mode": body.mode}


@app.post("/api/agents/{code}/reflect")
def agent_reflect(code: str, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from ..agents import learning
    from ..agents.departments import DEPARTMENTS
    from ..agents.writer import build_brain

    if code not in DEPARTMENTS or code == "hoc_tap":
        raise HTTPException(404, "Không có phòng ban này")
    res = learning.reflect(db, code, build_brain(), force=True)
    audit(db, actor.name, "agent.reflect", "agent", code, ran=res.get("ran"))
    db.commit()
    return res


@app.get("/api/agents/{code}/memories")
def agent_memories(code: str, kind: str | None = None, limit: int = Query(30, le=200), db: Session = Depends(get_db),
                   actor: Actor = Depends(current_actor)):
    from ..models import AgentMemory

    q = select(AgentMemory).where(AgentMemory.department == code)
    if kind:
        q = q.where(AgentMemory.kind == kind)
    return [{"id": m.id, "at": m.created_at, "kind": m.kind, "source": m.source, "model": m.model, "quality": m.quality,
             "approved": m.approved, "uses": m.uses, "story_id": m.story_id, "text": m.text[:600]}
            for m in db.scalars(q.order_by(AgentMemory.id.desc()).limit(limit))]


# ---------------------------------------------------------------------- Phòng Bài luận


class EssayIn(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    requirements: str = Field("", max_length=3000)
    words: int | None = Field(None, ge=300, le=3000)
    style: Literal["nghi_luan", "phan_tich", "thuyet_minh", "so_sanh"] = "nghi_luan"
    language: Literal["vi", "en"] | None = None
    wait: bool = False  # chạy xong mới trả về (dùng cho test/CLI); mặc định chạy nền


def _essay_out(e, full: bool = False) -> dict:
    d = {"id": e.id, "created_at": e.created_at, "updated_at": e.updated_at, "topic": e.topic, "requirements": e.requirements,
         "words": e.words, "style": e.style, "language": e.language, "status": e.status, "stage_note": e.stage_note,
         "title": e.title, "source": e.source, "model": e.model, "usd": round(e.usd or 0, 4), "is_demo": e.is_demo,
         "error": e.error, "qa_ok": (e.qa or {}).get("ok"), "words_written": ((e.qa or {}).get("metrics") or {}).get("words"),
         "sources_count": len((e.dossier or {}).get("sources", []))}
    if full:
        d.update({"markdown": e.markdown, "content": e.content, "qa": e.qa, "dossier": e.dossier, "feedback": e.feedback})
    return d


def _essay_or_404(db, eid: str):
    from ..models import Essay

    e = db.get(Essay, eid)
    if e is None:
        raise HTTPException(404, "Không có bài luận này")
    return e


@app.post("/api/essays")
def essay_create(body: EssayIn, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..agents.essay import run_essay
    from ..models import Essay
    from ..workers.executor import submit_callable

    s = get_settings()
    e = Essay(topic=body.topic.strip(), requirements=body.requirements.strip(), words=body.words or s.essay_default_words,
              style=body.style, language=body.language or s.essay_language, status="queued", stage_note="Đang chờ")
    db.add(e)
    audit(db, actor.name, "essay.create", "essay", e.id, topic=e.topic[:120])
    db.commit()
    if body.wait:
        run_essay(e.id)
        db.expire_all()
    else:
        submit_callable(f"essay:{e.id}", lambda: run_essay(e.id))
    return _essay_out(db.get(Essay, e.id), full=body.wait)


@app.get("/api/essays")
def essay_list(limit: int = Query(50, le=200), db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..models import Essay

    return [_essay_out(e) for e in db.scalars(select(Essay).order_by(Essay.created_at.desc()).limit(limit))]


@app.get("/api/essays/{eid}")
def essay_get(eid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    return _essay_out(_essay_or_404(db, eid), full=True)


@app.get("/api/essays/{eid}/export.md")
def essay_export(eid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from fastapi.responses import Response

    from ..agents.essay import export_markdown

    e = _essay_or_404(db, eid)
    if not e.markdown:
        raise HTTPException(409, "Bài luận chưa viết xong")
    return Response(export_markdown(e), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="bai-luan-{e.id[:8]}.md"'})


@app.post("/api/essays/{eid}/rerun")
def essay_rerun(eid: str, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..agents.essay import run_essay
    from ..workers.executor import submit_callable

    e = _essay_or_404(db, eid)
    if e.status in ("queued", "researching", "writing"):
        raise HTTPException(409, "Bài luận đang chạy")
    e.status, e.stage_note, e.error = "queued", "Đang chờ chạy lại", None
    audit(db, actor.name, "essay.rerun", "essay", e.id)
    db.commit()
    submit_callable(f"essay:{e.id}", lambda: run_essay(e.id))
    return _essay_out(e)


class EssayReviewIn(BaseModel):
    action: Literal["approve", "reject", "feedback"]
    note: str = Field("", max_length=2000)
    markdown: str | None = Field(None, max_length=60000)  # bản chủ kênh tự sửa (tuỳ chọn, khi duyệt)


@app.post("/api/essays/{eid}/review")
def essay_review(eid: str, body: EssayReviewIn, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from ..agents import learning

    e = _essay_or_404(db, eid)
    if not e.markdown:
        raise HTTPException(409, "Bài luận chưa viết xong")
    if body.action == "approve":
        learning.on_essay_approved(db, e, body.markdown)
        if body.markdown and body.markdown.strip():
            e.markdown = body.markdown.strip()
            e.content = {**(e.content or {}), "essay_markdown": e.markdown}
        e.status = "approved"
    elif body.action == "reject":
        learning.on_essay_rejected(db, e, body.note)
        e.status = "rejected"
    else:
        if not body.note.strip():
            raise HTTPException(422, "Nhập nội dung góp ý")
        learning.on_essay_feedback(db, e, body.note)
    if body.note.strip():
        e.feedback = ((e.feedback + "\n") if e.feedback else "") + body.note.strip()
    audit(db, actor.name, f"essay.{body.action}", "essay", e.id)
    db.commit()
    return _essay_out(e, full=True)


@app.get("/api/analytics")
def analytics(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    s = get_settings()
    ups = list(db.scalars(select(YouTubeUpload).where(YouTubeUpload.youtube_video_id.is_not(None))))
    published = [u for u in ups if u.privacy_status_observed == "public"]
    note = ("DEMO: không có YouTube Analytics thật." if s.is_demo else
            "Số liệu kênh và KPI doanh thu xem ở trang Tăng trưởng & KPI (Ban Tăng trưởng).")
    return {"read_only": True, "note": note, "uploaded_private": len(ups), "observed_public_by_owner": len(published),
            "pillar_mix": [{"pillar": p, "count": c} for p, c in db.execute(select(Story.pillar, func.count(Story.id)).group_by(Story.pillar))],
            "metrics": None}


# ------------------------------------------------------------------ Ban Tăng trưởng & KPI

@app.get("/api/growth")
def growth_overview(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from ..agents.growth import S_GUIDANCE, content_guidance, effective_stories_per_day, pillar_weights, serialize
    from ..models import GrowthPlan
    from ..workers.jobs import get_setting

    s = get_settings()
    plans = list(db.scalars(select(GrowthPlan).order_by(GrowthPlan.at.desc()).limit(30)))
    memo = next((p for p in plans if p.memo), None)
    ch = db.scalar(select(Channel).where(Channel.selected.is_(True)))
    from ..services.youtube.client import ANALYTICS_SCOPE, MONETARY_SCOPE

    scopes = set((ch.scopes or []) if ch else [])
    return {
        "latest": serialize(plans[0]) if plans else None,
        "memo": {"at": memo.at, "memo": memo.memo, "is_demo": memo.is_demo} if memo else None,
        "history": [{"id": p.id, "at": p.at, "kpi_usd": p.kpi_usd, "projected_usd": (p.status or {}).get("projected_usd"),
                     "mtd_usd": (p.status or {}).get("mtd_usd"), "applied": p.applied, "actor": p.actor,
                     "changes": [d for d in (p.decisions or []) if d.get("applied")]} for p in plans],
        "config": {"kpi_monthly_revenue_usd": s.kpi_monthly_revenue_usd, "growth_auto_apply": s.growth_auto_apply,
                   "growth_max_stories_per_day": s.growth_max_stories_per_day, "owner_stories_per_day": s.stories_per_day,
                   "max_videos_per_week": s.max_videos_per_week},
        "current": {"stories_per_day": effective_stories_per_day(db), "pillar_weights": pillar_weights(db),
                    "content_guidance": content_guidance(db) or get_setting(db, S_GUIDANCE, "")},
        "channel": {"title": ch.title if ch else None, "connected": bool(ch and (ch.oauth_token_encrypted or ch.is_demo)),
                    "analytics_scope": ANALYTICS_SCOPE in scopes or bool(ch and ch.is_demo),
                    "monetary_scope": MONETARY_SCOPE in scopes or bool(ch and ch.is_demo)},
        "mode": s.app_mode,
    }


# ------------------------------------------------------------------ Kênh mẫu

class RefChannelIn(BaseModel):
    url: str = Field(..., min_length=3, max_length=500)
    note: str = Field("", max_length=2000)


def _ref_overview(db: Session) -> dict:
    from ..agents import ref_channels as refc
    from ..agents.growth import effective_stories_per_day
    from ..models import RefChannel

    s = get_settings()
    return {"channels": [refc.serialize(db, rc) for rc in db.scalars(select(RefChannel).order_by(RefChannel.created_at.desc()))],
            "mix": refc.today_mix(db), "hot_per_day": s.hot_news_per_day, "target_per_day": effective_stories_per_day(db),
            "next": refc.next_origin(db), "best_topics": refc.best_topics(db)}


@app.get("/api/ref-channels")
def ref_channels_list(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    return _ref_overview(db)


@app.post("/api/ref-channels")
def ref_channels_add(body: RefChannelIn, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Thêm kênh mẫu → đọc toàn bộ video công khai + bình luận nổi bật → Phòng Nghiên cứu lập chủ đề mới (chạy nền)."""
    from ..agents import ref_channels as refc
    from ..models import RefChannel
    from ..services.youtube.channel_reader import parse_channel_url
    from ..workers.executor import submit_callable

    parse_channel_url(body.url)  # link sai → báo ngay
    url = body.url.strip()
    rc = db.scalar(select(RefChannel).where(RefChannel.url == url))
    if rc is None:
        rc = RefChannel(url=url, note=body.note.strip())
        db.add(rc)
    else:
        rc.note, rc.enabled = body.note.strip() or rc.note, True
    audit(db, actor.name, "ref_channel.add", "ref_channel", rc.id, url=url)
    db.commit()
    submit_callable(f"ref:{rc.id}", lambda rid=rc.id: refc.read_and_analyze(rid))
    return refc.serialize(db, rc)


class RefBulkIn(BaseModel):
    urls: str = Field(..., min_length=3, max_length=20000)  # mỗi dòng một link (hoặc cách nhau bằng dấu phẩy/khoảng trắng)
    note: str = Field("", max_length=2000)


@app.post("/api/ref-channels/bulk")
def ref_channels_bulk(body: RefBulkIn, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Thêm cả danh sách kênh mẫu: đọc + phân tích LẦN LƯỢT từng kênh (chạy nền), rồi chấm điểm chung mọi chủ đề."""
    import re as _re

    from ..agents import ref_channels as refc
    from ..errors import GateBlocked as _GB
    from ..models import RefChannel
    from ..services.youtube.channel_reader import parse_channel_url
    from ..workers.executor import submit_callable

    links = [x.strip() for x in _re.split(r"[\s,;]+", body.urls) if x.strip()]
    added, invalid, ids = [], [], []
    for url in dict.fromkeys(links):
        try:
            parse_channel_url(url)
        except _GB as e:
            invalid.append({"url": url, "error": str(e)})
            continue
        rc = db.scalar(select(RefChannel).where(RefChannel.url == url))
        if rc is None:
            rc = RefChannel(url=url, note=body.note.strip())
            db.add(rc)
            db.flush()
        rc.enabled, rc.status, rc.error = True, "new", None
        ids.append(rc.id)
        added.append(url)
    if len(ids) > 50:
        raise HTTPException(400, "Tối đa 50 kênh mỗi lần")
    audit(db, actor.name, "ref_channel.bulk_add", "ref_channel", None, count=len(ids), invalid=len(invalid))
    db.commit()

    def run_all(rids=tuple(ids)):
        for rid in rids:
            refc.read_and_analyze(rid)

    queued = submit_callable(f"ref:bulk:{ids[0]}", run_all) if ids else None
    return {"added": added, "invalid": invalid, "queued": queued}


@app.post("/api/ref-channels/{rid}/refresh")
def ref_channels_refresh(rid: str, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from ..agents import ref_channels as refc
    from ..models import RefChannel
    from ..workers.executor import submit_callable

    rc = db.get(RefChannel, rid)
    if rc is None:
        raise HTTPException(404, "Không có kênh mẫu này")
    rc.status, rc.error = "reading", None
    db.commit()
    return {"queued": submit_callable(f"ref:{rid}", lambda: refc.read_and_analyze(rid))}


class RefChannelPatch(BaseModel):
    enabled: bool | None = None
    note: str | None = Field(None, max_length=2000)


@app.patch("/api/ref-channels/{rid}")
def ref_channels_patch(rid: str, body: RefChannelPatch, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from ..agents import ref_channels as refc
    from ..models import RefChannel

    rc = db.get(RefChannel, rid)
    if rc is None:
        raise HTTPException(404, "Không có kênh mẫu này")
    if body.enabled is not None:
        rc.enabled = body.enabled
    if body.note is not None:
        rc.note = body.note
    db.commit()
    refc.rescore_all(db)  # bật/tắt kênh đổi điểm "cùng chủ đề ở kênh khác"
    return refc.serialize(db, rc)


@app.delete("/api/ref-channels/{rid}")
def ref_channels_delete(rid: str, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Xoá kênh mẫu khỏi danh sách (video đã làm từ chủ đề của nó vẫn giữ nguyên)."""
    from sqlalchemy import delete as _del

    from ..models import RefChannel, RefTopic, RefVideo

    rc = db.get(RefChannel, rid)
    if rc is None:
        raise HTTPException(404, "Không có kênh mẫu này")
    db.execute(_del(RefVideo).where(RefVideo.ref_channel_id == rid))
    db.execute(_del(RefTopic).where(RefTopic.ref_channel_id == rid, RefTopic.status.in_(["new", "ready", "failed", "skipped"])))
    db.delete(rc)
    audit(db, actor.name, "ref_channel.delete", "ref_channel", rid)
    db.commit()
    from ..agents import ref_channels as refc

    refc.rescore_all(db)
    return {"ok": True}


@app.post("/api/ref-topics/{tid}/make")
def ref_topic_make(tid: str, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Làm video ngay từ một chủ đề: tự nghiên cứu (nếu chưa) → tạo video Autopilot (tải lên RIÊNG TƯ) chạy nền."""
    from ..agents import ref_channels as refc
    from ..models import RefTopic
    from ..providers import Providers
    from ..workers.executor import submit_pipeline
    from ..workers.jobs import p_writer

    t = db.get(RefTopic, tid)
    if t is None:
        raise HTTPException(404, "Không có chủ đề này")
    if t.status in ("used",) and t.story_id:
        return {"story_id": t.story_id, "already": True}
    ch = db.scalar(select(Channel).where(Channel.selected.is_(True)))
    if ch is None:
        raise HTTPException(409, "Chưa chọn kênh đích")
    n = db.get(NewsItem, t.news_item_id) if t.status == "ready" and t.news_item_id else None
    if n is None:
        t.status = "new"
        n = refc.prepare_topic(db, t, p_writer(Providers()))
    if n is None:
        raise HTTPException(409, t.error or "Không tìm được tư liệu cho chủ đề này")
    st = Story(news_item_id=n.id, pillar=n.pillar or "P1", topic=n.title.replace("[DEMO] ", ""), mode="AUTOPILOT_PRIVATE",
               autopilot_authorized=True, channel_id=ch.id, is_demo=n.is_demo)
    db.add(st)
    db.flush()
    refc.attach_story(db, n, st)
    audit(db, actor.name, "ref_topic.make", "story", st.id, topic=t.id)
    db.commit()
    return {"story_id": st.id, "queued": submit_pipeline(st.id, actor.name)}


@app.post("/api/ref-topics/{tid}/skip")
def ref_topic_skip(tid: str, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from ..models import RefTopic

    t = db.get(RefTopic, tid)
    if t is None:
        raise HTTPException(404, "Không có chủ đề này")
    t.status = "skipped" if t.status != "skipped" else "new"
    db.commit()
    return {"status": t.status}


@app.get("/api/goals")
def goals_status(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    """Mục tiêu & tiến độ: chỉ tiêu video ngày/tuần/tháng, lượt xem/doanh thu/YPP theo KPI, điểm nghẽn kèm cách sửa."""
    from ..agents.goals import status

    return status(db)


@app.post("/api/goals/catch-up")
def goals_catch_up(db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Bù chỉ tiêu ngay (không đợi 10 phút): mở tin tiếp theo nếu hôm nay còn thiếu."""
    from ..workers.autoops import catch_up

    res = catch_up(db)
    audit(db, actor.name, "goals.catch_up", "system", None, ran=bool(res.get("ran")), reason=str(res.get("reason", "")))
    db.commit()
    return res


class GrowthRunIn(BaseModel):
    memo: bool = False  # viết lại bản ghi nhớ chiến lược ngay (tốn một lần gọi Claude Haiku)


@app.post("/api/growth/run")
def growth_run(body: GrowthRunIn = Body(default=GrowthRunIn()), db: Session = Depends(get_db),
               actor: Actor = Depends(require_owner)):
    from ..agents.growth import growth_tick

    return growth_tick(db, actor=actor.name, force_memo=body.memo)


@app.get("/api/audit")
def audit_log(limit: int = 100, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    return [{"at": a.at, "actor": a.actor, "action": a.action, "entity_type": a.entity_type, "entity_id": a.entity_id, "details": a.details}
            for a in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 500)))]


@app.get("/api/dashboard")
def dashboard(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    by_state = dict(db.execute(select(Story.state, func.count(Story.id)).group_by(Story.state)).all())
    news_by = {}
    for p in ("P1", "P2", "P3"):
        news_by[p] = [ser_news(n, False) for n in db.scalars(select(NewsItem).where(NewsItem.pillar == p, NewsItem.status == "shortlist")
                                                              .order_by(NewsItem.score.desc()).limit(5))]
    cost = db.scalar(select(func.sum(CostUsage.estimated_usd))) or 0
    ch = db.scalar(select(Channel).where(Channel.selected.is_(True)))
    alerts = [{"story_id": s.id, "topic": s.topic, "blockers": s.blockers, "state": s.state}
              for s in db.scalars(select(Story).order_by(Story.updated_at.desc()).limit(50)) if s.blockers][:10]
    open_errors = dict(db.execute(select(ErrorLog.level, func.count(ErrorLog.id)).where(ErrorLog.resolved.is_(False))
                                  .group_by(ErrorLog.level)).all())
    return {"by_state": by_state, "shortlist": news_by, "cost_usd": round(cost, 4), "channel": ch.title if ch else None,
            "settings": get_settings_api(db, actor), "alerts": alerts, "mode": get_settings().app_mode,
            "open_errors": {"total": sum(open_errors.values()), **open_errors}}


# ------------------------------------------------------------------ nhật ký lỗi (màn hình "Nhật ký lỗi")

def ser_error(e: ErrorLog, full: bool = False) -> dict:
    from ..error_log import SOURCE_LABEL, hint_for

    d = {k: getattr(e, k) for k in ("id", "level", "source", "logger", "message", "exc_type", "story_id", "job_id", "job_type",
                                    "count", "first_seen_at", "last_seen_at", "resolved", "resolved_at", "resolved_by",
                                    "resolution_note")}
    d["source_label"] = SOURCE_LABEL.get(e.source, e.source)
    d["hint"] = hint_for(e.exc_type, e.message, e.source)
    d["has_traceback"] = bool(e.traceback)
    if full:
        d["traceback"] = e.traceback
        d["details"] = e.details
    return d


def _error_filters(level: str | None, source: str | None, status: str, q: str | None, story_id: str | None,
                   since_hours: float | None) -> list:
    from datetime import timedelta

    conds = []
    if level:
        conds.append(ErrorLog.level.in_([x for x in level.upper().split(",") if x]))
    if source:
        conds.append(ErrorLog.source.in_([x for x in source.split(",") if x]))
    if status == "open":
        conds.append(ErrorLog.resolved.is_(False))
    elif status == "resolved":
        conds.append(ErrorLog.resolved.is_(True))
    if story_id:
        conds.append(ErrorLog.story_id == story_id)
    if since_hours:
        conds.append(ErrorLog.last_seen_at >= now() - timedelta(hours=since_hours))
    if q:
        like = f"%{q.strip()}%"
        conds.append(ErrorLog.message.ilike(like) | ErrorLog.exc_type.ilike(like) | ErrorLog.job_type.ilike(like)
                     | ErrorLog.story_id.ilike(like))
    return conds


@app.get("/api/errors")
def list_errors(level: str | None = None, source: str | None = None, status: Literal["open", "resolved", "all"] = "open",
                q: str | None = None, story_id: str | None = None, since_hours: float | None = None,
                limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from datetime import timedelta

    from ..error_log import SOURCE_LABEL, flush_pending

    flush_pending(2.0)  # lỗi vừa xảy ra (đang trong hàng đợi) cũng hiện ngay
    conds = _error_filters(level, source, status, q, story_id, since_hours)
    total = db.scalar(select(func.count(ErrorLog.id)).where(*conds)) or 0
    rows = list(db.scalars(select(ErrorLog).where(*conds).order_by(ErrorLog.last_seen_at.desc(), ErrorLog.id.desc())
                           .offset(offset).limit(limit)))
    topics = dict(db.execute(select(Story.id, Story.topic).where(Story.id.in_(list({r.story_id for r in rows if r.story_id})))).all())
    items = [ser_error(r) | {"story_topic": topics.get(r.story_id)} for r in rows]
    open_ = ErrorLog.resolved.is_(False)
    summary = {
        "open": db.scalar(select(func.count(ErrorLog.id)).where(open_)) or 0,
        "open_critical": db.scalar(select(func.count(ErrorLog.id)).where(open_, ErrorLog.level.in_(["ERROR", "CRITICAL"]))) or 0,
        "last_24h": db.scalar(select(func.coalesce(func.sum(ErrorLog.count), 0))
                              .where(ErrorLog.last_seen_at >= now() - timedelta(hours=24))) or 0,
        "resolved": db.scalar(select(func.count(ErrorLog.id)).where(ErrorLog.resolved.is_(True))) or 0,
        "by_source": [{"source": s_, "label": SOURCE_LABEL.get(s_, s_), "count": n}
                      for s_, n in db.execute(select(ErrorLog.source, func.count(ErrorLog.id)).where(open_)
                                              .group_by(ErrorLog.source).order_by(func.count(ErrorLog.id).desc())).all()],
    }
    return {"items": items, "total": total, "limit": limit, "offset": offset, "summary": summary,
            "sources": [{"source": k, "label": v} for k, v in SOURCE_LABEL.items()]}


@app.get("/api/errors/{eid}")
def get_error(eid: int, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    e = db.get(ErrorLog, eid)
    if e is None:
        raise HTTPException(404, "Không tìm thấy lỗi")
    out = ser_error(e, full=True)
    st = db.get(Story, e.story_id) if e.story_id else None
    out["story"] = {"id": st.id, "topic": st.topic, "state": st.state, "last_error": st.last_error, "blockers": st.blockers} if st else None
    j = db.get(Job, e.job_id) if e.job_id else None
    out["job"] = {"id": j.id, "job_type": j.job_type, "status": j.status, "attempts": j.attempts, "max_attempts": j.max_attempts,
                  "history": j.history, "duration_seconds": j.duration_seconds} if j else None
    return out


class ErrorResolve(BaseModel):
    resolved: bool = True
    note: str | None = Field(default=None, max_length=2000)


@app.post("/api/errors/{eid}/resolve")
def resolve_error(eid: int, body: ErrorResolve, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    e = db.get(ErrorLog, eid)
    if e is None:
        raise HTTPException(404, "Không tìm thấy lỗi")
    e.resolved = body.resolved
    e.resolved_at, e.resolved_by = (now(), actor.name) if body.resolved else (None, None)
    e.resolution_note = body.note if body.resolved else None
    audit(db, actor.name, "error.resolve" if body.resolved else "error.reopen", "error_log", str(e.id), note=body.note or "")
    db.commit()
    return ser_error(e)


class ErrorBulk(BaseModel):
    ids: list[int] | None = None  # None = mọi lỗi đang mở khớp bộ lọc
    level: str | None = None
    source: str | None = None
    q: str | None = None
    story_id: str | None = None
    note: str | None = Field(default=None, max_length=2000)


@app.post("/api/errors/resolve-bulk")
def resolve_errors_bulk(body: ErrorBulk, db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    from sqlalchemy import update as sa_update

    conds = _error_filters(body.level, body.source, "open", body.q, body.story_id, None)
    if body.ids is not None:
        conds.append(ErrorLog.id.in_(body.ids))
    n = db.execute(sa_update(ErrorLog).where(*conds).values(resolved=True, resolved_at=now(), resolved_by=actor.name,
                                                            resolution_note=body.note)
                   .execution_options(synchronize_session=False)).rowcount
    audit(db, actor.name, "error.resolve_bulk", "error_log", None, count=n, source=body.source or "", level=body.level or "")
    db.commit()
    return {"resolved": n}


@app.delete("/api/errors")
def purge_errors(older_than_days: float = Query(0, ge=0), db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Xoá các lỗi ĐÃ XỬ LÝ (tuỳ chọn: chỉ những lỗi cũ hơn N ngày). Lỗi đang mở không bao giờ bị xoá ở đây."""
    from datetime import timedelta

    from sqlalchemy import delete as sa_delete

    conds = [ErrorLog.resolved.is_(True)]
    if older_than_days:
        conds.append(ErrorLog.last_seen_at < now() - timedelta(days=older_than_days))
    n = db.execute(sa_delete(ErrorLog).where(*conds)).rowcount
    audit(db, actor.name, "error.purge", "error_log", None, count=n, older_than_days=older_than_days)
    db.commit()
    return {"deleted": n}


# ------------------------------------------------------------------ giọng riêng: huấn luyện LoRA VieNeu (services/tts/voice_lora.py)

def _vl():
    from ..services.tts import voice_lora

    return voice_lora


def _vl_call(fn, *a, **kw):
    """Lỗi dữ liệu/điều kiện của chủ kênh → 400 kèm lời giải thích tiếng Việt."""
    try:
        return fn(*a, **kw)
    except _vl().VoiceLoraError as e:
        raise HTTPException(400, str(e))


def _vl_clip_url(slug: str, cid: str) -> str:
    return f"/api/voice-lora/{slug}/clips/{cid}/audio?t={sign_link('media', f'voice-lora/{slug}/{cid}', 6 * 3600)}"


def _vl_project(p: dict) -> dict:
    for c in p.get("clips", []):
        c["url"] = _vl_clip_url(p["slug"], c["id"])
    return p


async def _vl_upload(request: Request) -> tuple[bytes, str, dict]:
    form = await request.form()
    f = form.get("file")
    if f is None or not hasattr(f, "read"):
        raise HTTPException(400, "Chưa chọn file")
    return await f.read(), getattr(f, "filename", "") or "", {k: v for k, v in form.items() if isinstance(v, str)}


@app.get("/api/voice-lora")
def voice_lora_home(actor: Actor = Depends(current_actor)):
    vl = _vl()
    return {"projects": vl.list_projects(), "environment": vl.environment(), "consent_text": vl.CONSENT_TEXT,
            "presets": [{"key": k, **v} for k, v in vl.PRESETS.items()],
            "limits": {"clip_min_sec": vl.CLIP_MIN_SEC, "clip_max_sec": vl.CLIP_MAX_SEC, "min_clips": vl.MIN_TRAIN_CLIPS,
                       "min_minutes": vl.MIN_TRAIN_MINUTES, "good_minutes": vl.GOOD_MINUTES},
            "custom_model": get_settings().vieneu_custom_model or None, "tts_provider": get_settings().tts_provider}


@app.get("/api/voice-lora/env")
def voice_lora_env(force: bool = False, actor: Actor = Depends(current_actor)):
    return _vl().environment(force=force)


@app.post("/api/voice-lora/toolkit")
def voice_lora_toolkit(actor: Actor = Depends(require_owner)):
    return {"status": _vl().start_toolkit_download()}


class VoiceLoraNew(BaseModel):
    name: str = Field(..., max_length=60)
    gender: Literal["", "male", "female"] = ""
    description: str = Field("", max_length=120)
    consent: bool = False  # chứng nhận giọng của mình / người đọc đã đồng ý (bắt buộc)


@app.post("/api/voice-lora")
def voice_lora_create(body: VoiceLoraNew, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    p = _vl_call(_vl().create_project, body.name, body.gender, body.description, body.consent, actor.name)
    audit(db, actor.name, "voice_lora.create", "voice_lora", p["slug"], consent_attested=True)
    db.commit()
    return p


@app.post("/api/voice-lora/deactivate")
def voice_lora_deactivate(db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    try:
        out = _vl().deactivate(db, actor.name)
    except ValueError as e:
        db.rollback()
        raise HTTPException(400, str(e))
    audit(db, actor.name, "voice_lora.deactivate", "voice_lora", None)
    db.commit()
    return out


@app.get("/api/voice-lora/test-audio")
def voice_lora_test_audio(slug: str = Query(...), t: str = Query(...)):
    if not verify_link("media", f"voice-lora-test/{slug}", t):
        raise HTTPException(403, "Link hết hạn hoặc không hợp lệ")
    p = get_settings().artifacts_dir / "_tts_test" / f"voice_lora_{_vl().slugify(slug)}.wav"
    if not p.exists():
        raise HTTPException(404, "Chưa có câu đọc thử")
    return FileResponse(p, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.get("/api/voice-lora/{slug}")
def voice_lora_get(slug: str, actor: Actor = Depends(current_actor)):
    return _vl_project(_vl_call(_vl().get_project, slug))


@app.delete("/api/voice-lora/{slug}")
def voice_lora_delete(slug: str, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    _vl_call(_vl().delete_project, slug)
    audit(db, actor.name, "voice_lora.delete", "voice_lora", slug)
    db.commit()
    return {"deleted": slug}


@app.get("/api/voice-lora/{slug}/sentences")
def voice_lora_sentences(slug: str, actor: Actor = Depends(current_actor)):
    return {"sentences": _vl_call(_vl().sentences, slug)}


class VoiceLoraText(BaseModel):
    text: str = Field(..., max_length=100_000)


@app.post("/api/voice-lora/{slug}/sentences")
def voice_lora_add_sentences(slug: str, body: VoiceLoraText, actor: Actor = Depends(require_owner)):
    return {"added": _vl_call(_vl().add_sentences, slug, body.text), "sentences": _vl_call(_vl().sentences, slug)}


@app.post("/api/voice-lora/{slug}/clips")
async def voice_lora_add_clip(slug: str, request: Request, actor: Actor = Depends(require_owner)):
    """Một clip: ghi âm từ trình duyệt (webm/ogg/mp4) hoặc file wav/mp3/m4a/flac + lời đọc đúng từng chữ."""
    from starlette.concurrency import run_in_threadpool

    raw, fname, form = await _vl_upload(request)
    clip = await run_in_threadpool(_vl_call, _vl().add_clip, slug, raw, fname, form.get("text", ""),
                                   form.get("sentence_key") or None, form.get("source") or "upload", form.get("replace_id") or None)
    clip["url"] = _vl_clip_url(slug, clip["id"])
    return {"clip": clip, "project": _vl_call(_vl().get_project, slug) | {"clips": None}}


@app.patch("/api/voice-lora/{slug}/clips/{cid}")
def voice_lora_clip_text(slug: str, cid: str, body: VoiceLoraText, actor: Actor = Depends(require_owner)):
    c = _vl_call(_vl().update_clip_text, slug, cid, body.text)
    return c | {"url": _vl_clip_url(slug, cid)}


@app.delete("/api/voice-lora/{slug}/clips/{cid}")
def voice_lora_clip_delete(slug: str, cid: str, actor: Actor = Depends(require_owner)):
    _vl_call(_vl().delete_clip, slug, cid)
    return {"deleted": cid}


@app.get("/api/voice-lora/{slug}/clips/{cid}/audio")
def voice_lora_clip_audio(slug: str, cid: str, t: str = Query(...)):
    if not verify_link("media", f"voice-lora/{slug}/{cid}", t):
        raise HTTPException(403, "Link hết hạn hoặc không hợp lệ")
    p = _vl_call(_vl().clip_path, slug, cid)
    if not p.exists():
        raise HTTPException(404, "Không có file audio")
    return FileResponse(p, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.post("/api/voice-lora/{slug}/import-zip")
async def voice_lora_import(slug: str, request: Request, actor: Actor = Depends(require_owner)):
    from starlette.concurrency import run_in_threadpool

    raw, _, _ = await _vl_upload(request)
    return await run_in_threadpool(_vl_call, _vl().import_zip, slug, raw)


class VoiceLoraTrain(BaseModel):
    preset: str = "chuan"


@app.post("/api/voice-lora/{slug}/train")
def voice_lora_train(slug: str, body: VoiceLoraTrain = Body(default=VoiceLoraTrain()), db: Session = Depends(get_db),
                     actor: Actor = Depends(require_owner)):
    p = _vl_call(_vl().start_training, slug, body.preset)
    audit(db, actor.name, "voice_lora.train", "voice_lora", slug, preset=body.preset)
    db.commit()
    return _vl_project(p)


@app.post("/api/voice-lora/{slug}/cancel")
def voice_lora_cancel(slug: str, actor: Actor = Depends(require_owner)):
    return _vl_project(_vl_call(_vl().cancel_training, slug))


@app.get("/api/voice-lora/{slug}/log")
def voice_lora_log(slug: str, lines: int = 200, actor: Actor = Depends(current_actor)):
    return {"log": _vl_call(_vl().read_log, slug, lines)}


@app.post("/api/voice-lora/{slug}/activate")
def voice_lora_activate(slug: str, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    try:
        out = _vl().activate(db, slug, actor.name)
    except ValueError as e:  # VoiceLoraError hoặc cấu hình không hợp lệ
        db.rollback()
        raise HTTPException(400, str(e))
    audit(db, actor.name, "voice_lora.activate", "voice_lora", slug)
    db.commit()
    return out


class VoiceLoraTest(BaseModel):
    text: str = Field("Xin chào các bạn, đây là giọng đọc riêng của kênh. Hôm nay chúng ta cùng tìm hiểu chi phí sạc một chiếc "
                      "xe điện trong một tháng.", max_length=500)


@app.post("/api/voice-lora/{slug}/test")
def voice_lora_test(slug: str, body: VoiceLoraTest = Body(default=VoiceLoraTest()), actor: Actor = Depends(require_owner)):
    """Đọc thử bằng giọng riêng ĐANG DÙNG (đúng bộ đọc của pipeline video)."""
    import time as _t

    import numpy as np

    from ..config import reset_settings_cache
    from ..providers import get_tts
    from ..services.tts.base import normalize_vi
    from ..services.tts.pipeline import segment_qc, write_wav

    p = _vl_call(_vl().get_project, slug)
    if not p["active"]:
        raise HTTPException(409, "Bấm 'Dùng giọng này' trước, rồi mới đọc thử")
    reset_settings_cache()
    tts = get_tts()
    if tts.name != "vieneu_local":
        raise HTTPException(409, f"Bộ đọc hiện tại là '{tts.name}' — chọn 'auto' hoặc 'vieneu_local' ở Thiết lập → Giọng đọc VieNeu")
    t0 = _t.time()
    audio = np.asarray(tts.synthesize_one(normalize_vi(body.text), p["voice_name"]), dtype=np.float32).reshape(-1)
    out = get_settings().artifacts_dir / "_tts_test" / f"voice_lora_{slug}.wav"
    write_wav(out, audio, tts.sample_rate)
    return {"seconds_to_generate": round(_t.time() - t0, 1), "qc": segment_qc(audio, tts.sample_rate, body.text),
            "url": f"/api/voice-lora/test-audio?slug={slug}&t={sign_link('media', f'voice-lora-test/{slug}', 3600)}&v={int(t0)}"}


# ------------------------------------------------------------------ cấu hình API (trang Thiết lập)

@app.get("/api/config")
def config_get(request: Request, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    from ..runtime_config import describe

    return describe(db) | {"local_access": is_trusted_local(request)}


class ConfigUpdate(BaseModel):
    values: dict = Field(default_factory=dict)
    clear: list[str] = Field(default_factory=list)


@app.put("/api/config")
def config_put(body: ConfigUpdate, db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Lưu cấu hình. Trường bí mật để trống = giữ nguyên. Không có trường nào điều khiển privacy (luôn private)."""
    from ..runtime_config import describe, save

    try:
        res = save(db, body.values, body.clear, actor.name)
    except ValueError as e:
        db.rollback()
        raise HTTPException(400, str(e))
    return {"updated": res.updated, "cleared": res.cleared, "restart_needed": res.restart_needed,
            "demo_purged": res.demo_purged, **describe(db)}


@app.get("/api/demo-data")
def demo_data(db: Session = Depends(get_db), actor: Actor = Depends(require_owner)):
    """Dữ liệu DEMO sẽ bị xoá khi chuyển sang production (để hiện hộp xác nhận)."""
    from ..demo import demo_data_summary

    return demo_data_summary(db)


@app.post("/api/config/test/{service}")
def config_test(service: str, send_test: bool = False, actor: Actor = Depends(require_owner)):
    from ..config import reset_settings_cache
    from ..services.connection_tests import TESTS

    if service not in TESTS:
        raise HTTPException(404, "Dịch vụ không hỗ trợ kiểm tra")
    reset_settings_cache()
    s = get_settings()
    if service == "telegram":
        return TESTS[service](s, send_test=send_test)
    return TESTS[service](s)


# ------------------------------------------------------------------ API không tồn tại → JSON 404 rõ ràng
# Phải khai báo SAU mọi route /api/* ở trên và TRƯỚC khi gắn giao diện web; nếu không, đường dẫn /api lạ
# rơi xuống StaticFiles và trả về nguyên trang 404 HTML của Next.js (giao diện in cả cục HTML ra màn hình).

@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def api_not_found(rest: str, request: Request):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=404, content={"detail": (
        f"Máy chủ không có API {request.method} /api/{rest}. Thường do đã cập nhật code nhưng cửa sổ máy chủ cũ "
        "vẫn đang chạy: tắt cửa sổ đó (Ctrl+C) rồi mở lại start.bat.")})


# ------------------------------------------------------------------ giao diện web (Next.js static export)

WEB_DIST = Path(__file__).resolve().parents[1] / "web_dist"
if WEB_DIST.is_dir() and (WEB_DIST / "index.html").exists():
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=str(WEB_DIST), html=True), name="web")
else:
    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def no_web():
        return ("<h3>EV Creator Studio API đang chạy.</h3><p>Chưa có giao diện web đã build "
                "(backend/ev_studio/web_dist). Chạy <code>python run.py --build-web</code> hoặc xem <a href='/docs'>/docs</a>.</p>")
