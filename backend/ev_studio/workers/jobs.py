"""12 worker jobs + pipeline đầu-cuối. Mỗi job: idempotent, có checkpoint, cập nhật state machine."""
from __future__ import annotations

import json
import logging
import re
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import MIN_VIDEO_SECONDS, get_settings
from ..error_log import was_logged
from ..errors import BlockedByCredentials, ChannelMismatch, GateBlocked, PermanentError, PrivacyViolation, RetryableError
from ..models import (
    AppSetting, Asset, AssetLicense, Channel, Claim, CostUsage, NewsItem, Render, ResearchPack, ReviewEvent, Scene,
    ScriptVersion, SEOVariant, Story, TelegramCallbackToken, TelegramMessage, TTSSegment, YouTubeUpload, now,
)
from ..providers import Providers, youtube_mode
from ..security import audit, random_token, redact, sign_link
from ..services import fact_checker as fc
from ..services import media_qa, renderer, seo, storyboard, subtitles, thumbnail
from ..services.claude_writer import load_prompts
from ..services.llm import estimate_usd
from ..services.media import graphics
from ..services.media.finders import download
from ..services.media.license_gate import evaluate, file_sha256
from ..services.script_qa import run_script_qa
from ..services.telegram.bot import build_buttons, build_review_message
from ..services.tts.base import chunk_script
from ..services.tts.pipeline import synthesize
from ..services.youtube.privacy import PRIVATE, build_insert_body
from ..state_machine import HAS_PRIVATE_UPLOAD, StoryState as S
from .orchestrator import acquire_lease, fail_story, input_hash, release_lease, run_job, transition

log = logging.getLogger(__name__)


class DurationOutOfRange(GateBlocked):
    auto_handled = True  # pipeline tự viết lại kịch bản → không ghi vào Nhật ký lỗi

    def __init__(self, seconds: float):
        self.seconds = seconds
        super().__init__(f"Thời lượng {seconds:.1f}s ngoài khoảng mục tiêu")


# ------------------------------------------------------------------ helpers

def story_dir(story: Story) -> Path:
    d = get_settings().artifacts_dir / story.id
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_setting(session: Session, key: str, default=None):
    row = session.get(AppSetting, key)
    return row.value if row else default


def set_setting(session: Session, key: str, value) -> None:
    row = session.get(AppSetting, key)
    if row:
        row.value = value
    else:
        session.add(AppSetting(key=key, value=value))


def record_cost(session: Session, story: Story | None, job_type: str, usage: dict, is_demo: bool) -> None:
    if not usage or not (usage.get("input_tokens") or usage.get("output_tokens")):
        return
    usd = estimate_usd(usage)
    sid = story.id if story else None
    svc = usage.get("provider") or "anthropic"
    session.add(CostUsage(story_id=sid, job_type=job_type, service=svc, units=usage.get("input_tokens", 0),
                          unit_type="input_tokens", estimated_usd=usd, is_demo=is_demo))
    session.add(CostUsage(story_id=sid, job_type=job_type, service=svc, units=usage.get("output_tokens", 0),
                          unit_type="output_tokens", estimated_usd=0, is_demo=is_demo))


def story_claims(session: Session, story: Story) -> list[Claim]:
    return list(session.scalars(select(Claim).where(Claim.news_item_id == story.news_item_id, Claim.status != "removed")))


def story_sources(news: NewsItem) -> list[dict]:
    out = []
    for i, s in enumerate(news.supporting_sources or []):
        out.append({"source_id": s["source_id"], "url": s["url"], "publisher": s.get("publisher"),  # không gửi full text
                    "published_at": s.get("published_at"), "trust_tier": s.get("trust_tier"),
                    "type": "primary" if s.get("trust_tier") == 1 else "secondary"})
    return out


def current_script(session: Session, story: Story) -> ScriptVersion:
    sv = session.get(ScriptVersion, story.current_script_version_id) if story.current_script_version_id else None
    if sv is None:
        raise PermanentError("Story chưa có kịch bản")
    return sv


def latest_pack(session: Session, story: Story) -> ResearchPack:
    rp = session.scalar(select(ResearchPack).where(ResearchPack.story_id == story.id).order_by(ResearchPack.version.desc()))
    if rp is None:
        raise PermanentError("Chưa có ResearchPack")
    return rp


def claim_dicts(claims: list[Claim]) -> list[dict]:
    return [{"claim_key": c.claim_key, "text": c.text, "status": c.status, "source_ids": c.source_ids,
             "claim_type": c.claim_type, "value": c.value, "unit": c.unit, "date_scope": c.date_scope,
             "is_key": c.is_key, "subject": c.subject} for c in claims]


# ------------------------------------------------------------------ 1–2. tin & fact-check

def fact_check_job(session: Session, story: Story, p: Providers) -> dict:
    """Lớp xác minh lại theo story (sau khi biên tập viên sửa/loại claim) + freshness."""
    claims = story_claims(session, story)
    news = story.news_item
    refs = {s["source_id"]: fc.SourceRef(s["source_id"], s["url"], s.get("publisher") or "", int(s.get("trust_tier") or 3),
                                         s.get("published_at"), s.get("text") or (news.raw_excerpt if s["source_id"] == "s1" else None))
            for s in (news.supporting_sources or [])}
    rechecked = fc.check_claims([{**d, "source_url": c.source_url, "evidence_excerpt": c.evidence_excerpt,
                                  "status": "inference" if c.status == "inference" else d["status"]}
                                 for c, d in zip(claims, claim_dicts(claims))], refs)
    for c, r in zip(claims, rechecked):
        if c.status in ("contested",) and "Mâu thuẫn với bài khác" in (c.verification_reason or ""):
            continue  # giữ trạng thái tranh cãi liên bài cho tới khi biên tập viên xử lý
        if c.editor_note and c.status == "verified" and c.verification_reason and c.verification_reason.startswith("Biên tập viên"):
            continue  # đã được biên tập viên xác minh thủ công với nguồn
        c.status, c.verification_reason = r["status"], r["verification_reason"]
    if fc.off_mode():  # bỏ qua mọi luật xác minh: không chặn, không gọi mạng kiểm tra lại nguồn
        story.freshness_checked_at = now()
        return {"verified": sum(c.status == "verified" for c in claims), "claims": len(claims), "mode": "off"}
    analysis = fc.analysis_mode()
    blockers = fc.blocking_claims(claims, analysis)
    if not any(fc.is_fact(c.status) and c.is_key for c in claims):
        blockers.append("Không có claim trọng yếu nào có nguồn để phân tích" if analysis
                        else "Không có claim trọng yếu nào đã xác minh")
    if blockers:
        raise GateBlocked(blockers)
    probs = fc.freshness_check(claims, is_demo=story.is_demo)
    if probs and analysis:
        # Chế độ phân tích: nguồn đổi/không mở được không làm dừng video — claim liên quan chuyển thành "đã đưa tin"
        # (kịch bản ghi "theo <báo>" như mọi tin chưa xác minh)
        bad = {c.claim_key for c in claims for pr in probs if c.claim_key in pr}
        for c in claims:
            if c.claim_key in bad and c.status == "verified":
                c.status, c.verification_reason = "reported", "Nguồn đã thay đổi/không kiểm tra lại được — chỉ nói \"theo bài đã đăng\""
        probs = []
    if probs:
        raise GateBlocked(probs)
    story.freshness_checked_at = now()
    return {"verified": sum(c.status == "verified" for c in claims), "reported": sum(c.status == "reported" for c in claims),
            "claims": len(claims), "mode": "analysis" if analysis else "strict"}


# ------------------------------------------------------------------ 3. research

def research_job(session: Session, story: Story, p: Providers) -> dict:
    news = story.news_item
    claims = story_claims(session, story)
    usable = [d for d in claim_dicts(claims) if fc.is_fact(d["status"]) or d["status"] == "inference"]
    avoid = [d for d in claim_dicts(claims) if not fc.is_fact(d["status"]) and d["status"] not in ("inference", "removed")]
    sources = story_sources(news)
    recent = [t for (t,) in session.execute(select(Story.topic).where(Story.id != story.id).order_by(Story.created_at.desc()).limit(10))]
    ctx = {"news": {"title": news.title, "url": news.url, "publisher": news.publisher,
                    "published_at": news.published_at.isoformat() if news.published_at else None,
                    "effective_from": news.effective_from.isoformat() if news.effective_from else None,
                    "effective_to": news.effective_to.isoformat() if news.effective_to else None},
           "sources": sources, "claims": usable, "recent_topics": recent, "pillar": story.pillar, "story_id": story.id}
    known = {s["source_id"] for s in sources}
    from ..services import topic_video

    own_topic = topic_video.is_topic(news)
    try:
        w = p.get_writer()
        llm, usage = w.research_pack(ctx)
        record_cost(session, story, "ResearchJob", usage, w.is_demo)
        model, is_demo = getattr(w, "model", w.name), w.is_demo
    except (BlockedByCredentials, GateBlocked) as e:  # GateBlocked gồm BudgetExceeded (hết ngân sách AI)
        from ..agents.budget import BudgetExceeded
        from ..services import web_claude

        if (isinstance(e, GateBlocked) and not isinstance(e, BudgetExceeded)) or not (web_claude.on(story) or own_topic):
            raise
        # Viết bằng Claude web mà chưa có API key / hết ngân sách API: gói nghiên cứu cơ bản từ tin + claim (không gọi AI);
        # Claude trên web tự phân tích từ dữ liệu trong prompt
        from ..services.claude_writer import DemoWriter

        llm, _ = DemoWriter().research_pack(ctx)
        llm["source_ids"] = [x for x in llm.get("source_ids", []) if x in known] or sorted(known)[:1]
        model, is_demo = "basic-no-ai", False
    unknown = set(llm.get("source_ids", [])) - known
    if unknown and own_topic:  # chủ đề tự nhập có thể không có nguồn: bỏ mã nguồn lạ thay vì dừng
        llm["source_ids"] = [x for x in llm.get("source_ids", []) if x in known]
        unknown = set()
    if unknown:
        raise RetryableError(f"ResearchPack nhắc source_id không tồn tại: {sorted(unknown)}")
    if llm.get("blocking_issues"):
        if fc.off_mode():  # không xác minh: vấn đề AI nêu ra chỉ ghi lại làm lưu ý, không dừng video
            llm["risk_notes"] = list(llm.get("risk_notes") or []) + [f"Lưu ý: {b}" for b in llm["blocking_issues"]]
            llm["blocking_issues"] = []
        else:
            raise GateBlocked([f"ResearchPack: {b}" for b in llm["blocking_issues"]])
    version = (session.scalar(select(func.max(ResearchPack.version)).where(ResearchPack.story_id == story.id)) or 0) + 1
    content = {**llm, "topic": story.topic, "pillar": story.pillar, "news": ctx["news"], "sources": sources,
               "claims": usable, "claims_to_avoid": avoid}
    if not story.core_question:
        story.core_question = llm.get("core_question") or story.topic
    rp = ResearchPack(story_id=story.id, version=version, content=content, model=model, is_demo=is_demo)
    session.add(rp)
    session.flush()
    return {"research_pack_id": rp.id, "version": version}


# ------------------------------------------------------------------ 4. script

def _special_requests(session: Session, story: Story) -> str:
    """Ghi chú biên tập của chủ kênh + định hướng nội dung của Ban Tăng trưởng (định hướng, không phải dữ kiện)."""
    from ..agents.growth import content_guidance

    parts = [story.editorial_notes or ""]
    g = content_guidance(session)
    if g:
        parts.append(f"Định hướng kênh từ Ban Tăng trưởng (chỉ là định hướng biên tập, không phải dữ kiện): {g}")
    return "\n".join(p for p in parts if p).strip()


def script_ctx(session: Session, story: Story, actual_audio_seconds: float | None = None,
               prev: ScriptVersion | None = None) -> dict:
    """Dữ liệu đưa vào prompt Biên kịch (dùng chung cho Claude API và Claude web dán tay)."""
    s = get_settings()
    rp = latest_pack(session, story)
    if prev is None and story.current_script_version_id:
        prev = session.get(ScriptVersion, story.current_script_version_id)
    recent_topics = [{"title": t} for (t,) in session.execute(
        select(Story.topic).where(Story.id != story.id).order_by(Story.created_at.desc()).limit(10))]
    ctx = {"pillar": story.pillar, "research_pack": rp.content, "claims_to_avoid": rp.content.get("claims_to_avoid", []),
           "recent_topics": recent_topics, "core_question": story.core_question or story.topic,
           "special_requests": _special_requests(session, story), "target_duration_seconds": s.duration_target_seconds,
           "min_duration_seconds": s.duration_min_seconds, "max_duration_seconds": s.duration_max_seconds,
           "actual_audio_seconds": actual_audio_seconds,
           "previous_spoken_script": prev.spoken_script if (prev and actual_audio_seconds) else None, "story_id": story.id}
    return ctx


def script_job(session: Session, story: Story, p: Providers, actual_audio_seconds: float | None = None) -> dict:
    ctx = script_ctx(session, story, actual_audio_seconds)
    w = p.get_writer()
    out, usage = w.write_script(ctx)
    record_cost(session, story, "ScriptJob", usage, w.is_demo)
    by = w.name if usage.get("source") in (None, "anthropic", "openai") else f"{w.name}:{usage['source']}"
    try:
        return save_script_version(session, story, out, created_by=by, model=usage.get("model") or getattr(w, "model", w.name),
                                   is_demo=w.is_demo, change_note=f"Viết lại theo ACTUAL_AUDIO_SECONDS={actual_audio_seconds}" if actual_audio_seconds else "Bản đầu")
    except GateBlocked as e:
        if not w.is_demo:
            from ..agents import learning

            learning.on_script_qa_failed(session, story.id, e.reasons)
            session.commit()
        raise


def _override_script(sv: ScriptVersion, by: str = "cài đặt: Bỏ qua mọi kiểm tra", force: bool = False) -> bool:
    """Cho qua một kịch bản trượt Script QA (công tắc Bỏ qua mọi kiểm tra, hoặc chủ kênh bấm nút). False nếu còn lỗi không bỏ được."""
    from ..services import quality_gates as qg

    if sv.qa_passed or not (force or qg.skip_on()) or not (sv.spoken_script or "").strip():
        return False
    ov = qg.override(sv.qa or {}, "script", by)
    if ov is None:
        return False
    sv.qa, sv.qa_passed = ov, True
    return True


def content_rules_on() -> bool:
    from ..services import content_rules

    return content_rules.on()


