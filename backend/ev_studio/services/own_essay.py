"""Bài luận có sẵn → video (chủ kênh 30/11/2026 16:58: "Tạo cho tôi một màn hình mà tôi nhập sẵn bài luận vào cho bạn. dựa vào
bài luận đó bạn làm luôn video cho tôi").

Chủ kênh dán bài luận (chữ thường, hoặc JSON kịch bản) + tiêu đề / chủ đề tuỳ chọn ở trang "📝 Dán bài luận → video".
App không gọi AI để viết: tạo "tin" cờ `bai_luan_co_san` (kèm cờ chủ đề tự nhập), gói nghiên cứu cơ bản, lưu bài làm kịch bản
(làm sạch cho giọng đọc, luật kênh cá nhân — trừ quy tắc số liệu vì chủ kênh là nguồn), coi như đã duyệt, rồi chạy tiếp:
giọng đọc → hình ảnh → dựng → thumbnail/SEO → tải RIÊNG TƯ. Độ dài giữ nguyên như bài, chỉ cần không dưới 10 phút; bài ngắn
hơn thì app soạn prompt Claude web "viết thêm" để chủ kênh dán bản dài hơn.
"""
from __future__ import annotations

import hashlib
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import MIN_VIDEO_SECONDS, get_settings
from ..models import Channel, NewsItem, ResearchPack, Story, now, uid
from ..security import audit
from ..state_machine import StoryState as S

FLAG = "bai_luan_co_san"
WORDS_PER_SECOND = 2.42
MIN_WORDS = 300


def is_essay(news: NewsItem | None) -> bool:
    return bool(news is not None and FLAG in (news.flags or []))


def estimate(text: str) -> dict:
    words = len((text or "").split())
    sec = words / WORDS_PER_SECOND
    return {"words": words, "seconds": round(sec), "min_words": int(MIN_VIDEO_SECONDS * WORDS_PER_SECOND),
            "too_short": sec < MIN_VIDEO_SECONDS}


class EssayError(ValueError):
    pass


def _topic_from(text: str, title: str) -> str:
    if title:
        return title
    first = re.split(r"(?<=[.!?…])\s+", (text or "").strip())[0]
    return re.sub(r"\s+", " ", first)[:120].rstrip(" .,;:") or "Bài luận của kênh"