def title_keywords(story: Story) -> list[str]:
    news = story.news_item
    return [k for k in [*(news.model_names or []), *(news.entities or [])][:8] if k] if news else []


def _publishers(news) -> list[str]:
    return [x for x in dict.fromkeys([news.publisher or ""] + [s.get("publisher") or "" for s in (news.supporting_sources or [])]) if x]


def save_script_version(session: Session, story: Story, out: dict, *, created_by: str, model: str | None, is_demo: bool,
                        change_note: str) -> dict:
    from ..services import quality_gates as qg
    from ..services.script_qa import clean_for_tts

    if qg.skip_on() and out.get("spoken_script"):  # "Bỏ qua mọi kiểm tra": tự làm sạch lời đọc thay vì chặn
        cleaned = clean_for_tts(out["spoken_script"])
        if cleaned != out["spoken_script"]:
            out = {**out, "spoken_script": cleaned}
            teaser = (out.get("closing_teaser") or "").strip()
            if teaser and not cleaned.rstrip().endswith(clean_for_tts(teaser).rstrip()):
                out["closing_teaser"] = cleaned.split("\n")[-1].strip()
    rp = latest_pack(session, story)
    news = story.news_item
    from ..services import content_rules

    rules_report = None
    if out.get("spoken_script") and content_rules.on():  # 4 quy tắc kênh: tự bỏ câu vi phạm, không chặn
        corpus = [news.title, news.raw_excerpt, story.topic, story.editorial_notes or "", json.dumps(rp.content, ensure_ascii=False)]
        corpus += [x.get("text") or "" for x in (news.supporting_sources or [])]
        corpus += [f"{c.text} {c.value or ''} {c.unit or ''}" for c in story_claims(session, story)]
        from ..services.own_essay import is_essay

        out, rules_report = content_rules.enforce(out, corpus, check_numbers=not is_essay(news))
    if out.get("spoken_script"):  # chấm sức hút 3 tiêu đề; chế độ giật tít tự chọn tiêu đề mạnh nhất
        from ..services.hooks import apply_title_pick

        out = apply_title_pick(out, keywords=title_keywords(story))
    pack_claims = rp.content["claims"] + rp.content.get("claims_to_avoid", [])
    source_texts = [news.raw_excerpt] + [x.get("text") or "" for x in (news.supporting_sources or [])]
    supported = " ".join(c["text"] for c in rp.content["claims"] if fc.is_fact(c["status"])) + " " + news.raw_excerpt
    recent_scripts = [t for (t,) in session.execute(
        select(ScriptVersion.spoken_script).where(ScriptVersion.story_id != story.id).order_by(ScriptVersion.created_at.desc()).limit(10))]
    qa = run_script_qa(out, pack_claims=pack_claims, source_texts=source_texts, recent_scripts=recent_scripts,
                       supported_phrases_text=supported, is_demo=is_demo, publishers=_publishers(news))
    if rules_report is not None:
        for c in content_rules.checks(rules_report):
            qa.add(c["name"], c["ok"], c["detail"], blocking=False)
    version = (session.scalar(select(func.max(ScriptVersion.version)).where(ScriptVersion.story_id == story.id)) or 0) + 1
    from ..services import quality_gates as qg

    qa_doc, qa_ok = qa.as_dict(), qa.passed
    if not qa_ok and qg.skip_on():  # "Bỏ qua mọi kiểm tra": lỗi Script QA thành cảnh báo
        ov = qg.override(qa_doc, "script", "cài đặt: Bỏ qua mọi kiểm tra")
        if ov is not None:
            qa_doc, qa_ok = ov, True
    sv = ScriptVersion(story_id=story.id, version=version, parent_version_id=story.current_script_version_id, content=out,
                       spoken_script=out["spoken_script"], word_count=len(out["spoken_script"].split()), qa=qa_doc,
                       qa_passed=qa_ok, created_by=created_by, change_note=change_note, prompt_hash=load_prompts().sha256,
                       model=model, is_demo=is_demo)
    session.add(sv)
    session.flush()
    story.current_script_version_id = sv.id
    session.commit()  # giữ bản lỗi QA để biên tập viên xem/sửa
    if not qa_ok:
        raise GateBlocked([f"Script QA: {c['name']} — {c['detail']}" for c in qa.checks if c["blocking"] and not c["ok"]])
    return {"script_version_id": sv.id, "version": version, "words": sv.word_count,
            **({"qa_warnings": len(qa_doc.get("warnings", []))} if qa_doc.get("overridden_by") else {})}


# ------------------------------------------------------------------ 5. TTS

def tts_job(session: Session, story: Story, p: Providers) -> dict:
    s = get_settings()
    sv = current_script(session, story)
    tts = p.get_tts()
    hints = {h["term"]: h["suggested_reading"] for h in sv.content.get("production_notes", {}).get("pronunciation_hints", [])}
    chunks = chunk_script(sv.spoken_script, extra_rules=hints)  # CHỈ spoken_script được đọc
    voice = get_setting(session, "voice", s.vieneu_voice)
    d = story_dir(story) / f"audio_v{sv.version}"
    m = synthesize(chunks, tts, voice, d, s.artifacts_dir / "_tts_cache")
    for old in session.scalars(select(TTSSegment).where(TTSSegment.script_version_id == sv.id)):
        session.delete(old)
    for seg in m.segments:
        session.add(TTSSegment(script_version_id=sv.id, idx=seg["idx"], segment_key=seg["segment_key"],
                               paragraph_idx=seg["paragraph_idx"], text=seg["text"], tts_text=seg["tts_text"],
                               text_hash=seg["text_hash"], voice=voice, model_version=tts.model_version, path=seg["path"],
                               duration=seg["duration"], start=seg["start"], end=seg["end"], qc=seg["qc"], cache_hit=seg["cache_hit"]))
    sv.actual_audio_seconds = m.duration
    bad = [x["segment_key"] for x in m.segments if not x["qc"]["ok"]]
    out = {"audio_path": str(m.path), "duration": m.duration, "segments": len(m.segments), "voice": voice,
           "cache_hits": sum(x["cache_hit"] for x in m.segments), "qc_issues": bad, "is_demo": tts.is_demo}
    from ..services import quality_gates as qg

    if bad and not tts.is_demo and not qg.skip_on():  # "Bỏ qua mọi kiểm tra" / luật kênh cá nhân: chỉ ghi lại, không chặn
        raise GateBlocked([f"TTS QC lỗi ở {', '.join(bad[:10])} — nghe lại/sửa đoạn"])
    lo, hi = s.duration_min_seconds, s.duration_max_seconds
    from ..services.own_essay import is_essay

    if is_essay(story.news_item):  # bài luận chủ kênh tự viết: giữ nguyên độ dài, chỉ cần không dưới 10 phút
        lo, hi = min(s.duration_min_seconds, MIN_VIDEO_SECONDS), float("inf")
    if not (lo <= m.duration <= hi):
        session.commit()  # lưu duration đo thật để hiển thị
        raise DurationOutOfRange(m.duration)
    if not tts.is_demo:
        from ..agents import learning

        learning.on_audio_measured(session, sv.word_count, m.duration)  # Phòng Biên kịch học tốc độ đọc thật
    return out


# ------------------------------------------------------------------ 6. media

def _scene_inputs(session: Session, story: Story) -> tuple[ScriptVersion, list[dict], float]:
    sv = current_script(session, story)
    segs = [{"segment_key": t.segment_key, "paragraph_idx": t.paragraph_idx, "text": t.text, "start": t.start, "end": t.end}
            for t in session.scalars(select(TTSSegment).where(TTSSegment.script_version_id == sv.id).order_by(TTSSegment.idx))]
    if not segs:
        raise PermanentError("Chưa có audio segment")
    return sv, segs, sv.actual_audio_seconds


def _style(story: Story) -> str:
    from ..services.media import illustration as il

    return il.style_for(story)


def _plan_path(story: Story, sv: ScriptVersion) -> Path:
    return story_dir(story) / f"shotplan_v{sv.version}.json"


def media_job(session: Session, story: Story, p: Providers) -> dict:
    """Phòng Đạo diễn lên cảnh quay → tìm tư liệu THEO TỪNG TỪ KHOÁ (video B-roll trước, rồi ảnh) → license gate → tải."""
    import json

    from ..services import shotplan

    s = get_settings()
    news = story.news_item
    models = news.model_names or []
    sv, segs, total = _scene_inputs(session, story)
    scenes = storyboard.group_segments(segs, total)
    verified = [{"claim_key": c.claim_key, "text": c.text, "value": c.value, "unit": c.unit}
                for c in story_claims(session, story) if fc.is_fact(c.status)]
    brain = None
    if not story.is_demo:
        try:
            brain = getattr(p.get_writer(), "brain", None)
        except BlockedByCredentials:
            brain = None
    main = shotplan.main_subject([x.text for x in scenes], sv.content["title_options"][sv.content["selected_title_index"]]["title"])
    plan = shotplan.plan_shots([{"idx": x.idx, "text": x.text, "start": x.start, "end": x.end} for x in scenes],
                               claims=verified, claim_map=sv.content.get("editorial_claim_map", []),
                               title=sv.content["title_options"][sv.content["selected_title_index"]]["title"],
                               pillar=story.pillar, brain=brain, story_id=story.id,
                               explainer=_style(story) == "giai_thich")
    queries: list[str] = []
    for sh in plan:
        if sh["query_en"] not in queries:
            queries.append(sh["query_en"])
    queries = queries[: max(1, s.stock_max_queries)]
    adir = story_dir(story) / "assets"
    cache = s.artifacts_dir / "_stock_cache"
    approved, rejected, by_query, errors = 0, 0, {}, []
    from ..services import visual_variety as vv

    recent = vv.recent_channel_usage(session, story)  # tư liệu đã lên hình ở video khác của kênh (21 ngày) → dùng sau cùng
    skipped_recent = 0

    def take(fa, query):
        nonlocal approved, rejected
        exists = session.scalar(select(Asset).where(Asset.story_id == story.id, Asset.source_url == fa.source_url,
                                                    Asset.local_path == fa.local_path)) if fa.source_url or fa.local_path else None
        if exists:
            if exists.review_status == "approved":
                by_query.setdefault(query, []).append(exists.id)
            return
        dec = evaluate(fa.__dict__, story_models=models)
        a = Asset(story_id=story.id, provider=fa.provider, source_url=fa.source_url, creator=fa.creator,
                  model_name=fa.model_name, year=fa.year, scene_description=fa.scene_description, media_type=fa.media_type,
                  review_status=dec.status, rejection_reason=None if dec.status == "approved" else dec.reason,
                  is_ai_generated=fa.is_ai_generated, is_illustration=dec.is_illustration, is_demo=fa.is_demo)
        a.license = AssetLicense(license_name=fa.license_name, license_url=fa.license_url,
                                 allowed_commercial=fa.allowed_commercial, attribution_required=fa.attribution_required,
                                 attribution_text=fa.attribution_text, permission_proof=fa.permission_proof)
        if dec.status == "approved":
            path = download(fa, adir, cache_dir=cache)  # CHỈ tải sau khi gate cho phép
            a.local_path, a.content_hash, a.downloaded_at = str(path), file_sha256(path), now()
            approved += 1
        else:
            rejected += 1
        session.add(a)
        session.flush()
        if dec.status == "approved":
            by_query.setdefault(query, []).append(a.id)
        audit(session, "system", f"asset.{dec.status}", "asset", a.id, reason=dec.reason, provider=fa.provider)

    # Kiểu HOẠT HÌNH VẼ TAY: tranh AI cùng phong cách thay video tư liệu (không đủ tranh → video tư liệu như thường)
    from ..services.media import illustration as il

    ill = _illustrate(session, story, s, plan, take, by_query) if il.style_for(story) == "hoat_hinh" else None
    ai_made, ai_notes = (ill or {}).get("made", 0), (ill or {}).get("notes", [])
    if not (ill and ill.get("scene_group")):
        for finder in p.get_finders():
            if finder.name == "own_library":  # thư viện chủ kênh: theo mẫu xe + chủ đề chung
                for fa in finder.search(" ".join(models + ["xe điện", "electric car", "trạm sạc", "charging"])):
                    take(fa, "__library__")
                continue
            for q in queries:
                if getattr(finder, "fill_only", False) and by_query.get(q):
                    continue  # nguồn ảnh phụ: chỉ tìm cho từ khoá chưa có video/ảnh (tiết kiệm lượt gọi API)
                want = 2 if finder.name.endswith("_video") else 1
                if finder.name.endswith("_video") and main is not None and shotplan.on_topic(q, main):
                    want = 3  # chủ đề chính của video (vd. ô tô): lấy nhiều cảnh quay hơn
                try:  # lấy dư kết quả rồi bỏ tư liệu kênh đã dùng gần đây (kho ảnh luôn trả cùng nhóm kết quả đầu)
                    found = finder.search(q, want * 4 if recent else want * 2)
                except RetryableError as e:  # hết lượt/mất mạng: giữ tư liệu đã có, phần còn lại dùng đồ họa
                    errors.append(f"{finder.name}: {e}")
                    log.warning("Tìm tư liệu '%s' qua %s dừng: %s", q, finder.name, e, extra={"evcs_story_id": story.id})
                    break
                found = vv.keep_relevant(found, q)  # đúng chủ đề trước
                picked = vv.prefer_fresh(found, recent, want, len(by_query.get(q, [])))
                skipped_recent += len(found) - len(picked) if recent else 0
                for fa in picked:
                    try:
                        take(fa, q)
                    except RetryableError as e:
                        errors.append(f"tải {fa.provider}: {e}")
        # Ảnh minh họa AI (Cloudflare miễn phí trước, rồi fal.ai): chỉ cho từ khoá chưa có video/ảnh thật, tối đa N ảnh/video
        missing = [q for q in queries if not by_query.get(q)]
        if missing and s.ai_images_per_video > 0:
            from ..services.media.ai_images import AIImageMaker, as_found_asset, providers_in_order

            if providers_in_order(s):
                prompts = {}
                for sh in plan:
                    prompts.setdefault(sh["query_en"], sh.get("image_prompt_en") or "")
                maker = AIImageMaker(s, s.artifacts_dir / "_ai_cache", session, story.id)
                for k, q in enumerate(missing[: s.ai_images_per_video]):
                    g = maker.make(q, prompts.get(q), seed=int(hashlib_sha(q), 16) % 2_147_483_647)
                    if g is None:
                        break  # mọi nguồn đều hết lượt/hết tiền/lỗi → phần còn lại dùng nền đồ họa
                    take(as_found_asset(g, q), q)
                ai_made, ai_notes = maker.made, maker.notes[:5]
                session.commit()  # lưu bộ đếm ảnh/ngày ngay
    # Kiểu GIẢI THÍCH: tranh hoạt hình chibi cho ~15% cảnh nói về con người / tình huống (không trùng cảnh slide)
    chibi = None
    if _style(story) == "giai_thich" and s.explainer_cartoons_per_video > 0:
        claim_info_m = {c["claim_key"]: {"text": c["text"], "value": c["value"], "unit": c["unit"]} for c in verified}
        _, want = _explainer_plan(sv, scenes, segs, total, {x["idx"]: x for x in plan}, claim_info_m,
                                  bool(news.effective_to or news.effective_from), s.explainer_cartoons_per_video)
        chibi = _make_cartoons(session, story, s, want, take, by_query) | {"planned": len(want)}
        ai_made += chibi["made"]
        ai_notes = (ai_notes or []) + chibi["notes"]
    plan_doc = {"scenes": len(scenes), "plan": plan, "queries": queries, "cartoons": chibi,
                "main_subject": shotplan.TOPICS[main][1][0] if main is not None else None,
                "illustration": ill if ill and ill.get("scene_group") else None, "assets_by_query": by_query, "errors": errors[:10],
                "planner": plan[0]["source"] if plan else None, "ai_images_made": ai_made, "ai_notes": ai_notes,
                "recent_channel_assets": len(recent), "skipped_recent": skipped_recent}
    pp = _plan_path(story, sv)
    pp.parent.mkdir(parents=True, exist_ok=True)
    pp.write_text(json.dumps(plan_doc, ensure_ascii=False, indent=1), encoding="utf-8")
    videos = sum(len(v) for k, v in by_query.items() if k != "__library__")
    return {"approved": approved, "rejected": rejected, "queries": len(queries), "planner": plan_doc["planner"],
            "stock_assets": videos, "ai_images_made": ai_made, "fallback_internal_graphics": approved == 0,
            "skipped_recent": skipped_recent,
            "errors": (errors + ai_notes)[:5]}


def _illustrate(session: Session, story: Story, s, plan: list[dict], take, by_query: dict) -> dict | None:
    """Tạo tranh vẽ tay cho từng đoạn lời đọc (services/media/illustration.py). Trả {scene_group, made, notes} hoặc None
    khi chưa cấu hình ảnh AI / tạo được quá ít tranh (khi đó video dùng tư liệu như thường)."""
    from ..services.media import illustration as il
    from ..services.media.ai_images import AIImageMaker, as_found_asset, providers_in_order

    if not providers_in_order(s):
        log.info("Video %s chọn hoạt hình vẽ tay nhưng chưa cấu hình Cloudflare/fal.ai → dùng video tư liệu", story.id)
        return {"notes": ["Chưa cấu hình ảnh AI (Cloudflare/fal.ai) → dùng video tư liệu"]}
    mapping = il.group_scenes([p_["idx"] for p_ in plan], max(1, int(s.illustration_images_per_video)))
    members: dict[int, list[int]] = {}
    for i, k in mapping.items():
        members.setdefault(k, []).append(i)
    by_idx = {p_["idx"]: p_ for p_ in plan}
    maker = AIImageMaker(s, s.artifacts_dir / "_ai_cache", session, story.id)
    made: dict[int, str] = {}
    for k in sorted(members):
        gq = f"__ve_tay_{k:03d}__"
        g = maker.make(gq, None, seed=il.seed_for(story.id, k), prompt=il.scene_prompt(il.group_prompt(by_idx, members[k])))
        if g is None:
            break  # hết lượt / hết tiền: các đoạn còn lại dùng lại tranh gần nhất
        take(as_found_asset(g, gq), gq)
        if by_query.get(gq):
            made[k] = gq
    session.commit()
    if len(made) < min(il.MIN_IMAGES, len(members)):
        return {"made": maker.made, "notes": [f"Chỉ tạo được {len(made)} tranh vẽ tay → dùng video tư liệu"] + maker.notes[:4]}
    ks = sorted(made)
    group = {str(i): made[k if k in made else min(ks, key=lambda x: abs(x - k))] for i, k in mapping.items()}
    return {"scene_group": group, "made": maker.made, "images": len(made), "notes": maker.notes[:5]}


def hashlib_sha(text: str) -> str:
    import hashlib

    return hashlib.sha1(text.encode()).hexdigest()[:8]


# ------------------------------------------------------------------ 7. storyboard