def create(session: Session, essay: str, *, title: str = "", topic: str = "", pillar: str | None = None,
           actor: str = "owner", resume: bool = True, style: str | None = None) -> dict:
    """Tạo video từ bài luận có sẵn và chạy tiếp ở nền. Trả {story_id, words, title, …}."""
    from ..workers.jobs import save_script_version
    from ..workers.orchestrator import transition
    from . import topic_video
    from .ranker import classify_pillar
    from .web_claude import extract_json, normalize

    essay = (essay or "").strip()
    title = re.sub(r"\s+", " ", title or "").strip()
    if title and not 10 <= len(title) <= 100:
        raise EssayError("Tiêu đề cần 10–100 ký tự (hoặc để trống cho app tự đặt)")
    data = extract_json(essay)
    body = str(data.get("spoken_script")) if data else essay
    if len(body.split()) < MIN_WORDS:
        raise EssayError(f"Bài quá ngắn ({len(body.split())} từ) — video cần ít nhất ~{estimate('')['min_words']} từ (10 phút).")
    topic = re.sub(r"\s+", " ", topic or "").strip() or _topic_from(body, title)
    if pillar not in ("P1", "P2", "P3"):
        pillar = classify_pillar(topic, body[:3000])[0]
    s = get_settings()
    ch = session.scalar(select(Channel).where(Channel.selected.is_(True)))
    key = uid()
    n = NewsItem(title=topic[:500], url=f"bai-luan://{key}", canonical_url=f"bai-luan://{key}", publisher="Chủ kênh (bài luận có sẵn)",
                 published_at=now(), raw_excerpt="", article_hash=hashlib.sha256(f"bai-luan:{key}".encode()).hexdigest(),
                 flags=[FLAG, topic_video.FLAG] + ([f"style:{style}"] if style in ("stock", "hoat_hinh", "giai_thich") else []), pillar=pillar, score=100.0, score_reasons=["Bài luận chủ kênh tự viết"],
                 status="manual", supporting_sources=[], is_demo=s.is_demo)
    session.add(n)
    session.flush()
    st = Story(news_item_id=n.id, pillar=pillar, topic=topic[:500], core_question=topic,
               editorial_notes="Bài luận chủ kênh tự viết — giữ nguyên nội dung.", mode="AUTOPILOT_PRIVATE",
               autopilot_authorized=True, channel_id=ch.id if ch else None, is_demo=s.is_demo)
    session.add(st)
    session.flush()
    for dst in (S.RESEARCHING, S.FACT_CHECK_PENDING, S.SCRIPT_DRAFT):
        transition(session, st, dst, actor, "Bài luận có sẵn của chủ kênh")
    st.freshness_checked_at = now()
    session.add(ResearchPack(story_id=st.id, version=1, model="bai-luan-co-san", is_demo=False, content={
        "editorial_angle": topic, "why_now": "", "what_changed": "", "counterarguments": [], "risk_notes": [], "source_ids": [],
        "recommended_pillar": pillar, "hook_options": [], "video_unique_value": "Bài luận của chủ kênh", "core_question": topic,
        "blocking_issues": [], "topic": topic, "pillar": pillar,
        "news": {"title": topic, "url": n.url, "publisher": n.publisher, "published_at": None, "effective_from": None,
                 "effective_to": None}, "sources": [], "claims": [], "claims_to_avoid": []}))
    session.flush()
    out = normalize(data, essay, st)
    if title:
        rest = [t for t in out["title_options"] if t["title"] != title][:2]
        out["title_options"] = [{"title": title, "strategy": "chu_kenh"}] + rest
        out["selected_title_index"], out["title_locked"] = 0, True
    from ..errors import GateBlocked

    try:
        res = save_script_version(session, st, out, created_by="chu_kenh", model="bai-luan-co-san", is_demo=False,
                                  change_note="Bài luận có sẵn của chủ kênh")
    except GateBlocked:  # chỉ xảy ra khi tắt "Bỏ qua mọi kiểm tra": kịch bản đã lưu, video dừng chờ chủ kênh xem
        res = {}
    st = session.get(Story, st.id)
    st.script_approved_by = actor
    audit(session, actor, "essay.create", "story", st.id, words=res.get("words"), title=title[:100])
    session.commit()
    if resume:
        from ..workers.executor import submit_pipeline

        submit_pipeline(st.id, actor=actor)
    from ..models import ScriptVersion

    sv = session.get(ScriptVersion, st.current_script_version_id)
    est = estimate(sv.spoken_script)
    return {"ok": True, "story_id": st.id, "topic": topic, "pillar": pillar, "words": est["words"],
            "estimated_seconds": est["seconds"], "too_short": est["too_short"],
            "title": sv.content["title_options"][sv.content.get("selected_title_index", 0)]["title"],
            "removed_sentences": len((sv.content.get("content_rules") or {}).get("removed", [])), "qa_passed": sv.qa_passed}


def recent(session: Session, limit: int = 20) -> list[dict]:
    rows = session.execute(select(Story, NewsItem).join(NewsItem, NewsItem.id == Story.news_item_id)
                           .order_by(Story.created_at.desc()).limit(200)).all()
    out = []
    for st, n in rows:
        if not is_essay(n):
            continue
        out.append({"story_id": st.id, "topic": st.topic, "state": st.state, "created_at": st.created_at, "blockers": st.blockers,
                    "pillar": st.pillar})
        if len(out) >= limit:
            break
    return out