def storyboard_job(session: Session, story: Story, p: Providers) -> dict:
    import json

    from ..services import shotplan
    from ..services import visual_variety as vv

    sv, segs, total = _scene_inputs(session, story)
    news = story.news_item
    claims = {c.claim_key: c for c in story_claims(session, story) if fc.is_fact(c.status)}
    claim_info = {k: {"text": c.text, "value": c.value, "unit": c.unit} for k, c in claims.items()}
    title = sv.content["title_options"][sv.content["selected_title_index"]]["title"]
    scenes = storyboard.group_segments(segs, total)
    cfg = get_settings()
    from ..services.director import footage as dfoot
    from ..services.director import grammar as dgram
    from ..services.director import semantic as dsem

    director: dict = {"notes": []}
    if cfg.cut_on_beat and len(scenes) > 1:  # Đạo diễn: cắt trước câu + kéo điểm cắt về phách nhạc nền
        from ..services.director import rhythm

        bt, mus = None, _pick_music(story)
        if mus:
            try:
                mb = rhythm.beats(Path(mus["path"]), cfg.artifacts_dir / "_beats_cache")
                bt = rhythm.timeline_beats(mb, renderer.video_duration(Path(mus["path"])), total)
                director["music_beats"] = len(mb)
            except Exception as e:  # noqa: BLE001
                director["notes"].append(f"Không dò được nhịp nhạc: {e}")
        director["cuts"] = rhythm.refine_cuts(scenes, segs, storyboard._limits, beat_times=bt)
    pp = _plan_path(story, sv)
    doc = json.loads(pp.read_text(encoding="utf-8")) if pp.exists() else {}
    plan = {x["idx"]: x for x in doc.get("plan", [])}
    if len(plan) != len(scenes):  # kế hoạch cũ/thiếu → lập lại bằng từ điển (miễn phí)
        plan = {x["idx"]: x for x in shotplan.plan_shots(
            [{"idx": x.idx, "text": x.text, "start": x.start, "end": x.end} for x in scenes],
            claims=[{"claim_key": k, **v} for k, v in claim_info.items()], claim_map=sv.content.get("editorial_claim_map", []),
            title=title, pillar=story.pillar)}
    by_query = doc.get("assets_by_query", {})
    assets = []
    for a in session.scalars(select(Asset).where(Asset.story_id == story.id, Asset.review_status == "approved",
                                                 Asset.local_path.is_not(None))):
        if not a.local_path or not Path(a.local_path).exists():
            continue
        if not renderer.is_landscape_enough(Path(a.local_path), a.media_type):
            continue  # video YouTube 16:9: bỏ ảnh/video dọc hoặc vuông (cắt sang 16:9 sẽ mất chủ thể)
        dur = renderer.video_duration(Path(a.local_path)) if a.media_type == "video" else None
        if a.media_type == "video" and (not dur or dur < 2):
            continue
        assets.append({"id": a.id, "path": a.local_path, "media_type": a.media_type, "duration": dur,
                       "illustration": a.is_illustration, "ai": a.is_ai_generated,
                       "credit": a.license.attribution_text if a.license else None,
                       "key": vv.asset_key(a.source_url, a.local_path),
                       "tags": " ".join([a.scene_description or "", *[q for q, ids in by_query.items() if a.id in ids]])})
    # chống lặp hình: đánh dấu tư liệu kênh đã dùng gần đây, bỏ tư liệu gần như trùng hình (dHash), ghi cặp giống nhau
    recent = vv.recent_channel_usage(session, story)
    hc = vv.HashCache(get_settings().artifacts_dir / "_dhash_cache.json")
    gdir0 = story_dir(story) / f"scenes_v{sv.version}"
    gdir0.mkdir(parents=True, exist_ok=True)
    for a in assets:
        a["recent"] = bool(a["key"] and a["key"] in recent)
        a["dhash"] = hc.get(Path(a["path"]), a["media_type"], gdir0)
    hc.save()
    # kiểu giải thích: tranh hoạt hình chibi dành riêng cho cảnh đã chọn (không cho cảnh khác lấy, không lọc dHash)
    chibi_q = {int(k): q for k, q in ((doc.get("cartoons") or {}).get("scenes") or {}).items()}
    chibi_ids = {i for q in chibi_q.values() for i in by_query.get(q, [])}
    chibi_assets = {a["id"]: a for a in assets if a["id"] in chibi_ids}
    assets = [a for a in assets if a["id"] not in chibi_ids]
    ill = doc.get("illustration") or None  # kiểu hoạt hình vẽ tay: cảnh → tranh của đoạn
    if ill:
        dropped_near = []  # tranh cùng phong cách có thể "giống nhau" theo dHash — không loại
    else:
        assets, dropped_near = vv.drop_near_duplicates(assets)
    near = vv.near_map(assets)
    publishers = _publishers(news)
    for old in session.scalars(select(Scene).where(Scene.story_id == story.id, Scene.script_version_id == sv.id)):
        session.delete(old)
    gdir = story_dir(story) / f"scenes_v{sv.version}"
    demo = story.is_demo
    ch = session.get(Channel, story.channel_id) if story.channel_id else None
    brand = get_settings().channel_brand or (ch.title.replace("[DEMO] ", "") if ch and ch.title else "")
    src_by_id = {x["source_id"]: x for x in (news.supporting_sources or [])}
    excerpt_to_claim = [(strip_accents_(e["relevant_script_excerpt"])[:80], e["claim_id"])
                        for e in sv.content.get("editorial_claim_map", [])]
    used = {"claims": set(), "formula": False, "timeline": False, "pros_cons": False}
    # Kiểu GIẢI THÍCH: ~1/4 số cảnh thành slide đồ họa (thẻ chia đoạn, danh sách, so sánh, icon), số liệu & màn kết dạng slide
    explain = _style(story) == "giai_thich"
    slides: dict[int, dict] = {}
    flag_plan: dict[int, str] = {}
    comment_plan: dict[int, str] = {}
    mascot_on = False
    n_bullets = 0
    if explain:
        from ..services.media import explainer as ex

        slides, _ = _explainer_plan(sv, scenes, segs, total, plan, claim_info, bool(news.effective_to or news.effective_from))
        from ..services.media import flags as fl

        # cờ bay khi lời đọc chuyển sang một quốc gia (lần nhắc đầu), không trùng / liền slide và tranh chibi
        flag_plan = fl.plan_flags(_slide_inputs(scenes, segs), set(slides) | set(chibi_q))
        from ..services.media import mascot as ms

        if ms.choice() != "tat":  # có linh vật: cảnh bình luận (linh vật lớn trên nền tối) + linh vật cạnh slide danh sách
            mascot_on = True
            comment_plan = ex.plan_comments(_slide_inputs(scenes, segs), plan, set(slides) | set(chibi_q) | set(flag_plan), total)
    # Đạo diễn: chấm hình khớp nghĩa (OpenCLIP, nếu đã cài) + chọn khoảnh khắc đẹp nhất của clip + ngữ pháp cảnh quay
    matcher = None
    if assets and not ill:
        matcher, why = dsem.matcher(cfg, cfg.artifacts_dir)
        director["semantic"] = f"OpenCLIP {matcher.spec}" if matcher else why

    def sem_score(q):
        if matcher is None or not q:
            return None
        return lambda a: matcher.score(q, Path(a["path"]), a["media_type"])

    fcache = cfg.artifacts_dir / "_footage_cache"
    analyse = cfg.director_best_moment or cfg.color_look != "tat"
    used_win: dict[str, list] = {}
    n_best = n_analysed = 0
    gram_rows: list[dict] = []
    new_par = {r["idx"]: r["new_par"] for r in _slide_inputs(scenes, segs)}
    sec_no = 0
    uses: dict[str, int] = {}
    last_seen: dict[str, int] = {}
    stills: dict[str, Path] = {}
    types: dict[str, int] = {}
    with_footage = 0
    prev_bg_id = None
    rows: list[dict] = []
    scene_rows: list[Scene] = []
    previews: list[Path] = []
    by_aid = {a["id"]: a for a in assets}
    for sc in scenes:
        pl = plan.get(sc.idx, {})
        kind, claim_id = storyboard.special_kind(sc, excerpt_to_claim=excerpt_to_claim, claims=claim_info, used=used,
                                                 has_timeline=bool(news.effective_to or news.effective_from))
        if sc.idx == 0:
            kind = "title"
        elif sc.idx == len(scenes) - 1 and len(scenes) > 2:
            kind = "credits"
        elif kind is None:
            kind = pl.get("kind", "broll")
            claim_id = pl.get("claim_id") if kind == "stat" and pl.get("claim_id") in claim_info else None
            if kind == "stat" and not claim_id:
                kind = "keypoint"
        caption = pl.get("overlay_vi") or storyboard.key_sentence(sc.text, 12)
        ov_path = gdir / f"overlay_{sc.idx:03d}.png"
        bg_asset = None
        motion = renderer.MOTIONS[sc.idx % len(renderer.MOTIONS)]
        gram_kind = None  # loại nền được Đạo diễn chọn chuyển động máy (chỉ nền tư liệu / tranh / đồ họa thường)
        slide = slides.get(sc.idx) if kind in ("broll", "keypoint", "question") else None
        comment_m = None
        if sc.idx in comment_plan and not slide and kind in ("broll", "keypoint", "question"):
            comment_m = ms.layer_for(ms.pose_for(kind, sc.text), height=ms.COMMENT_H, x_right=ms.COMMENT_X)
        if explain and (kind == "credits" or (kind == "stat" and claim_id) or (slide and slide["type"] != "section") or comment_m):
            bg_asset = None
            side_m = None
            if comment_m:  # cảnh bình luận: linh vật lớn bên phải, chữ bình luận bên trái, nền xanh đêm có quầng sáng
                is_q = kind == "question"
                overlay = ex.slide_comment(ov_path, storyboard.key_sentence(sc.text, 18) if is_q else caption, brand, demo,
                                           label="CÂU HỎI" if is_q else "BÌNH LUẬN")
                kind, bgk = "slide_comment", "comment"
                side_m = comment_m
            elif kind == "credits":
                credits = [a["credit"] for a in assets if a["credit"]]
                line = ("Nguồn tin: " + ", ".join(publishers[:3]) + ". " if publishers else "") + \
                    ("Ghi công hình ảnh: " + "; ".join(dict.fromkeys(credits)) if credits else "Ghi công hình ảnh, nhạc: xem mô tả video.")
                overlay = ex.slide_end(ov_path, brand, line, demo)
                kind, bgk = "end_screen", "end"
            elif kind == "stat":
                c = claims[claim_id]
                src = src_by_id.get((c.source_ids or ["s1"])[0], {})
                src_line = (src.get("publisher") or "") + (f" — {(src.get('published_at') or '')[:10]}" if src.get("published_at") else "")
                overlay = ex.slide_stat(ov_path, str(c.value), c.unit or "", caption, src_line, ex.trend_of(sc.text), brand, demo)
                kind, bgk = "slide_stat", "stat"
            else:
                t = slide["type"]
                if t == "bullets":
                    n_bullets += 1
                    if mascot_on and n_bullets % 2 == 1:  # linh vật đứng bên phải chỉ vào danh sách (xen kẽ)
                        side_m = ms.layer_for("point")
                    overlay = ex.slide_bullets(ov_path, slide.get("title", ""), slide["items"], brand, demo, leave_right=bool(side_m))
                elif t == "compare":
                    ics = list(slide.get("icons") or []) + [None, None]
                    overlay = ex.slide_compare(ov_path, slide["title"], slide["items"], slide["right_title"], slide["right_items"],
                                               brand, demo, reveal=round(min(2.5, max(1.0, 0.35 * (sc.end - sc.start))), 2),
                                               icons=(ics[0], ics[1]))
                else:
                    overlay = ex.slide_icons(ov_path, list(zip(slide.get("icons") or [], slide["items"])), slide.get("title", ""),
                                             brand, demo)
                kind, bgk = f"slide_{t}", t
                sc.payload["slide"] = slide
            bg = {"kind": "graphic", "motion": "none",
                  "path": str(ex.spotlight_bg(get_settings().artifacts_dir / "_explainer_spotlight.jpg") if bgk == "comment"
                              else ex.background(ex.BG_OF[bgk]))}
            if side_m:
                bg["mascot"] = side_m
            prev_bg_id = None
        elif kind in ("formula", "timeline", "pros_cons", "credits"):  # đồ họa thông tin toàn màn hình, có Ken Burns nhẹ
            gpath = gdir / f"scene_{sc.idx:03d}.png"
            if kind == "formula":
                graphics.formula_card(gpath, "Chi phí năng lượng mỗi tháng (ví dụ)",
                                      ["Quãng đường tháng × mức tiêu thụ ÷ 100 = số kWh cần",
                                       "Số kWh × đơn giá bạn thực trả = chi phí năng lượng",
                                       "So sánh với chi phí nhiên liệu hiện tại của bạn"],
                                      "Đây là phép tính minh họa. Giả định: quãng đường, mức tiêu thụ và đơn giá do người xem tự thay.", demo)
            elif kind == "timeline":
                marks = [(d, lbl) for d, lbl in ((news.published_at, "Ngày công bố"), (news.effective_from, "Bắt đầu áp dụng"),
                                                 (news.effective_to, "Hết hạn")) if d]
                marks.sort(key=lambda x: x[0])
                graphics.timeline_card(gpath, [(d.strftime("%d/%m"), lbl) for d, lbl in marks] or [("—", "Chưa rõ mốc thời gian")], demo)
            elif kind == "pros_cons":
                rp = latest_pack(session, story).content
                graphics.pros_cons_card(gpath, [rp.get("video_unique_value", "Hiểu rõ điều kiện")] + [c.text for c in list(claims.values())[:1]],
                                        rp.get("counterarguments", [])[:3], demo)
            else:
                srcs = [f"{x.get('publisher')} — {x['url']}" for x in (news.supporting_sources or [])]
                credits = [a["credit"] for a in assets if a["credit"]]
                music = _pick_music(story)
                if music and music.get("credit"):
                    credits.append(music["credit"])
                graphics.credits_card(gpath, srcs, credits, demo)
            bg = {"kind": "graphic", "path": str(gpath), "motion": "zoom_in"}
            overlay = None
        else:
            drawn = None
            chibi = None
            flag_clip = None
            if explain and not slide and kind in ("broll", "keypoint", "question") and sc.idx in flag_plan:
                flag_clip = fl.flag_loop(flag_plan[sc.idx])
            if explain and not slide and flag_clip is None and kind in ("broll", "keypoint", "question") and sc.idx in chibi_q:
                chibi = next((chibi_assets[i] for i in by_query.get(chibi_q[sc.idx], []) if i in chibi_assets), None)
            if flag_clip is not None:  # cờ bay toàn màn hình (clip lặp liền mạch)
                bg = {"kind": "video", "path": str(flag_clip), "offset": 0.0, "motion": "zoom_in"}
                kind = "flag"
                with_footage += 1
                chibi = drawn = {"id": f"flag_{flag_plan[sc.idx]}"}  # bỏ qua nhánh chọn tư liệu bên dưới
                sc.payload["country"] = flag_plan[sc.idx]
            elif chibi is not None:  # tranh hoạt hình chibi: đứng yên gần như hoàn toàn, chỉ phóng rất chậm
                bg_asset = chibi
                uses[chibi["id"]] = uses.get(chibi["id"], 0) + 1
                last_seen[chibi["id"]] = sc.idx
                with_footage += 1
                bg = {"kind": "image", "path": chibi["path"], "motion": "zoom_in"}
                kind = "cartoon"
                drawn = chibi  # bỏ qua nhánh chọn tư liệu bên dưới
            elif ill and str(sc.idx) in ill.get("scene_group", {}):
                drawn = next((by_aid[i] for i in by_query.get(ill["scene_group"][str(sc.idx)], []) if i in by_aid), None)
            if chibi is not None:
                pass
            elif drawn is not None:  # tranh vẽ tay: lần đầu có hiệu ứng nét chì → màu; lần sau cắt cận vùng khác
                from ..services.media import illustration as il

                bg_asset = drawn
                n_use = uses.get(drawn["id"], 0)
                uses[drawn["id"]] = n_use + 1
                last_seen[drawn["id"]] = sc.idx
                with_footage += 1
                if n_use == 0:
                    bg = {"kind": "drawn", "path": drawn["path"], "motion": motion,
                          "sketch": str(il.sketch(Path(drawn["path"]), gdir / f"sketch_{drawn['id'][:8]}.jpg")),
                          "paper": str(il.paper(get_settings().artifacts_dir / "_paper.jpg"))}
                else:
                    bg = {"kind": "image", "motion": motion,
                          "path": str(il.framing(Path(drawn["path"]), n_use, gdir / f"frame_{drawn['id'][:8]}_{n_use % len(il.CROPS)}.jpg"))}
            else:
                bg_asset = storyboard.pick_background(sc.idx, pl.get("query_en"), assets, by_query, uses, last_seen,
                                                      prev_id=prev_bg_id, near=near, score=sem_score(pl.get("query_en")))
            if drawn is not None:
                pass
            elif bg_asset is not None:
                with_footage += 1
                off = 0.0
                n_use = uses[bg_asset["id"]]
                if bg_asset["media_type"] == "video" and bg_asset["duration"]:
                    span = max(0.0, bg_asset["duration"] - (sc.end - sc.start) - 0.5)
                    off = round(((n_use - 1) * 0.5 * span + (0.15 * span if n_use > 1 else 0)) % (span + 0.01), 2) if span > 0 else 0.0
                bg = {"kind": "video" if bg_asset["media_type"] == "video" else "image", "path": bg_asset["path"],
                      "offset": off, "motion": motion}
                rf = storyboard.reframe_for(n_use)
                if rf:
                    bg["reframe"] = rf
                need = sc.end - sc.start
                if bg["kind"] == "video" and analyse:  # Đạo diễn "xem" clip: đoạn đẹp nhất, không cắt ngang vết cắt của clip
                    fa = dfoot.analyze(Path(bg_asset["path"]), fcache)
                    n_analysed += bool(fa)
                    if fa and cfg.director_best_moment:
                        persec = None
                        if matcher is not None and pl.get("query_en"):
                            try:
                                persec = matcher.per_second(pl["query_en"], Path(bg_asset["path"]), "video")
                            except Exception:  # noqa: BLE001
                                persec = None
                        bw = dfoot.best_window(fa, need, used_win.get(bg_asset["id"]), persec)
                        if bw:
                            bg["offset"], bg["moment_score"] = bw[0], round(bw[1], 3)
                            n_best += 1
                    st = dfoot.window_stats(fa, bg["offset"], need)
                    if st:
                        bg["stats"] = {k: round(v, 4) for k, v in st.items()}
                        bg["static"] = st["motion"] < dgram.STATIC_MOTION
                    used_win.setdefault(bg_asset["id"], []).append((bg["offset"], bg["offset"] + need))
                elif bg["kind"] == "image" and analyse:
                    st = dfoot.image_stats(Path(bg_asset["path"]))
                    if st:
                        bg["stats"] = {k: round(v, 4) for k, v in st.items()}
            else:  # nền đồ họa: đổi tông theo cảnh (12 biến thể) để không lặp 5 hình
                bg = {"kind": "graphic", "path": str(graphics.backdrop(gdir / f"backdrop_{sc.idx % 12}.png", sc.idx % 12)), "motion": motion}
            prev_bg_id = bg_asset["id"] if bg_asset is not None else None
            if kind not in ("cartoon", "flag"):
                gram_kind = bg["kind"]
                bg["shot"] = dgram.shot_of(pl.get("query_en"), pl.get("shot"))
            if slide and slide["type"] == "section":  # thẻ chia đoạn "#2. …" trên video nền làm tối
                sec_no += 1
                overlay = ex.overlay_section(ov_path, sec_no, slide["title"], brand, demo)
                bg["dim"] = 0.62
                kind = "slide_section"
                sc.payload["slide"] = slide
            elif kind == "title":
                overlay = graphics.overlay_title(ov_path, title, sv.content.get("main_angle", ""), f"{story.pillar} · Phân tích", brand, demo)
                bg["dim"] = 0.2
            elif kind in ("fact", "stat") and claim_id:
                c = claims[claim_id]
                src = src_by_id.get((c.source_ids or ["s1"])[0], {})
                src_line = (src.get("publisher") or "") + (f" — {(src.get('published_at') or '')[:10]}" if src.get("published_at") else "")
                if kind == "stat":
                    overlay = graphics.overlay_stat(ov_path, str(c.value), c.unit or "", caption, src_line or "", brand, demo)
                else:
                    overlay = graphics.overlay_fact(ov_path, c.text, src_line or "", c.claim_key, brand, demo)
                bg["dim"] = 0.45
            elif kind == "question":
                overlay = graphics.overlay_question(ov_path, storyboard.key_sentence(sc.text, 18), brand, demo)
                bg["dim"] = 0.35
            elif kind == "keypoint":
                overlay = graphics.overlay_keypoint(ov_path, caption, "Điểm chính", brand, demo)
            else:
                overlay = graphics.overlay_clean(ov_path, brand, demo)
        if kind == "flag" and overlay is not None:  # tên nước góc trên trái
            graphics.add_source(overlay, fl.label(sc.payload["country"]))
        if overlay is not None and bg_asset is not None and (bg_asset.get("ai") or bg_asset.get("illustration")):
            graphics.add_tag(overlay, "Ảnh minh họa AI" if bg_asset.get("ai") else "Ảnh minh họa")
        badge = vv.source_badge(sc.text, publishers) if kind in ("broll", "keypoint", "question") else None
        if overlay is not None and badge:  # lời đọc dẫn báo → hiện "THEO <BÁO>" (thông tin có xuất xứ, thuyết phục hơn)
            graphics.add_source(overlay, badge)
        # ảnh xem trước của cảnh (trang Tư liệu & cảnh): khung nền + lớp phủ
        prev = gdir / f"scene_{sc.idx:03d}.png"
        if bg["kind"] == "video":
            key = f"{bg['path']}@{bg['offset']}"
            if key not in stills:
                stills[key] = renderer.still_from_video(Path(bg["path"]), bg["offset"] + 0.5, gdir / f"still_{len(stills):03d}.jpg") or Path(bg["path"])
            base_img = stills[key]
        else:
            base_img = Path(bg["path"])
        if kind not in ("formula", "timeline", "pros_cons", "credits"):
            graphics.compose_preview(prev, base_img, overlay)
        scene_rows.append(Scene(story_id=story.id, script_version_id=sv.id, idx=sc.idx, start_seconds=sc.start, end_seconds=sc.end,
                          narration_segment_ids=sc.segment_keys, visual_type=kind,
                          asset_ids=[bg_asset["id"]] if bg_asset else [], claim_ids=[claim_id] if claim_id else [],
                          payload=sc.payload | {"bg": bg, "overlay": str(overlay) if overlay else None, "caption": caption,
                                                "query": pl.get("query_en"), "internal_graphic": bg_asset is None},
                          image_path=str(prev)))
        session.add(scene_rows[-1])
        if gram_kind:
            gram_rows.append({"row": len(scene_rows) - 1, "kind": gram_kind, "shot": bg.get("shot"),
                              "section_start": bool(new_par.get(sc.idx)), "static": bool(bg.get("static"))})
        types[kind] = types.get(kind, 0) + 1
        rows.append({"idx": sc.idx, "kind": kind,
                     "bg_id": (bg_asset["id"] + (f"#{uses[bg_asset['id']] % 7}" if ill else "")) if bg_asset else None,
                     "bg_key": bg_asset.get("key") if bg_asset else None,
                     "graphic": bg["path"] if bg_asset is None and kind not in ("formula", "timeline", "pros_cons", "credits") else None,
                     "dhash": by_aid.get(bg_asset["id"], {}).get("dhash") if bg_asset else None,
                     "start": sc.start, "end": sc.end, "source_badge": badge, "text": sc.text})
        previews.append(prev)
    if cfg.shot_grammar and gram_rows:  # Đạo diễn: chuyển động máy theo cỡ cảnh, không cắt giữa hai chuyển động ngược chiều
        moves = dgram.plan_moves(gram_rows)
        for g, m in zip(gram_rows, moves):
            if m == "none":
                continue
            row = scene_rows[g["row"]]
            row.payload = {**row.payload, "bg": {**(row.payload.get("bg") or {}), "motion": m}}
        director["moves"] = {m: moves.count(m) for m in sorted(set(moves))}
        director["shots"] = {k: sum(1 for g in gram_rows if g["shot"] == k) for k in dgram.SHOTS}
    director.update({"best_moment": n_best, "clips_analysed": n_analysed,
                     "static_pushed": sum(1 for g in gram_rows if g["static"])})
    (gdir / "director_plan.json").write_text(json.dumps(director, ensure_ascii=False, indent=1), encoding="utf-8")
    mascot_n = _place_mascot(scene_rows, rows)
    session.flush()
    rep = vv.report(rows, recent=recent, dropped_near=len(dropped_near))
    flags = vv.flags_for(rows)
    rep["flagged_scenes"] = [r["idx"] for r, f in zip(rows, flags) if f]
    rep["source_badges"] = sum(1 for r in rows if r.get("source_badge"))
    rep["hook_cuts"] = sum(1 for r in rows if r["start"] < storyboard.HOOK_S)
    sheet = vv.contact_sheet(previews, gdir / "contact_sheet.jpg", flags)
    rep["contact_sheet"] = str(sheet) if sheet else None
    (gdir / "visual_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"scenes": len(scenes), "types": types, "with_footage": with_footage,
            "footage_ratio": round(with_footage / max(1, len(scenes)), 2), "planner": doc.get("planner"),
            "variety_score": rep["score"], "unique_visuals": rep["unique_visuals"], "mascot_scenes": mascot_n,
            "director": {k: director[k] for k in ("cuts", "best_moment", "semantic") if k in director}}


def _place_mascot(scene_rows: list, rows: list[dict]) -> int:
    """Linh vật dẫn chuyện (Thiết lập → Linh vật): ~10% cảnh tư liệu, góc dưới phải, tư thế theo nội dung cảnh."""
    from PIL import Image

    from ..services.media import mascot as ms

    if ms.choice() == "tat":
        return 0
    n_pre = sum(1 for sc_row in scene_rows if (sc_row.payload.get("bg") or {}).get("mascot"))
    has = {sc_row.idx for sc_row in scene_rows if (sc_row.payload.get("bg") or {}).get("mascot")}  # cảnh bình luận / danh sách
    plan = ms.plan_scenes(rows, taken=has)
    if rows and rows[-1]["kind"] == "end_screen":  # màn kết: linh vật đứng cạnh thẻ Đăng ký, chỉ tay về ô video tiếp theo
        plan[rows[-1]["idx"]] = "point"
    n = 0
    for sc_row in scene_rows:
        pose = plan.get(sc_row.idx)
        if pose is None:
            continue
        m = ms.layer_for(pose)
        if m is None:
            return 0  # chọn "ảnh riêng" nhưng chưa tải ảnh 'neutral'
        sc_row.payload = {**sc_row.payload, "bg": {**(sc_row.payload.get("bg") or {}), "mascot": m}}
        try:  # ảnh xem trước cảnh có linh vật
            im = Image.open(sc_row.image_path).convert("RGBA")
            im.alpha_composite(Image.open(m["path"]).convert("RGBA"), (m["x"], max(0, m["y"])))
            im.convert("RGB").save(sc_row.image_path)
        except Exception:  # noqa: BLE001 — chỉ là ảnh xem trước
            pass
        n += 1
    return n + n_pre


def _slide_inputs(scenes: list, segs: list[dict]) -> list[dict]:
    """Cảnh → dữ liệu chọn slide: lời đọc, thời gian, có bắt đầu đoạn văn mới không (chỗ đặt thẻ chia đoạn)."""
    par_of = {x["segment_key"]: x["paragraph_idx"] for x in segs}
    out, prev = [], None
    for sc in scenes:
        p0 = par_of.get(sc.segment_keys[0]) if sc.segment_keys else None
        first_part = str(sc.payload.get("part", "1/")).startswith("1/")
        out.append({"idx": sc.idx, "text": sc.text, "start": sc.start, "end": sc.end, "new_par": p0 != prev and first_part})
        prev = par_of.get(sc.segment_keys[-1]) if sc.segment_keys else prev
    return out


def _explainer_plan(sv, scenes: list, segs: list[dict], total: float, plan: dict, claim_info: dict, has_timeline: bool,
                    cartoons_limit: int = 0) -> tuple[dict, dict]:
    """Kiểu giải thích: (slide theo cảnh, tranh hoạt hình theo cảnh) — cùng một cách tính ở media_job và storyboard_job."""
    from ..services.media import explainer as ex

    excerpt_to_claim = [(strip_accents_(e["relevant_script_excerpt"])[:80], e["claim_id"])
                        for e in sv.content.get("editorial_claim_map", [])]
    rows = _slide_inputs(scenes, segs)
    reserved = _reserved_scenes(scenes, plan, excerpt_to_claim, claim_info, has_timeline)
    slides = ex.plan_slides(rows, plan, total, reserved=reserved)
    cartoons = ex.plan_cartoons(rows, plan, total, slides, cartoons_limit, reserved=reserved) if cartoons_limit > 0 else {}
    return slides, cartoons


def _make_cartoons(session: Session, story: Story, s, cartoons: dict[int, str], take, by_query: dict) -> dict:
    """Tạo tranh hoạt hình chibi cho các cảnh đã chọn. Trả {idx (str): query} của tranh tạo được + ghi chú."""
    from ..services.media import explainer as ex
    from ..services.media import illustration as il
    from ..services.media.ai_images import AIImageMaker, as_found_asset, providers_in_order

    if not cartoons:
        return {"scenes": {}, "made": 0, "notes": []}
    if not providers_in_order(s):
        return {"scenes": {}, "made": 0, "notes": ["Chưa cấu hình ảnh AI (Cloudflare/fal.ai) → không có cảnh hoạt hình chibi"]}
    maker = AIImageMaker(s, s.artifacts_dir / "_ai_cache", session, story.id)
    got: dict[str, str] = {}
    for idx, desc in cartoons.items():
        q = f"__chibi_{idx:03d}__"
        g = maker.make(q, None, seed=il.seed_for(story.id, 1000 + idx), prompt=ex.cartoon_prompt(desc))
        if g is None:
            break  # hết lượt / hết tiền: cảnh còn lại dùng tư liệu như thường
        take(as_found_asset(g, q), q)
        if by_query.get(q):
            got[str(idx)] = q
    session.commit()
    return {"scenes": got, "made": maker.made, "notes": maker.notes[:3]}


def _reserved_scenes(scenes: list, plan: dict, excerpt_to_claim: list, claim_info: dict, has_timeline: bool) -> set[int]:
    """Cảnh đã dành cho đồ họa dữ kiện (số liệu, phép tính, timeline…) → không đặt slide lên."""
    tmp = {"claims": set(), "formula": False, "timeline": False, "pros_cons": False}
    out = set()
    for sc in scenes:
        k, _ = storyboard.special_kind(sc, excerpt_to_claim=excerpt_to_claim, claims=claim_info, used=tmp, has_timeline=has_timeline)
        if k or (plan.get(sc.idx) or {}).get("kind") == "stat":
            out.add(sc.idx)
    return out


def strip_accents_(s: str) -> str:
    from ..services.ranker import strip_accents

    return strip_accents(s)


def _pick_music(story: Story) -> dict | None:
    """Nhạc nền từ media_library/music (mỗi file kèm <tên>.license.json, qua license gate). Chọn cố định theo video."""
    import hashlib
    import json

    root = get_settings().media_library_dir / "music"
    if not root.exists():
        return None
    ok = []
    for f in sorted(root.glob("*")):
        if f.suffix.lower() not in (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"):
            continue
        side = f.with_name(f.name + ".license.json")
        meta = json.loads(side.read_text(encoding="utf-8")) if side.exists() else {}
        if not meta:
            continue
        dec = evaluate({**meta, "provider": "own_library", "source_url": meta.get("source_url") or str(f)})
        if dec.status == "approved":
            ok.append({"path": str(f), "credit": meta.get("attribution_text"), "license": meta.get("license_name")})
    if not ok:
        return None
    return ok[int(hashlib.sha1(story.id.encode()).hexdigest(), 16) % len(ok)]


# ------------------------------------------------------------------ 8. render

def render_job(session: Session, story: Story, p: Providers) -> dict:
    import json

    s = get_settings()
    sv = current_script(session, story)
    scenes = list(session.scalars(select(Scene).where(Scene.story_id == story.id, Scene.script_version_id == sv.id).order_by(Scene.idx)))
    segs = [{"text": t.text, "start": t.start, "end": t.end}
            for t in session.scalars(select(TTSSegment).where(TTSSegment.script_version_id == sv.id).order_by(TTSSegment.idx))]
    d = story_dir(story) / f"render_v{sv.version}"
    clips_dir = d / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    clips = []
    from ..services.media import transitions

    durs = [sc.end_seconds - sc.start_seconds for sc in scenes]
    cuts = (transitions.plan_cuts([sc.visual_type for sc in scenes], durs, story.id)
            if transitions.enabled_for(_style(story), s) else {})
    from ..services import director as dtools
    from ..services.director import grade as dgrade

    report: dict = {"toolkit": dtools.status()}
    sp = story_dir(story) / f"scenes_v{sv.version}" / "director_plan.json"
    if sp.exists():
        report["storyboard"] = json.loads(sp.read_text(encoding="utf-8"))
    lut = None
    # tranh vẽ tay (hoat_hinh) giữ nguyên màu của tranh: không chỉnh màu kiểu phim
    grade_on = s.color_look != "tat" and _style(story) != "hoat_hinh"
    if grade_on:  # Đạo diễn: đồng bộ màu giữa các clip + look chung (LUT 3D) cho nền tư liệu
        try:
            lut = dgrade.lut_for(s, s.artifacts_dir, s.media_library_dir)
        except Exception as e:  # noqa: BLE001
            report.setdefault("notes", []).append(f"Không tạo được LUT: {e}")
        report["color"] = {"look": s.color_look, "lut": lut.name if lut else None, "strength": s.color_look_strength,
                           "graded_scenes": 0}
    for k, sc in enumerate(scenes):
        clip = clips_dir / f"clip_{sc.idx:03d}.mp4"
        if not clip.exists():
            bg = (sc.payload or {}).get("bg")
            if bg:
                ov = sc.payload.get("overlay")
                look = None
                if grade_on and bg.get("kind") in ("video", "image") and sc.visual_type not in ("cartoon", "flag"):
                    look = dgrade.chain(bg.get("stats"), lut, vignette=s.color_vignette, grain=s.film_grain,
                                        esc=renderer._ff_escape)
                    report["color"]["graded_scenes"] += 1
                renderer.render_layered_clip(bg, Path(ov) if ov else None, sc.end_seconds - sc.start_seconds, clip, s.render_fps,
                                             leaks=transitions.leaks_for(k, cuts, durs) or None, look=look)
            else:  # cảnh dựng bằng phiên bản cũ
                renderer.render_scene_clip(Path(sc.image_path), sc.end_seconds - sc.start_seconds, clip,
                                           ken_burns=True, fps=s.render_fps)
        clips.append(clip)
    audio = Path(story_dir(story) / f"audio_v{sv.version}" / "narration.wav")
    words = None
    if s.word_align != "tat":  # Đạo diễn: phụ đề khớp từng từ (stable-ts + faster-whisper, nếu đã cài)
        from ..services.director import align as dalign

        words, note = dalign.word_times(audio, segs, s.word_align_model) if audio.exists() else (None, "chưa có file giọng đọc")
        report["subtitles"] = {"word_aligned": bool(words), "note": note}
    cues = subtitles.build_cues(segs, words)
    srt = subtitles.write_srt(cues, d / "subtitles.vi.srt")
    from ..services.media import mascot as ms

    ass = subtitles.write_ass(cues, d / "subtitles.vi.ass", style=s.subtitle_style,
                              right_busy=ms.busy_ranges(scenes), margin_r=ms.SUB_MARGIN_R)
    music = _pick_music(story)
    (d / "music.json").write_text(json.dumps({"music": music, "volume_db": s.music_volume_db}, ensure_ascii=False), encoding="utf-8")
    sfx_path, sfx_n = None, 0
    from ..services.media import sfx as fx

    if fx.enabled_for(_style(story), s):  # hiệu ứng âm thanh khớp hình (vút / bóp / tích / bùm / boing / chuông)
        ev = fx.events(scenes, cuts, durs)
        sfx_n = len(ev)
        if ev:
            sfx_path = fx.build_track(ev, scenes[-1].end_seconds if scenes else 0.0, d / "sfx.wav", s.sfx_volume_db)
    final = renderer.compose(clips, audio, ass, d / "final_1080p.mp4", d,
                             music=Path(music["path"]) if music else None, music_db=s.music_volume_db, sfx=sfx_path, report=report)
    report["audio"] = {"voice_polish": s.voice_polish, "loudness": report.pop("loudness", None)}
    if s.timeline_export:  # Đạo diễn: giao timeline cho người dựng (DaVinci Resolve / Kdenlive / Premiere)
        report["timeline"] = _export_timeline(session, story, sv, scenes, clips_dir, d, audio, music, sfx_path)
    (d / "director_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    prev = renderer.preview_360p(final, d / "preview_360p.mp4")
    r = Render(story_id=story.id, script_version_id=sv.id, path=str(final), preview_path=str(prev),
               subtitle_srt_path=str(srt), subtitle_ass_path=str(ass), audio_path=str(audio), sha256=file_sha256(final),
               is_demo=story.is_demo)
    session.add(r)
    session.flush()
    story.current_render_id = r.id
    return {"render_id": r.id, "path": str(final), "music": bool(music), "light_leaks": len(cuts), "sound_effects": sfx_n,
            "director": {"look": (report.get("color") or {}).get("look"), "word_aligned": (report.get("subtitles") or {}).get("word_aligned"),
                         "lufs": ((report["audio"].get("loudness") or {}).get("after") or {}).get("input_i"),
                         "timeline": bool(report.get("timeline"))}}


def _export_timeline(session: Session, story: Story, sv: ScriptVersion, scenes: list, clips_dir: Path, d: Path, audio: Path,
                     music: dict | None, sfx_path: Path | None) -> str | None:
    """timeline.otio cạnh bản dựng: tư liệu gốc + lớp chữ + cảnh đã dựng + giọng/nhạc/hiệu ứng + marker đầu mỗi đoạn văn."""
    from ..services.director import timeline as dtl

    if not dtl.available():
        return None
    par = {t.segment_key: t.paragraph_idx for t in session.scalars(select(TTSSegment).where(TTSSegment.script_version_id == sv.id))}
    rows, markers, prev_par = [], [], None
    for sc in scenes:
        p_ = par.get((sc.narration_segment_ids or [None])[0])
        if p_ is not None and p_ != prev_par:
            markers.append((sc.start_seconds, (sc.payload or {}).get("caption") or f"Đoạn {p_ + 1}"))
            prev_par = p_
        rows.append({"idx": sc.idx, "start": sc.start_seconds, "end": sc.end_seconds, "bg": (sc.payload or {}).get("bg"),
                     "overlay": (sc.payload or {}).get("overlay"), "clip": str(clips_dir / f"clip_{sc.idx:03d}.mp4"),
                     "label": f"{sc.idx:03d} {sc.visual_type}"})
    title = sv.content["title_options"][sv.content["selected_title_index"]]["title"]
    total = scenes[-1].end_seconds if scenes else 0.0
    mp = Path(music["path"]) if music else None
    out = dtl.export(d / "timeline.otio", title=title, fps=get_settings().render_fps, total=total, scenes=rows, narration=audio,
                     music=mp, sfx=sfx_path, markers=markers, music_len=renderer.video_duration(mp) if mp else None)
    return str(out) if out else None


# ------------------------------------------------------------------ 9. SEO + thumbnail

def thumbnail_inputs(session: Session, story: Story, sv: ScriptVersion, r: Render) -> dict:
    """Đầu vào dựng thumbnail (dùng chung cho SEO job, nút "Tạo lại" và agent CTR): ảnh nền từ video, cảnh chính, câu mở đầu."""
    import json as _json

    d = Path(r.path).parent
    used_ids = [i for sc in session.scalars(select(Scene).where(Scene.story_id == story.id, Scene.script_version_id == sv.id)
                                              .order_by(Scene.idx)) for i in sc.asset_ids]
    approved = {a.id: a for a in session.scalars(select(Asset).where(Asset.story_id == story.id, Asset.review_status == "approved"))}
    photos = [approved[i] for i in dict.fromkeys(used_ids) if i in approved] or list(approved.values())
    # ảnh nền thumbnail: ảnh tĩnh đầu tiên; không có thì cắt một khung từ video B-roll đầu tiên
    pick = next((a for a in photos if a.media_type == "image" and a.local_path and Path(a.local_path).exists()
                 and renderer.is_landscape_enough(Path(a.local_path), "image")), None)
    photo = Path(pick.local_path) if pick else None
    if photo is None:
        vid = next((a for a in photos if a.media_type == "video" and a.local_path and Path(a.local_path).exists()
                    and renderer.is_landscape_enough(Path(a.local_path), "video")), None)
        if vid is not None:
            src = d / "thumbnail_source.jpg"
            photo = src if src.exists() else renderer.still_from_video(Path(vid.local_path), 1.5, src)
            pick = vid
    s = get_settings()
    plan_file = _plan_path(story, sv)
    plan = _json.loads(plan_file.read_text(encoding="utf-8")).get("plan", []) if plan_file.exists() else []
    scene_en = next((x.get("image_prompt_en") or x.get("query_en") for x in plan if x.get("image_prompt_en") or x.get("query_en")), "")
    hook = re.split(r"(?<=[.!?])\s", (sv.spoken_script or "").strip(), maxsplit=1)[0][:300]
    ch = session.get(Channel, story.channel_id) if story.channel_id else None
    brand = s.channel_brand or (ch.title.replace("[DEMO] ", "") if ch and ch.title else "")
    return {"photo": photo, "illus": bool(pick and pick.is_illustration), "photos": photos, "scene_en": scene_en, "hook": hook,
            "brand": brand, "dir": d}


def thumbnail_brain(story: Story, p: Providers):
    if story.is_demo:
        return None
    try:
        return getattr(p.get_writer(), "brain", None)
    except BlockedByCredentials:
        return None


def build_thumbnails(session: Session, story: Story, inp: dict, brief: dict, prefix: str = "thumbnail", seed: int = 7) -> tuple[list[Path], dict]:
    """Ảnh nền AI theo brief (A), ảnh từ video (B) → 2 file JPG 1280×720. Trả (đường dẫn, brief kèm ghi chú ảnh nền)."""
    import json as _json

    s = get_settings()
    d, photo, illus = inp["dir"], inp["photo"], inp["illus"]
    from ..services.media import illustration as il

    if il.style_for(story) == "hoat_hinh":  # video vẽ tay → nền thumbnail cũng vẽ tay cùng phong cách
        brief = {**brief, "image_prompt_en": il.scene_prompt(brief["image_prompt_en"])}
    ai_bg, ai_note = thumbnail.ai_background(brief, s.artifacts_dir / "_ai_cache", session, story.id, seed=seed)
    common = dict(headline=brief["headline"], highlight=brief["highlight"], brand=inp["brand"])
    bg_a, bg_b = (ai_bg or photo), (photo or ai_bg)
    from ..services.media import mascot as ms

    stick = {v: ms.sticker(pose, 560) for v, pose in ms.THUMB_POSES.items()} if ms.choice() != "tat" else {}
    t1 = thumbnail.make_thumbnail(d / f"{prefix}_A.jpg", "", bg_a, "A", story.is_demo, illus and not ai_bg,
                                  ai_label=bool(ai_bg), mascot=stick.get("A"), **common)
    t2 = thumbnail.make_thumbnail(d / f"{prefix}_B.jpg", "", bg_b, "B", story.is_demo, illus and bg_b == photo,
                                  ai_label=bool(ai_bg) and bg_b == ai_bg, mascot=stick.get("B"), **common)
    full = {**brief, "ai_background": str(ai_bg) if ai_bg else None, "ai_note": ai_note}
    (d / f"{prefix}_brief.json").write_text(_json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8")
    return [t1, t2], full


def seo_job(session: Session, story: Story, p: Providers) -> dict:
    sv = current_script(session, story)
    r = session.get(Render, story.current_render_id)
    news = story.news_item
    content = sv.content
    title = content["title_options"][content["selected_title_index"]]["title"]
    inp = thumbnail_inputs(session, story, sv, r)
    photos = inp["photos"]
    # Thumbnail theo PROMPT MẪU của chủ kênh: Phòng Đạo diễn viết prompt ảnh + chữ lớn, AI vẽ nền (A), ảnh từ video làm nền (B)
    brief = thumbnail.make_brief(title=title, topic=story.topic, hook=inp["hook"], scene_en=inp["scene_en"], pillar=story.pillar,
                                 brain=thumbnail_brain(story, p), story_id=story.id)
    paths, _ = build_thumbnails(session, story, inp, brief)
    r.thumbnail_paths = [str(x) for x in paths]
    # chương theo đoạn văn
    paras = {}
    for t in session.scalars(select(TTSSegment).where(TTSSegment.script_version_id == sv.id).order_by(TTSSegment.idx)):
        paras.setdefault(t.paragraph_idx, (t.start, t.text))
    marks = [(start, storyboard.chapter_title(txt)) for _, (start, txt) in sorted(paras.items()) if start > 0]
    chapters = seo.chapters_from_scenes([], marks)
    sources = [x for x in (news.supporting_sources or [])]
    credits = list(dict.fromkeys(a.license.attribution_text for a in photos if a.license and a.license.attribution_text))[:40]
    music = _pick_music(story)
    if music and music.get("credit"):
        credits.append(f"Nhạc nền: {music['credit']}")
    idem_tag = "evcs-" + input_hash(story.id, r.sha256)[:12]
    desc = seo.build_description(main_angle=content["main_angle"], summary_line=content["title_options"][0]["title"],
                                 chapters=chapters, sources=sources, asset_credits=credits,
                                 has_estimates="phép tính ví dụ" in sv.spoken_script or "ví dụ" in sv.spoken_script,
                                 pillar=story.pillar, is_demo=story.is_demo,
                                 analysis=fc.analysis_mode() or any(c.status == "reported" for c in story_claims(session, story)),
                                 personal=content_rules_on())
    tags = seo.build_tags(story.pillar, news.model_names or [], news.entities or [], idem_tag)
    v = SEOVariant(story_id=story.id, render_id=r.id, title_options=content["title_options"],
                   selected_index=content["selected_title_index"], description=desc, tags=tags,
                   chapters=[{"t": c["t"], "title": c["title"]} for c in chapters], hashtags=desc.splitlines()[-1].split())
    session.add(v)
    session.flush()
    return {"seo_id": v.id, "title": title, "thumbnails": r.thumbnail_paths}


# ------------------------------------------------------------------ 10. media QA

def qa_job(session: Session, story: Story, p: Providers) -> dict:
    s = get_settings()
    r = session.get(Render, story.current_render_id)
    sv = current_script(session, story)
    v = session.scalar(select(SEOVariant).where(SEOVariant.render_id == r.id).order_by(SEOVariant.created_at.desc()))
    scenes = list(session.scalars(select(Scene).where(Scene.story_id == story.id, Scene.script_version_id == sv.id)))
    used_ids = {a for sc in scenes for a in sc.asset_ids}
    assets = [{"id": a.id, "review_status": a.review_status if a.license and a.license.license_name else "missing_license"}
              for a in session.scalars(select(Asset).where(Asset.id.in_(used_ids)))] if used_ids else []
    verified = {c.claim_key for c in story_claims(session, story) if fc.is_fact(c.status)}
    facts_ok = all(cid in verified for sc in scenes for cid in sc.claim_ids) and all(
        f["claim_id"] in verified for f in sv.content.get("production_notes", {}).get("key_on_screen_facts", []))
    import json as _json

    mj = Path(r.path).parent / "music.json"
    music_info = _json.loads(mj.read_text(encoding="utf-8")) if mj.exists() else {}
    res = media_qa.run_media_qa(Path(r.path), exact_10min=True, dur_min=s.duration_min_seconds, dur_max=s.duration_max_seconds,
                                music_present=bool(music_info.get("music")), music_db=float(music_info.get("volume_db") or -20),
                                assets=assets, on_screen_facts_ok=facts_ok, description=v.description if v else "",
                                sources=story.news_item.supporting_sources or [],
                                thumbnail=Path(r.thumbnail_paths[0]) if r.thumbnail_paths else None,
                                subtitle=Path(r.subtitle_srt_path) if r.subtitle_srt_path else None,
                                hard_min_seconds=0 if s.allow_short_duration_for_tests else MIN_VIDEO_SECONDS)
    if res["sha256"] != r.sha256:
        res["passed"] = False
        res["checks"].append({"name": "Checksum khớp file render", "ok": False, "detail": "file đã thay đổi"})
    vr = visual_report(story, sv)
    if vr:  # chỉ CẢNH BÁO (không chặn): điểm đa dạng hình ảnh
        res["checks"].append({"name": f"Hình ảnh đa dạng (≥ {vr_good()} điểm)", "ok": bool(vr.get("good")), "blocking": False,
                              "detail": f"{vr['score']} điểm · {vr['unique_visuals']} hình khác nhau / {vr['body_scenes']} cảnh"
                                        + (f" · {'; '.join(vr['notes'][:2])}" if vr.get("notes") else "")})
    dr = Path(r.path).parent / "director_report.json"
    if dr.exists():  # chỉ CẢNH BÁO: độ to bản mix so với chuẩn YouTube (Đạo diễn — director/audio.py)
        loud = ((_json.loads(dr.read_text(encoding="utf-8")).get("audio") or {}).get("loudness") or {})
        after = (loud.get("after") or {}).get("input_i")
        if after is not None:
            tgt = float(loud.get("target") or s.loudness_target)
            res["checks"].append({"name": f"Âm lượng chuẩn YouTube ({tgt:.0f} LUFS ±1,5)", "ok": abs(after - tgt) <= 1.5,
                                  "blocking": False, "detail": f"{after:.1f} LUFS, đỉnh {(loud['after'].get('input_tp')):.1f} dBTP"})
    from ..services import quality_gates as qg

    if not res["passed"] and qg.skip_on():  # "Bỏ qua mọi kiểm tra": lỗi Media QA thành cảnh báo (trừ mục không bỏ được)
        res = qg.override(res, "media", "cài đặt: Bỏ qua mọi kiểm tra") or res
    r.qa, r.qa_passed, r.duration, r.width, r.height = res, res["passed"], res["duration"], res["width"], res["height"]
    session.commit()
    if not r.qa_passed:
        raise GateBlocked([f"Media QA: {c['name']} — {c['detail']}" for c in res["checks"] if not c["ok"] and c.get("blocking", True)])
    return {"qa": res["summary"]}


def visual_report(story: Story, sv: ScriptVersion) -> dict | None:
    """Báo cáo chống lặp hình của bản dựng hiện tại (scenes_v<N>/visual_report.json)."""
    import json as _json

    p = story_dir(story) / f"scenes_v{sv.version}" / "visual_report.json"
    try:
        return _json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        return None


def plan_summary(story: Story, sv: ScriptVersion) -> dict | None:
    """Ai đã lập kế hoạch cảnh (Claude hay từ điển) + kiểu hình + tranh chibi / ảnh AI — hiện ở trang Tư liệu & cảnh."""
    import json as _json

    from ..services.media import illustration as il

    p = _plan_path(story, sv)
    try:
        doc = _json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        doc = None
    if not doc:
        return None
    plan = doc.get("plan") or []
    llm = sum(1 for x in plan if x.get("source") == "llm")
    cart = doc.get("cartoons") or {}
    return {"style": il.style_for(story), "scenes": len(plan), "by_claude": llm, "by_rules": len(plan) - llm,
            "claude_slides": sum(1 for x in plan if x.get("slide")), "claude_cartoons": sum(1 for x in plan if x.get("cartoon")),
            "cartoons_planned": cart.get("planned", 0), "cartoons_made": len(cart.get("scenes") or {}),
            "ai_images_made": doc.get("ai_images_made", 0), "queries": len(doc.get("queries") or []),
            "main_subject": doc.get("main_subject"), "notes": list(dict.fromkeys((doc.get("ai_notes") or []) + (cart.get("notes") or [])))[:5],
            "errors": (doc.get("errors") or [])[:5]}


def vr_good() -> int:
    from ..services.visual_variety import GOOD_SCORE

    return GOOD_SCORE


# ------------------------------------------------------------------ 11. upload private

def upload_gate(session: Session, story: Story) -> list[str]:
    """Gate backend chặn MỌI đường đi vào upload. Trả danh sách lý do (rỗng = được phép)."""
    s = get_settings()
    reasons = []
    if story.state not in (S.READY_TO_UPLOAD.value, S.UPLOADING.value):
        reasons.append(f"Trạng thái {story.state} chưa phải READY_TO_UPLOAD")
    r = session.get(Render, story.current_render_id) if story.current_render_id else None
    if not r or not r.qa_passed:
        reasons.append("QA render chưa PASS")
    elif not Path(r.path).exists() or file_sha256(Path(r.path)) != r.sha256:
        reasons.append("File render không khớp checksum đã QA")
    claims = story_claims(session, story)
    reasons += fc.blocking_claims(claims)
    if fc.analysis_mode() and not fc.off_mode() and r:
        # chế độ phân tích không chặn vì tin chưa xác minh, nhưng claim mà KỊCH BẢN ĐÃ DÙNG phải còn nguồn (không bịa)
        sv_r = session.get(ScriptVersion, r.script_version_id)
        used = {e["claim_id"] for e in (sv_r.content.get("editorial_claim_map") or [])} if sv_r else set()
        used |= {f["claim_id"] for f in ((sv_r.content.get("production_notes") or {}).get("key_on_screen_facts") or [])} if sv_r else set()
        for c in claims:
            if c.claim_key in used and not (fc.is_fact(c.status) or c.status == "inference"):
                reasons.append(f"Kịch bản dùng claim {c.claim_key} nhưng claim này giờ là '{c.status}' (không còn nguồn hợp lệ)")
    if any(c.status == "verified" and not c.source_url for c in claims):
        reasons.append("Có claim verified thiếu source_url")
    if not fc.off_mode() and not fc.freshness_ok(story.freshness_checked_at):
        reasons.append("freshness_check quá hạn — cần chạy lại FactCheckJob")
    if r:
        scenes = session.scalars(select(Scene).where(Scene.story_id == story.id, Scene.script_version_id == r.script_version_id))
        ids = {a for sc in scenes for a in sc.asset_ids}
        for a in session.scalars(select(Asset).where(Asset.id.in_(ids))) if ids else []:
            if a.review_status != "approved" or not (a.license and a.license.license_name):
                reasons.append(f"Asset {a.id[:8]} thiếu license/được duyệt")
    ch = session.get(Channel, story.channel_id) if story.channel_id else None
    if ch is None:
        reasons.append("Chưa chọn kênh đích")
    elif s.youtube_expected_channel_id and ch.youtube_channel_id != s.youtube_expected_channel_id:
        reasons.append("Kênh đã chọn khác YOUTUBE_EXPECTED_CHANNEL_ID")
    elif ch.is_demo != (youtube_mode() == "demo"):
        reasons.append("Kênh DEMO không dùng được ở production (và ngược lại)")
    if story.mode == "AUTOPILOT_PRIVATE":
        from .autoops import is_on

        if not is_on(session, "autopilot_enabled") or not story.autopilot_authorized:
            reasons.append("Autopilot Private chưa được chủ kênh cho phép")
    elif not story.upload_requested_by:
        reasons.append("MANUAL: chủ kênh chưa bấm 'Tải lên RIÊNG TƯ'")
    return reasons


def make_youtube_client(session: Session, channel: Channel, p: Providers):
    if p.youtube is not None:
        return p.youtube
    from ..security import decrypt_str, encrypt_str
    from ..services.youtube.client import DemoYouTubeClient, GoogleYouTubeClient, credentials_from_json

    if youtube_mode() == "demo":
        return DemoYouTubeClient(channel_id=channel.youtube_channel_id, channel_title=channel.title)
    if not channel.oauth_token_encrypted:
        from ..errors import BlockedByCredentials
        raise BlockedByCredentials("Kênh chưa kết nối OAuth")

    def on_refresh(tok: str):
        channel.oauth_token_encrypted = encrypt_str(tok)
        channel.token_refreshed_at = now()

    return GoogleYouTubeClient(credentials_from_json(decrypt_str(channel.oauth_token_encrypted)), on_refresh=on_refresh)


def _record_first_thumbnail(session: Session, story: Story, up: YouTubeUpload, path: Path) -> None:
    """Lịch sử thumbnail: ảnh đặt lúc tải lên (agent CTR đo từ đây, Phòng Đạo diễn tránh lặp lại chữ này)."""
    import json as _json

    from ..models import ThumbnailChange

    bf = path.with_name(path.name.rsplit("_", 1)[0] + "_brief.json")
    try:
        b = _json.loads(bf.read_text(encoding="utf-8")) if bf.exists() else {}
    except ValueError:
        b = {}
    session.add(ThumbnailChange(story_id=story.id, youtube_video_id=up.youtube_video_id, actor="upload", action="upload",
                                reason="Thumbnail lúc tải lên", headline=b.get("headline"), highlight=b.get("highlight"),
                                image_prompt=b.get("image_prompt_en"), source=b.get("source"), paths=[str(path)],
                                uploaded=True, uploaded_path=str(path), is_demo=story.is_demo))


def upload_private_job(session: Session, story: Story, p: Providers) -> dict:
    s = get_settings()
    reasons = upload_gate(session, story)
    if reasons:
        raise GateBlocked(reasons)
    r = session.get(Render, story.current_render_id)
    ch = session.get(Channel, story.channel_id)
    v = session.scalar(select(SEOVariant).where(SEOVariant.render_id == r.id).order_by(SEOVariant.created_at.desc()))
    idem = f"{story.id}:{r.sha256}:{ch.youtube_channel_id}"
    up = session.scalar(select(YouTubeUpload).where(YouTubeUpload.idempotency_key == idem))
    if up is None:
        up = YouTubeUpload(story_id=story.id, render_id=r.id, channel_id=ch.id, idempotency_key=idem,
                           privacy_status_requested=PRIVATE, is_demo=ch.is_demo)
        session.add(up)
        session.commit()
    client = make_youtube_client(session, ch, p)
    me = client.get_my_channel()
    if me["id"] != ch.youtube_channel_id:
        up.status, up.error = "failed", "Kênh OAuth không khớp kênh đích"
        session.commit()
        raise ChannelMismatch(f"OAuth đang ở kênh {me['id']} nhưng kênh đích là {ch.youtube_channel_id}")
    up.attempts += 1
    if not up.youtube_video_id:
        tag = v.tags[0]  # evcs-<hash> — tag idempotency
        existing = client.find_existing_by_tag(tag)
        if existing:
            up.youtube_video_id = existing
            audit(session, "system", "youtube.reconciled_existing", "youtube_upload", up.id, video_id=existing)
        else:
            body = build_insert_body(title=v.selected_title, description=v.description, tags=v.tags,
                                     category_id=s.youtube_category_id,
                                     made_for_kids_confirmed_false=s.youtube_made_for_kids_confirmed_false,
                                     contains_synthetic_media=s.youtube_contains_synthetic_media)
            up.status = "uploading"
            session.commit()
            vid = client.insert_video(body, Path(r.path))
            up.youtube_video_id, up.status = vid, "uploaded"
        session.commit()  # lưu video id NGAY để retry không đăng trùng
    if r.thumbnail_paths and not up.thumbnail_set:
        try:
            client.set_thumbnail(up.youtube_video_id, Path(r.thumbnail_paths[0]))
            up.thumbnail_set = True
            _record_first_thumbnail(session, story, up, Path(r.thumbnail_paths[0]))
        except Exception as e:  # thumbnail lỗi không chặn private
            up.error = f"Thumbnail chưa đặt được: {redact(e)}"
    privacy = client.get_privacy(up.youtube_video_id)
    if privacy != PRIVATE:
        audit(session, "system", "youtube.privacy_mismatch", "youtube_upload", up.id, observed=privacy)
        client.force_private(up.youtube_video_id)
        privacy = client.get_privacy(up.youtube_video_id)
        if privacy != PRIVATE:
            up.privacy_status_observed = privacy
            session.commit()
            raise PrivacyViolation(f"Video {up.youtube_video_id} đọc lại privacy={privacy}, không phải private")
    up.privacy_status_observed, up.verified_at, up.status = PRIVATE, now(), "verified"
    audit(session, "system", "youtube.upload_private_verified", "youtube_upload", up.id, video_id=up.youtube_video_id,
          is_demo=up.is_demo)
    session.flush()
    return {"video_id": up.youtube_video_id, "privacy": PRIVATE, "is_demo": up.is_demo}


# ------------------------------------------------------------------ 12. Telegram

def notify_telegram_job(session: Session, story: Story, p: Providers) -> dict:
    s = get_settings()
    up = session.scalar(select(YouTubeUpload).where(YouTubeUpload.story_id == story.id, YouTubeUpload.status == "verified"))
    if not up or up.privacy_status_observed != PRIVATE:
        raise GateBlocked("Chỉ gửi Telegram sau khi YouTube xác nhận PRIVATE")
    chats = s.allowed_chat_ids or ({"DEMO_CHAT"} if story.is_demo else set())
    if not chats:
        from ..errors import BlockedByCredentials
        raise BlockedByCredentials("Thiếu TELEGRAM_ALLOWED_CHAT_IDS")
    r = session.get(Render, story.current_render_id)
    v = session.scalar(select(SEOVariant).where(SEOVariant.render_id == r.id).order_by(SEOVariant.created_at.desc()))
    news = story.news_item
    unverified = sum(c.status in ("unverified", "contested") and c.is_key for c in story_claims(session, story))
    review_url = f"{s.public_base_url.rstrip('/')}/api/review/{story.id}?t={sign_link('review', story.id)}"
    studio = f"https://studio.youtube.com/video/{up.youtube_video_id}/edit"
    pub_date = news.published_at.strftime("%d/%m/%Y") if news.published_at else "không rõ ngày"
    from .autoops import local_hhmm, schedule_publish

    publish_at = schedule_publish(story)  # Tự động hoàn toàn: hẹn giờ tự công khai (nút Dừng đi kèm)
    text = build_review_message(
        topic=story.topic, pillar=story.pillar, title=v.selected_title, duration_s=r.duration or 0,
        source_line=f"{news.publisher} — {pub_date}", qa_summary=r.qa.get("summary", "?"), unverified=unverified,
        review_url=review_url, studio_url=studio, video_id=up.youtube_video_id, is_demo=story.is_demo,
        publish_at=(local_hhmm(publish_at) + (" (giờ vàng)" if s.golden_hours_enabled else "")) if publish_at else None)
    tg = p.get_telegram()
    sent = 0
    for chat in sorted(chats):
        msg = session.scalar(select(TelegramMessage).where(TelegramMessage.story_id == story.id, TelegramMessage.chat_id == chat))
        if msg and msg.status == "sent":
            sent += 1
            continue
        if msg is None:
            msg = TelegramMessage(story_id=story.id, chat_id=chat, text=text, is_demo=tg.is_demo, attempts=0)
            session.add(msg)
        exp = now() + timedelta(seconds=s.telegram_callback_ttl_seconds)
        ta, trv, th = random_token(), random_token(), random_token()
        session.add(TelegramCallbackToken(token=ta, story_id=story.id, action="approve", chat_id=chat, expires_at=exp))
        session.add(TelegramCallbackToken(token=trv, story_id=story.id, action="request_revision", chat_id=chat, expires_at=exp))
        if publish_at:
            session.add(TelegramCallbackToken(token=th, story_id=story.id, action="hold", chat_id=chat, expires_at=exp))
        msg.attempts += 1
        try:
            mid = tg.send(chat, text, build_buttons(ta, trv, studio, review_url, hold_token=th if publish_at else None),
                          Path(r.thumbnail_paths[0]) if r.thumbnail_paths else None)
            msg.message_id, msg.status, msg.error = mid, "sent", None
            sent += 1
        except RetryableError as e:
            msg.status, msg.error = "failed", redact(e)
            session.commit()
            raise
        session.commit()
    return {"sent": sent, "chats": len(chats)}


# ------------------------------------------------------------------ 13. refresh status (quan sát, không thay đổi)

def refresh_status_job(session: Session, story: Story, p: Providers) -> dict:
    up = session.scalar(select(YouTubeUpload).where(YouTubeUpload.story_id == story.id, YouTubeUpload.youtube_video_id.is_not(None)))
    if not up:
        return {"observed": None}
    ch = session.get(Channel, up.channel_id)
    client = make_youtube_client(session, ch, p)
    privacy = client.get_privacy(up.youtube_video_id)
    up.privacy_status_observed, up.observed_at = privacy, now()
    if privacy == "public" and story.state in (S.EDITOR_REVIEW.value, S.APPROVED_PRIVATE.value):
        transition(session, story, S.PUBLISHED_MANUALLY_OBSERVED, note="Chủ kênh đã tự công khai trên YouTube Studio")
        session.add(ReviewEvent(story_id=story.id, action="observed_published", actor="RefreshStatusJob", via="youtube",
                                note="Quan sát thấy video đã được chủ kênh công khai thủ công"))
    return {"observed": privacy}


# ------------------------------------------------------------------ pipeline

def _step(session, story, job_type, ihash, fn, p, **kw):
    return run_job(session, story, job_type, ihash, lambda: fn(session, story, p, **kw))


def run_pipeline(story_id: str, providers: Providers | None = None, actor: str = "system",
                 session: Session | None = None, stop_at: str | None = None) -> dict:
    """Chạy từ trạng thái hiện tại tới điểm dừng tiếp theo (chờ người duyệt hoặc hoàn tất).

    MANUAL dừng ở SCRIPT_DRAFT (chờ duyệt script) và READY_TO_UPLOAD (chờ bấm upload RIÊNG TƯ).
    AUTOPILOT_PRIVATE chạy tiếp nếu mọi gate tự động PASS.
    """
    from ..db import SessionLocal

    p = providers or Providers()
    own = session is None
    session = session or SessionLocal()
    s = get_settings()
    try:
        story = session.get(Story, story_id)
        if story is None:
            raise PermanentError("Story không tồn tại")
        if not acquire_lease(session, story_id):
            return {"state": story.state, "note": "Story đang được worker khác xử lý"}
        story = session.get(Story, story_id)
        try:
            if story.state in (S.FAILED_RETRYABLE.value, S.NEEDS_REVIEW.value, S.FAILED_PERMANENT.value) and story.resume_state:
                transition(session, story, S(story.resume_state), actor, "resume")
                session.commit()
            auto = story.mode == "AUTOPILOT_PRIVATE" and story.autopilot_authorized
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.DISCOVERED.value:
                transition(session, story, S.RESEARCHING, actor)
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.RESEARCHING.value:
                _step(session, story, "FactCheckJob", input_hash(story.id, "fc", now().date().isoformat(), story.updated_at), fact_check_job, p)
                transition(session, story, S.FACT_CHECK_PENDING, actor)
                session.commit()
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.FACT_CHECK_PENDING.value:
                _step(session, story, "ResearchJob", input_hash(story.id, "rp", story.revision, story.editorial_notes), research_job, p)
                transition(session, story, S.SCRIPT_DRAFT, actor)
                session.commit()
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.SCRIPT_DRAFT.value:
                from ..services import web_claude

                if web_claude.on(story) and web_claude.pending(session, story) is not None:
                    session.commit()
                    return {"state": story.state, "waiting_for": "Bài từ Claude web (chủ kênh dán)"}
                sv = session.get(ScriptVersion, story.current_script_version_id) if story.current_script_version_id else None
                if sv is None or not sv.qa_passed:
                    if sv is None and web_claude.on(story):  # Claude trên web: soạn prompt, chờ chủ kênh dán bài
                        req = web_claude.request(session, story, tg=p.telegram)
                        session.commit()
                        return {"state": story.state, "waiting_for": "Bài từ Claude web (chủ kênh dán)", "web_request_id": req.id}
                    if sv is None:
                        _step(session, story, "ScriptJob", input_hash(story.id, latest_pack(session, story).id, 0), script_job, p)
                        session.commit()
                        sv = current_script(session, story)
                if not sv.qa_passed and _override_script(sv):
                    session.commit()  # bản trượt QA từ trước khi bật "Bỏ qua mọi kiểm tra" → dùng luôn, không viết lại
                if not sv.qa_passed:
                    raise GateBlocked([f"Script QA chưa đạt (v{sv.version})"])
                if not (auto or story.script_approved_by):
                    session.commit()
                    return {"state": story.state, "waiting_for": "Biên tập viên duyệt kịch bản"}
                transition(session, story, S.SCRIPT_APPROVED_FOR_RENDER, actor)
                session.commit()
            # TTS + vòng chỉnh thời lượng theo audio thật
            revisions = 0
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            while story.state == S.SCRIPT_APPROVED_FOR_RENDER.value:
                sv = current_script(session, story)
                try:
                    try:
                        tts_ver = p.get_tts().model_version  # đổi bộ đọc (vd: demo → VieNeu) thì phải đọc lại
                    except BlockedByCredentials:
                        tts_ver = "unavailable"
                    _step(session, story, "TTSJob", input_hash(sv.id, get_setting(session, "voice", s.vieneu_voice), tts_ver),
                          tts_job, p)
                    transition(session, story, S.TTS_DONE, actor)
                    session.commit()
                except DurationOutOfRange as e:
                    session.commit()
                    from ..agents import learning

                    learning.on_audio_measured(session, sv.word_count, e.seconds)
                    session.commit()
                    revisions += 1
                    if revisions > s.max_script_revisions:
                        raise GateBlocked([f"Sai thời lượng sau {s.max_script_revisions} lần viết lại: {e.seconds:.0f}s "
                                           f"(mục tiêu {s.duration_min_seconds:.0f}–{s.duration_max_seconds:.0f}s)"])
                    transition(session, story, S.SCRIPT_DRAFT, actor, f"Viết lại vì audio {e.seconds:.0f}s")
                    from ..services import web_claude

                    if web_claude.on(story):  # Claude web: prompt "viết dài/ngắn hơn", chờ chủ kênh dán lại
                        req = web_claude.request(session, story, actual_audio_seconds=e.seconds, prev=sv, tg=p.telegram)
                        session.commit()
                        return {"state": story.state, "waiting_for": "Bài viết lại từ Claude web", "web_request_id": req.id}
                    _step(session, story, "ScriptJob", input_hash(sv.id, "dur", round(e.seconds, 1)), script_job, p,
                          actual_audio_seconds=e.seconds)
                    transition(session, story, S.SCRIPT_APPROVED_FOR_RENDER, actor, "duration-fix (QA đạt)")
                    session.commit()
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.TTS_DONE.value:
                sv = current_script(session, story)
                _step(session, story, "MediaJob", input_hash(story.id, sv.id), media_job, p)
                transition(session, story, S.ASSETS_READY, actor)
                session.commit()
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.ASSETS_READY.value:
                sv = current_script(session, story)
                if not fc.freshness_ok(story.freshness_checked_at):
                    _step(session, story, "FactCheckJob", input_hash(story.id, "fc-render", now().isoformat()), fact_check_job, p)
                _step(session, story, "StoryboardJob", input_hash(sv.id, "sb"), storyboard_job, p)
                transition(session, story, S.RENDERING, actor)
                session.commit()
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.RENDERING.value:
                sv = current_script(session, story)
                _step(session, story, "RenderJob", input_hash(sv.id, "render"), render_job, p)
                _step(session, story, "SEOJob", input_hash(story.current_render_id, "seo"), seo_job, p)
                transition(session, story, S.QA_PENDING, actor)
                session.commit()
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.QA_PENDING.value:
                _step(session, story, "MediaQAJob", input_hash(story.current_render_id, "qa"), qa_job, p)
                transition(session, story, S.READY_TO_UPLOAD, actor)
                session.commit()
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.READY_TO_UPLOAD.value:
                if not auto and not story.upload_requested_by:
                    return {"state": story.state, "waiting_for": "Chủ kênh bấm 'Tải lên RIÊNG TƯ'"}
                if not fc.freshness_ok(story.freshness_checked_at):
                    _step(session, story, "FactCheckJob", input_hash(story.id, "fc-upload", now().isoformat()), fact_check_job, p)
                reasons = upload_gate(session, story)
                if reasons:
                    raise GateBlocked(reasons)
                transition(session, story, S.UPLOADING, actor)
                session.commit()
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.UPLOADING.value:
                try:
                    _step(session, story, "UploadPrivateJob", input_hash(story.current_render_id, story.channel_id), upload_private_job, p)
                except RetryableError:
                    session.rollback()
                    story = session.get(Story, story_id)
                    transition(session, story, S.READY_TO_UPLOAD, actor, "upload lỗi mạng — sẽ resume, không đăng trùng")
                    session.commit()
                    raise
                transition(session, story, S.UPLOADED_PRIVATE, actor)
                session.commit()
            if stop_at and story.state == stop_at:
                return {"state": story.state, "stopped_at": stop_at}
            if story.state == S.UPLOADED_PRIVATE.value:
                try:
                    _step(session, story, "NotifyTelegramJob", input_hash(story.id, "tg", story.current_render_id), notify_telegram_job, p)
                    transition(session, story, S.TELEGRAM_NOTIFIED, actor)
                    transition(session, story, S.EDITOR_REVIEW, actor)
                    story.blockers = []
                except Exception as e:  # Telegram lỗi: video VẪN private, giữ UPLOADED_PRIVATE + cảnh báo
                    session.rollback()
                    story = session.get(Story, story_id)
                    story.blockers = [f"Telegram chưa gửi được: {redact(e)}"]
                    story.last_error = redact(e)
                    audit(session, "system", "telegram.failed", "story", story.id, error=redact(e))
                    session.commit()
                    if not was_logged(e):
                        log.warning("Telegram chưa gửi được cho story %s: %s", story_id, redact(e), exc_info=e,
                                    extra={"evcs_source": "telegram", "evcs_story_id": story_id})
                session.commit()
            return {"state": story.state, "blockers": story.blockers}
        except DurationOutOfRange as e:  # pragma: no cover - đã xử lý trong vòng lặp
            fail_story(session, story, GateBlocked(str(e)))
            return {"state": session.get(Story, story_id).state, "error": str(e)}
        except Exception as e:
            fail_story(session, story, e)  # rollback trước rồi mới ghi log → không giữ khoá DB khi ghi Nhật ký lỗi
            st = session.get(Story, story_id)
            if not was_logged(e):
                gate = isinstance(e, (GateBlocked, BlockedByCredentials))
                log.log(logging.WARNING if gate else logging.ERROR, "Pipeline dừng ở story %s (%s): %s", story_id,
                        st.state, redact(e), exc_info=None if gate else e,
                        extra={"evcs_source": "pipeline", "evcs_story_id": story_id,
                               "evcs_details": {"topic": st.topic, "state": st.state, "blockers": st.blockers}})
            return {"state": st.state, "error": st.last_error, "blockers": st.blockers}
        finally:
            release_lease(session, story_id)
    finally:
        if own:
            session.close()


# ------------------------------------------------------------------ review / revision / autopilot

def apply_review(session: Session, story: Story, action: str, actor: str, via: str, note: str | None = None) -> dict:
    """Duyệt KHÔNG BAO GIỜ đổi privacy YouTube. Yêu cầu sửa → story-version mới; bản private cũ giữ nguyên."""
    if story.state not in {x.value for x in HAS_PRIVATE_UPLOAD} - {S.REVISION_REQUESTED.value, S.REJECTED.value}:
        raise GateBlocked(f"Chưa thể duyệt ở trạng thái {story.state}")
    if story.state in (S.UPLOADED_PRIVATE.value, S.TELEGRAM_NOTIFIED.value):
        transition(session, story, S.EDITOR_REVIEW, actor)
    ev = ReviewEvent(story_id=story.id, action=action, actor=actor, via=via, note=note)
    session.add(ev)
    out: dict = {"story_id": story.id}
    from ..agents import learning

    if action == "approve":
        transition(session, story, S.APPROVED_PRIVATE, actor, "Đã kiểm duyệt — video VẪN RIÊNG TƯ")
    elif action == "request_revision":
        new = create_revision(session, story, note or "", actor)
        ev.new_story_id = new.id
        out["new_story_id"] = new.id
        learning.on_revision_requested(session, story, note or "")
    elif action == "reject":
        transition(session, story, S.REJECTED, actor)
        learning.on_rejected(session, story, note)
    else:
        raise GateBlocked(f"Hành động không hợp lệ: {action}")
    out["state"] = story.state
    return out


def create_revision(session: Session, story: Story, note: str, actor: str) -> Story:
    transition(session, story, S.REVISION_REQUESTED, actor, note[:200])
    new = Story(news_item_id=story.news_item_id, parent_story_id=story.id, revision=story.revision + 1, pillar=story.pillar,
                topic=story.topic, core_question=story.core_question,
                editorial_notes=(story.editorial_notes + "\n" if story.editorial_notes else "") + f"[Yêu cầu sửa v{story.revision}] {note}",
                mode="MANUAL", channel_id=story.channel_id, is_demo=story.is_demo)
    session.add(new)
    session.flush()
    audit(session, actor, "story.revision_created", "story", new.id, parent=story.id)
    return new


def p_writer(providers: Providers | None):
    try:
        return (providers or Providers()).get_writer()
    except BlockedByCredentials:
        return None


def autopilot_tick(session: Session, providers: Providers | None = None, wait: bool = True) -> dict:
    """Mở MỘT tin mới cho Autopilot. wait=False: chạy pipeline ở nền (dùng khi bù chỉ tiêu mỗi 10 phút)."""
    s = get_settings()
    from .autoops import full_auto, is_on

    if not is_on(session, "autopilot_enabled"):
        return {"ran": False, "reason": "Autopilot đang tắt"}
    ch = session.scalar(select(Channel).where(Channel.selected.is_(True)))
    if ch is None:
        return {"ran": False, "reason": "Chưa chọn kênh đích"}
    from ..services.ingest import reapply_fact_mode

    reapply_fact_mode(session)  # tin quét trước khi đổi chế độ xử lý tin cũng được xếp lại
    from ..agents.goals import behind_today, is_dead

    week = sum(1 for st in session.scalars(select(Story).where(Story.mode == "AUTOPILOT_PRIVATE",
                                                               Story.created_at >= now() - timedelta(days=7))) if not is_dead(st))
    if week >= s.max_videos_per_week:
        return {"ran": False, "reason": f"Đã đạt {s.max_videos_per_week} video/tuần"}
    from ..agents import budget

    ok, why = budget.can_start_story(session)  # Ban Tài chính: tối đa N tin/ngày và phải còn đủ tiền cho một video
    if not ok:
        return {"ran": False, "reason": why}
    from ..agents.growth import autopilot_priority, pillar_weights

    used = {x for (x,) in session.execute(select(Story.news_item_id))}
    cands = list(session.scalars(select(NewsItem).where(NewsItem.status == "shortlist", NewsItem.score >= s.score_autopilot)
                                 .order_by(NewsItem.score.desc())))
    if (full_auto() or behind_today(session)) and not [n for n in cands if n.id not in used]:
        # Tự động hoàn toàn hoặc đang chậm chỉ tiêu ngày: thiếu tin ≥ ngưỡng Autopilot thì lấy tin trong shortlist
        # (≥ ngưỡng shortlist, vẫn phải đủ claim theo chế độ xử lý tin)
        cands = list(session.scalars(select(NewsItem).where(NewsItem.status == "shortlist", NewsItem.score >= s.score_shortlist)
                                     .order_by(NewsItem.score.desc())))
    w = pillar_weights(session)  # Ban Tăng trưởng: ưu tiên trụ cột đang mang lại doanh thu/lượt xem (không hạ ngưỡng điểm)
    from ..agents import ref_channels as refc

    cands = [n for n in cands if not refc.is_ref(n)]  # chủ đề kênh mẫu đi theo lịch riêng bên dưới
    cands.sort(key=lambda n: -autopilot_priority(n.score, n.pillar, w))
    # Lịch: mỗi ngày `hot_news_per_day` video tin nóng, các suất còn lại làm theo Kênh mẫu (chủ đề mới, tự nghiên cứu)
    origin = refc.next_origin(session)
    if origin == "ref" or not [n for n in cands if n.id not in used]:
        try:
            writer = p_writer(providers)
            ref = refc.ref_candidate(session, writer)
        except Exception:  # noqa: BLE001 — kênh mẫu lỗi thì vẫn làm tin nóng
            log.exception("Kênh mẫu: không chuẩn bị được chủ đề", extra={"evcs_source": "pipeline"})
            session.rollback()
            ref = None
        if ref is not None:
            cands = [ref, *cands] if origin == "ref" else [*cands, ref]
    for n in cands:
        if n.id in used:
            continue
        claims = list(n.claims)
        if not fc.off_mode() and (fc.blocking_claims(claims) or not any(fc.is_fact(c.status) and c.is_key for c in claims)):
            continue
        st = Story(news_item_id=n.id, pillar=n.pillar or "P1", topic=n.title.replace("[DEMO] ", ""), mode="AUTOPILOT_PRIVATE",
                   autopilot_authorized=True, channel_id=ch.id, is_demo=n.is_demo)
        session.add(st)
        if refc.is_ref(n):
            session.flush()
            refc.attach_story(session, n, st)
        session.commit()
        audit(session, "autopilot", "story.created", "story", st.id, news=n.id, score=n.score)
        session.commit()
        if not wait:
            from .executor import submit_pipeline

            return {"ran": True, "story_id": st.id, "queued": submit_pipeline(st.id, "autopilot")}
        res = run_pipeline(st.id, providers)
        return {"ran": True, "story_id": st.id, **res}
    return {"ran": False, "reason": "Không có tin ≥ ngưỡng Autopilot đủ chứng cứ"}
