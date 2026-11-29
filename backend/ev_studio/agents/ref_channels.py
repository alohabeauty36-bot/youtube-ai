"""Kênh mẫu — học từ kênh nhiều view, làm video MỚI cho kênh mình.

Chủ kênh 29/11/2026: "màn hình nhập link kênh, đọc toàn bộ nội dung kênh đó rồi tự lấy nội dung để làm video đăng kênh.
Đảm bảo ngày 1 video tin hot, còn lại làm video theo kênh tôi đẩy lên."

1. ĐỌC (chỉ đọc, $0): mọi video công khai của kênh (tới `ref_videos_max`) — tiêu đề, mô tả, tag, thời lượng, lượt xem —
   và bình luận nổi bật của các video nhiều view nhất (services/youtube/channel_reader.py).
2. PHÂN TÍCH (Phòng Nghiên cứu, ~vài cent): vì sao kênh nhiều view; lập 10–15 CHỦ ĐỀ MỚI hợp với kênh mình, mỗi chủ đề một góc
   nhìn khác và trả lời câu hỏi khán giả còn bỏ ngỏ. Chủ đề trùng gần nguyên tiêu đề video mẫu bị loại.
3. NGHIÊN CỨU ĐỘC LẬP ($0): web (Wikipedia/SearXNG/Brave như Phòng Bài luận) + tin báo đã quét → hồ sơ tư liệu → một "tin" nội bộ
   (NewsItem cờ `kenh_mau`). Video KHÔNG chép lời, hình, thumbnail của kênh mẫu: YouTube coi đó là nội dung dùng lại (không cho
   kiếm tiền) và chủ kênh gốc có thể khiếu nại bản quyền. Ý tưởng/chủ đề thì không ai giữ bản quyền.
4. LỊCH: mỗi ngày `hot_news_per_day` video tin nóng (mặc định 1), các suất còn lại của chỉ tiêu làm theo kênh mẫu.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import timedelta
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from ..config import get_settings
from ..errors import BlockedByCredentials, GateBlocked
from ..models import Channel, Claim, NewsItem, RefChannel, RefTopic, RefVideo, Story, now

log = logging.getLogger(__name__)
FLAG = "kenh_mau"
SIMILAR_MAX = 0.6  # chủ đề giống tiêu đề video mẫu hơn mức này → loại (tránh làm lại y nguyên)
REFRESH_EVERY = timedelta(days=7)
MIN_OPEN_TOPICS = 3


# ------------------------------------------------------------------ 1. đọc kênh

def reader_for(db):
    from ..providers import youtube_mode
    from ..security import decrypt_str
    from ..services.youtube.channel_reader import DemoChannelReader, GoogleChannelReader
    from ..services.youtube.client import credentials_from_json

    if youtube_mode() == "demo":
        return DemoChannelReader()
    ch = db.scalar(select(Channel).where(Channel.selected.is_(True)))
    if ch is None or not ch.oauth_token_encrypted:
        raise BlockedByCredentials("Cần kết nối kênh YouTube của bạn trước (app dùng quyền đọc để đọc kênh mẫu): "
                                   "Thiết lập → Kết nối kênh YouTube.")
    return GoogleChannelReader(credentials_from_json(decrypt_str(ch.oauth_token_encrypted)))


def read_channel(db, rc: RefChannel, reader=None) -> dict:
    s = get_settings()
    reader = reader or reader_for(db)
    rc.status, rc.error = "reading", None
    db.commit()
    info = reader.resolve(rc.url)
    rc.youtube_channel_id, rc.title, rc.subscribers, rc.total_videos = info["id"], info["title"], info["subscribers"], info["video_count"]
    rc.is_demo = reader.is_demo
    vids = reader.videos(info["uploads"], limit=int(s.ref_videos_max)) if info.get("uploads") else []
    db.execute(delete(RefVideo).where(RefVideo.ref_channel_id == rc.id))
    top = sorted(vids, key=lambda v: -v["views"])[: int(s.ref_comment_videos)]
    comments = {}
    for v in top:
        try:
            comments[v["id"]] = reader.top_comments(v["id"], 20)
        except Exception as e:  # noqa: BLE001 — tắt bình luận / lỗi lẻ không làm hỏng cả lượt đọc
            log.info("Không đọc được bình luận %s: %s", v["id"], e)
    for v in vids:
        db.add(RefVideo(ref_channel_id=rc.id, youtube_video_id=v["id"], title=v["title"], description=v["description"],
                        tags=v["tags"][:20], published_at=v["published_at"], duration_seconds=v["duration"], views=v["views"],
                        likes=v["likes"], comments=v["comments"], top_comments=comments.get(v["id"], [])))
    rc.video_count, rc.last_read_at = len(vids), now()
    db.commit()
    return {"videos": len(vids), "with_comments": len(comments)}


# ------------------------------------------------------------------ 2. phân tích + lập chủ đề

class TopicOut(BaseModel):
    title: str = Field(..., max_length=200)
    angle: str = ""
    why: str = ""
    audience_questions: list[str] = Field(default_factory=list)
    research_queries: list[str] = Field(default_factory=list)
    ref_video_ids: list[str] = Field(default_factory=list)
    pillar: str = "P1"
    potential: int = Field(5, ge=1, le=10)


class AnalysisOut(BaseModel):
    summary: str
    why_it_works: list[str] = Field(default_factory=list)
    title_patterns: list[str] = Field(default_factory=list)
    best_length_minutes: float | None = None
    audience: str = ""
    topics: list[TopicOut] = Field(default_factory=list)


ANALYSIS_SYSTEM = """Bạn là trưởng nhóm nội dung của một kênh YouTube tiếng Việt. Bạn nhận dữ liệu CÔNG KHAI của một KÊNH MẪU
(kênh khác, nhiều lượt xem): tiêu đề, lượt xem, thời lượng, tag, bình luận nổi bật — và mô tả KÊNH CỦA CHỦ.

Nhiệm vụ:
1. Giải thích ngắn gọn vì sao kênh mẫu nhiều view: chủ đề nào ăn khách, kiểu tiêu đề, độ dài, khán giả là ai. Dẫn số liệu.
2. Lập 10–15 CHỦ ĐỀ VIDEO MỚI cho KÊNH CỦA CHỦ (video dài ≥ 10 phút, giọng đọc phân tích):
   - Lấy cảm hứng từ chủ đề ăn khách của kênh mẫu nhưng phải là GÓC NHÌN KHÁC, ĐÀO SÂU HƠN: số liệu cụ thể hơn, so sánh,
     hệ quả, trả lời đúng câu hỏi khán giả hỏi trong bình luận mà video mẫu chưa trả lời.
   - KHÔNG chép hay chỉ đổi vài chữ tiêu đề video mẫu. KHÔNG dựng lại cấu trúc/kịch bản video mẫu. Không bịa sự kiện, số liệu.
   - Phải hợp với KÊNH CỦA CHỦ; chủ đề lệch hẳn lĩnh vực kênh của chủ thì bỏ.
   - research_queries: 3–5 truy vấn tìm kiếm (tiếng Việt, có thể thêm 1 truy vấn tiếng Anh) để tự nghiên cứu từ nguồn gốc.
   - ref_video_ids: id các video mẫu đã gợi ý chủ đề này. pillar: P1 (trước khi mua) | P2 (mẹo dùng, tối ưu) | P3 (sạc, thị trường,
     chính sách) — nếu kênh của chủ không chia trụ cột thì dùng P1.
   - potential: 1–10, chủ đề này đáng làm đến đâu CHO KÊNH CỦA CHỦ (nhu cầu người xem, độ hợp kênh, làm được video dài
     có số liệu, còn mới). Chấm thật, không chấm đều tay.
Trả về DUY NHẤT JSON: {"summary","why_it_works":[],"title_patterns":[],"best_length_minutes","audience","topics":[{"title","angle",
"why","audience_questions":[],"research_queries":[],"ref_video_ids":[],"pillar","potential"}]}. Viết tiếng Việt."""


def _analysis_input(db, rc: RefChannel) -> str:
    s = get_settings()
    vids = list(db.scalars(select(RefVideo).where(RefVideo.ref_channel_id == rc.id)))
    top = sorted(vids, key=lambda v: -v.views)[:40]
    recent = sorted(vids, key=lambda v: v.published_at or now(), reverse=True)[:15]

    def row(v):
        return {"id": v.youtube_video_id, "title": v.title, "views": v.views,
                "minutes": round(v.duration_seconds / 60, 1) if v.duration_seconds else None,
                "published": v.published_at.date().isoformat() if v.published_at else None, "tags": (v.tags or [])[:6],
                "comments": (v.top_comments or [])[:6]}

    ours = [t for (t,) in db.execute(select(Story.topic).order_by(Story.created_at.desc()).limit(30))]
    return json.dumps({"kenh_mau": {"ten": rc.title, "nguoi_dang_ky": rc.subscribers, "so_video": rc.total_videos,
                                    "chu_kenh_muon_hoc": rc.note},
                       "video_nhieu_view_nhat": [row(v) for v in top], "video_moi_nhat": [row(v) for v in recent],
                       "kenh_cua_chu": s.channel_niche, "chu_de_kenh_chu_da_lam_gan_day": ours}, ensure_ascii=False, default=str)


def _demo_analysis(db, rc: RefChannel) -> dict:
    vids = sorted(db.scalars(select(RefVideo).where(RefVideo.ref_channel_id == rc.id)), key=lambda v: -v.views)
    angles = ["bảng chi phí 12 tháng của người dùng thật", "những điều kiện kèm theo ít ai đọc", "so với lựa chọn rẻ hơn 20%",
              "câu hỏi người xem hỏi nhiều nhất", "sai lầm khiến tốn tiền"]
    topics = []
    for i, v in enumerate(vids[:10]):
        core = v.title.replace("[DEMO] ", "").split(":")[0].split("?")[0]
        topics.append({"title": f"[DEMO] {core.strip()} — {angles[i % len(angles)]}", "angle": angles[i % len(angles)],
                       "why": f"Video mẫu {v.views:,} lượt xem", "audience_questions": (v.top_comments or [])[:3],
                       "research_queries": [core.strip()], "ref_video_ids": [v.youtube_video_id], "pillar": "P1",
                       "potential": 8 - i % 5})
    avg = sum(v.duration_seconds or 0 for v in vids) / max(1, len(vids)) / 60
    return {"summary": f"[DEMO] Kênh mẫu giả lập: {len(vids)} video, video nhiều view nhất {vids[0].views:,} lượt." if vids else "[DEMO]",
            "why_it_works": ["[DEMO] Tiêu đề là câu hỏi về chi phí thật", "[DEMO] Trả lời băn khoăn trước khi mua"],
            "title_patterns": ["Câu hỏi + con số", "So sánh A và B"], "best_length_minutes": round(avg, 1),
            "audience": "[DEMO] Người đang cân nhắc mua xe điện", "topics": topics}


def analyze(db, rc: RefChannel, brain=None) -> dict:
    from ..services.ranker import jaccard
    from ..workers.jobs import record_cost

    rc.status = "analyzing"
    db.commit()
    if rc.is_demo and brain is None:
        out = _demo_analysis(db, rc)
    else:
        from ..agents.writer import _schema, build_brain
        from .brain import Task

        brain = brain or build_brain()
        db.commit()
        out, usage = brain.ask(Task("nghien_cuu", ANALYSIS_SYSTEM, _analysis_input(db, rc), _schema(AnalysisOut), None,
                                    query=f"kênh mẫu {rc.title}", max_tokens=6000, use_cache=False))
        record_cost(db, None, "RefChannelAnalysis", usage if isinstance(usage, dict) else {}, False)
    titles = {v.youtube_video_id: (v.title, v.views) for v in db.scalars(select(RefVideo).where(RefVideo.ref_channel_id == rc.id))}
    existing = [t for (t,) in db.execute(select(RefTopic.title).where(RefTopic.ref_channel_id == rc.id))]
    added = dropped = 0
    for t in out.get("topics") or []:
        title = (t.get("title") or "").strip()
        if not title:
            continue
        if any(jaccard(title, vt) >= SIMILAR_MAX for vt, _ in titles.values()) or any(jaccard(title, e) >= 0.8 for e in existing):
            dropped += 1  # gần như chép tiêu đề video mẫu, hoặc trùng chủ đề đã có
            continue
        views = max([titles[i][1] for i in t.get("ref_video_ids") or [] if i in titles] or [0])
        db.add(RefTopic(ref_channel_id=rc.id, title=title[:300], angle=t.get("angle") or "", why=t.get("why") or "",
                        audience_questions=(t.get("audience_questions") or [])[:6], queries=(t.get("research_queries") or [])[:6],
                        ref_video_ids=(t.get("ref_video_ids") or [])[:6], ref_views=views,
                        potential=max(1, min(10, int(t.get("potential") or 5))),
                        pillar=t.get("pillar") if t.get("pillar") in ("P1", "P2", "P3") else "P1", is_demo=rc.is_demo))
        existing.append(title)
        added += 1
    rc.analysis = {k: out.get(k) for k in ("summary", "why_it_works", "title_patterns", "best_length_minutes", "audience")}
    rc.analysis["dropped_similar"] = dropped
    rc.analyzed_at, rc.status = now(), "ready"
    db.commit()
    rescore_all(db)
    return {"topics_added": added, "dropped_similar": dropped}


# ------------------------------------------------------------------ chấm điểm "đáng làm" — xếp chung mọi kênh mẫu

def _median(xs: list[int]) -> float:
    xs = sorted(x for x in xs if x)
    if not xs:
        return 0.0
    m = len(xs) // 2
    return float(xs[m]) if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def score_topic(t: RefTopic, vids: dict[str, RefVideo], median: float, others: int) -> tuple[float, list[str]]:
    """0–100. Lượt xem so với mức bình thường của CHÍNH kênh đó (để kênh nhỏ có video bùng nổ không thua kênh lớn), độ mới,
    câu hỏi khán giả, Phòng Nghiên cứu chấm độ hợp kênh, và cùng chủ đề xuất hiện ở kênh mẫu khác (nhu cầu đã được chứng minh)."""
    import math

    reasons = []
    refs = [vids[i] for i in t.ref_video_ids or [] if i in vids]
    best = max(refs, key=lambda v: v.views, default=None)
    outlier = (best.views / median) if best and median else 1.0
    s_out = 40 * min(1.0, math.log10(1 + outlier) / math.log10(11))
    if best:
        reasons.append(f"Video mẫu {best.views:,} lượt xem = {outlier:.1f}× mức thường của kênh")
    age = (now() - (best.published_at if best.published_at.tzinfo else best.published_at.replace(tzinfo=now().tzinfo))).days \
        if best and best.published_at else None
    rec = 1.0 if age is not None and age <= 90 else 0.5 if age is not None and age <= 365 else 0.2
    if age is not None:
        reasons.append(f"Đăng {age} ngày trước")
    pot = (t.potential or 5) / 10
    reasons.append(f"Độ hợp kênh {t.potential or 5}/10")
    q = len(t.audience_questions or [])
    if q:
        reasons.append(f"{q} câu hỏi khán giả còn bỏ ngỏ")
    bonus = min(20, 10 * others)
    if others:
        reasons.append(f"Chủ đề cũng hút view ở {others} kênh mẫu khác")
    return round(min(100.0, s_out + 30 * pot + 15 * rec + 15 * min(1.0, q / 3) + bonus), 1), reasons


def rescore_all(db) -> int:
    from ..services.ranker import jaccard

    chans = {rc.id: rc for rc in db.scalars(select(RefChannel).where(RefChannel.enabled.is_(True)))}
    topics = list(db.scalars(select(RefTopic).where(RefTopic.ref_channel_id.in_(list(chans) or [""]),
                                                    RefTopic.status.in_(["new", "ready", "failed"]))))
    by_ch: dict[str, dict[str, RefVideo]] = {}
    med: dict[str, float] = {}
    for cid in chans:
        vs = list(db.scalars(select(RefVideo).where(RefVideo.ref_channel_id == cid)))
        by_ch[cid] = {v.youtube_video_id: v for v in vs}
        med[cid] = _median([v.views for v in vs])
    for t in topics:
        others = len({o.ref_channel_id for o in topics if o.ref_channel_id != t.ref_channel_id and jaccard(o.title, t.title) >= 0.35})
        t.score, t.score_reasons = score_topic(t, by_ch.get(t.ref_channel_id, {}), med.get(t.ref_channel_id, 0), others)
    db.commit()
    return len(topics)


def best_topics(db, limit: int = 20) -> list[dict]:
    chans = {rc.id: rc for rc in db.scalars(select(RefChannel).where(RefChannel.enabled.is_(True)))}
    rows = db.scalars(select(RefTopic).where(RefTopic.ref_channel_id.in_(list(chans) or [""]), RefTopic.status.in_(["new", "ready"]))
                      .order_by(RefTopic.score.desc(), RefTopic.ref_views.desc()).limit(limit))
    return [{"id": t.id, "title": t.title, "angle": t.angle, "score": t.score, "reasons": t.score_reasons or [], "status": t.status,
             "pillar": t.pillar, "channel": chans[t.ref_channel_id].title, "channel_id": t.ref_channel_id} for t in rows]


def read_and_analyze(rc_id: str, reader=None, brain=None) -> dict:
    """Chạy nền khi chủ kênh thêm/đọc lại một kênh mẫu."""
    from ..db import SessionLocal

    with SessionLocal() as db:
        rc = db.get(RefChannel, rc_id)
        if rc is None:
            return {"ok": False}
        try:
            r1 = read_channel(db, rc, reader)
            r2 = analyze(db, rc, brain)
            return {"ok": True, **r1, **r2}
        except Exception as e:  # noqa: BLE001 — lỗi hiện trên màn hình Kênh mẫu
            db.rollback()
            rc = db.get(RefChannel, rc_id)
            rc.status, rc.error = "error", (str(e) if isinstance(e, (GateBlocked, BlockedByCredentials)) else f"{type(e).__name__}: {e}")[:1000]
            db.commit()
            log.warning("Kênh mẫu %s lỗi: %s", rc_id, e, extra={"evcs_source": "pipeline"})
            return {"ok": False, "error": rc.error}


# ------------------------------------------------------------------ 3. nghiên cứu độc lập → "tin" nội bộ

def _local_news(db, title: str, limit: int = 3) -> list[NewsItem]:
    from ..services.ranker import jaccard

    rows = db.scalars(select(NewsItem).where(NewsItem.fetched_at >= now() - timedelta(days=120),
                                             NewsItem.status.not_in(["blocked", "duplicate"])).order_by(NewsItem.fetched_at.desc()).limit(400))
    scored = [(jaccard(title, n.title + " " + (n.raw_excerpt or "")[:300]), n) for n in rows if FLAG not in (n.flags or [])]
    return [n for sc, n in sorted(scored, key=lambda x: -x[0]) if sc >= 0.12][:limit]


def prepare_topic(db, t: RefTopic, writer=None, searchers=None, fetcher=None) -> NewsItem | None:
    """Tự nghiên cứu chủ đề từ nguồn gốc → NewsItem (cờ kenh_mau, shortlist). Không có tư liệu → topic failed."""
    from ..services import fact_checker as fc
    from ..services.research import PageFetcher, build_dossier, build_searchers, plan_queries
    from ..workers.jobs import record_cost

    s = get_settings()
    rc = db.get(RefChannel, t.ref_channel_id)
    req = " ".join([t.angle, *t.audience_questions])
    queries = t.queries or plan_queries(t.title, req)
    searchers = searchers if searchers is not None else build_searchers()
    if fetcher is None and not t.is_demo:
        fetcher = PageFetcher()
    try:
        d = build_dossier(t.title, req, queries, searchers, fetcher, max_sources=6, max_chars=12_000)
        web = [{"url": x.url, "publisher": x.publisher or x.provider, "title": x.title, "text": "\n".join(x.passages)} for x in d.sources]
    except Exception as e:  # noqa: BLE001
        log.info("Nghiên cứu web lỗi cho chủ đề %s: %s", t.id, e)
        web = []
    local = [{"url": n.url, "publisher": n.publisher, "title": n.title, "text": n.raw_excerpt or ""} for n in _local_news(db, t.title)]
    docs = [x for x in web + local if x["url"] and len((x["text"] or "").split()) >= 20]
    if not docs:
        t.status = "failed"
        t.error = ("Không tìm được tư liệu để tự nghiên cứu. Thêm máy tìm kiếm (SearXNG/Brave) ở Thiết lập → Phòng Bài luận "
                   "để nghiên cứu web tốt hơn.")
        db.commit()
        return None
    combined = "\n\n".join(f"[{i + 1}] {x['title']}: {x['text']}" for i, x in enumerate(docs))[:12000]
    refs = {"s1": fc.SourceRef("s1", docs[0]["url"], docs[0]["publisher"] or "", 3, None, combined)}
    for i, x in enumerate(docs, start=2):
        refs[f"s{i}"] = fc.SourceRef(f"s{i}", x["url"], x["publisher"] or "", 3, None, x["text"][:4000])
    raw = []
    if writer is not None:
        db.commit()
        try:
            raw, usage = writer.extract_claims(t.title, combined[:6000])
            record_cost(db, None, "ClaimExtraction", usage, getattr(writer, "is_demo", False))
        except Exception as e:  # noqa: BLE001 — không tách được claim vẫn làm được ở chế độ off
            log.info("Không tách claim cho chủ đề %s: %s", t.id, e)
        for c in raw:
            c.setdefault("source_ids", ["s1"])
            c["source_url"] = next((refs[sid].url for sid in c["source_ids"] if sid in refs), None)
    if not raw:  # không tách được claim (chưa có Claude / AI lỗi): lấy câu có số liệu trong tư liệu, trích nguyên văn
        raw = fallback_claims(refs)
    checked = fc.check_claims(raw, refs)
    item = NewsItem(title=t.title, url=docs[0]["url"], canonical_url=f"{docs[0]['url']}#kenh-mau-{t.id[:8]}",
                    publisher=f"Tự nghiên cứu (chủ đề từ kênh mẫu {rc.title if rc else ''})"[:200], published_at=now(),
                    raw_excerpt=combined[:6000], article_hash=hashlib.sha256(f"kenh-mau:{t.id}".encode()).hexdigest(),
                    supporting_sources=[{**r.__dict__, "text": (r.text or "")[:4000]} for r in refs.values()],
                    flags=[FLAG], pillar=t.pillar, score=max(float(s.score_autopilot), 85.0),
                    score_reasons=[f"Chủ đề từ kênh mẫu: {t.why}"[:300]], status="shortlist", is_demo=t.is_demo)
    for c in checked:
        item.claims.append(Claim(claim_key=c["claim_key"], text=c["text"], claim_type=c.get("claim_type", "general"),
                                 subject=c.get("subject"), value=str(c["value"]) if c.get("value") is not None else None,
                                 unit=c.get("unit"), date_scope=c.get("date_scope"), source_url=c.get("source_url"),
                                 source_ids=c.get("source_ids", []), evidence_excerpt=c.get("evidence_excerpt"), status=c["status"],
                                 is_key=c.get("is_key", True), sensitive=c["sensitive"], volatile=c["volatile"],
                                 verification_reason=c.get("verification_reason")))
    db.add(item)
    db.flush()
    t.status, t.news_item_id, t.sources, t.error = "ready", item.id, len(docs), None
    db.commit()
    return item


def fallback_claims(refs: dict, limit: int = 8) -> list[dict]:
    """Câu dữ kiện lấy NGUYÊN VĂN từ từng nguồn (ưu tiên câu có con số), mỗi câu ghi rõ nguồn — không do AI viết nên không bịa."""
    import re

    out, seen = [], set()
    for sid, r in refs.items():
        if sid == "s1" or not r.text:
            continue
        sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", r.text) if 10 <= len(x.split()) <= 60]
        for x in sorted(sents, key=lambda z: -bool(re.search(r"\d", z)))[:3]:
            k = x.lower()[:80]
            if k in seen:
                continue
            seen.add(k)
            out.append({"claim_key": f"c{len(out) + 1}", "text": x, "claim_type": "general", "source_ids": [sid],
                        "source_url": r.url, "evidence_excerpt": x, "is_key": len(out) < 3})
            if len(out) >= limit:
                return out
    return out


# ------------------------------------------------------------------ 4. lịch: 1 tin nóng/ngày, còn lại theo kênh mẫu

def is_ref(n: NewsItem | None) -> bool:
    return bool(n and FLAG in (n.flags or []))


def has_open_topics(db) -> bool:
    ids = [i for (i,) in db.execute(select(RefChannel.id).where(RefChannel.enabled.is_(True)))]
    if not ids:
        return False
    return bool(db.scalar(select(func.count(RefTopic.id)).where(RefTopic.ref_channel_id.in_(ids),
                                                                RefTopic.status.in_(["new", "ready"]))))


def today_mix(db) -> dict:
    """Video mở hôm nay (còn chạy hoặc đã xong): bao nhiêu tin nóng, bao nhiêu theo kênh mẫu."""
    from .goals import _started, day_bounds, is_dead

    a, b = day_bounds()
    hot = ref = 0
    for st in _started(db, a, b):
        if is_dead(st):
            continue
        if is_ref(st.news_item):
            ref += 1
        else:
            hot += 1
    return {"hot": hot, "ref": ref}


def next_origin(db) -> str:
    """'hot' (tin nóng) hay 'ref' (kênh mẫu) cho video kế tiếp."""
    if not has_open_topics(db):
        return "hot"
    return "hot" if today_mix(db)["hot"] < int(get_settings().hot_news_per_day) else "ref"


def ref_candidate(db, writer=None, max_prepare: int = 2) -> NewsItem | None:
    """Tin nội bộ sẵn sàng từ kênh mẫu (chủ đề nhiều view nhất trước); chưa có thì tự nghiên cứu chủ đề kế tiếp."""
    ids = [i for (i,) in db.execute(select(RefChannel.id).where(RefChannel.enabled.is_(True)))]
    if not ids:
        return None
    used = {x for (x,) in db.execute(select(Story.news_item_id).where(Story.news_item_id.is_not(None)))}
    for t in db.scalars(select(RefTopic).where(RefTopic.ref_channel_id.in_(ids), RefTopic.status == "ready")
                        .order_by(RefTopic.score.desc(), RefTopic.ref_views.desc())):
        n = db.get(NewsItem, t.news_item_id) if t.news_item_id else None
        if n is not None and n.id not in used:
            return n
        t.status = "used" if n is not None else "new"
    for t in list(db.scalars(select(RefTopic).where(RefTopic.ref_channel_id.in_(ids), RefTopic.status == "new")
                             .order_by(RefTopic.score.desc(), RefTopic.ref_views.desc()).limit(max_prepare))):
        n = prepare_topic(db, t, writer)
        if n is not None:
            return n
    return None


def attach_story(db, n: NewsItem, st: Story) -> None:
    """Story làm từ chủ đề kênh mẫu: ghi chú biên tập (góc nhìn, câu hỏi khán giả, luật không chép)."""
    t = db.scalar(select(RefTopic).where(RefTopic.news_item_id == n.id))
    if t is None:
        return
    rc = db.get(RefChannel, t.ref_channel_id)
    qs = "; ".join(t.audience_questions[:5])
    note = (f"Chủ đề lấy cảm hứng từ kênh mẫu \"{rc.title if rc else ''}\" (video mẫu nhiều lượt xem). Góc nhìn của mình: {t.angle}. "
            + (f"Trả lời rõ các câu hỏi khán giả: {qs}. " if qs else "")
            + "KHÔNG nhắc tới, không chép lời hay cấu trúc video của kênh mẫu; chỉ dùng tư liệu trong hồ sơ nghiên cứu, ghi nguồn.")
    st.editorial_notes = "\n".join(x for x in [st.editorial_notes or "", note] if x)
    t.status, t.story_id = "used", st.id


def refresh_due(db, reader=None, brain=None) -> list[dict]:
    """Lịch hằng ngày: kênh mẫu đọc lại mỗi 7 ngày, hoặc khi còn ít chủ đề chưa làm."""
    out = []
    for rc in list(db.scalars(select(RefChannel).where(RefChannel.enabled.is_(True)))):
        open_n = int(db.scalar(select(func.count(RefTopic.id)).where(RefTopic.ref_channel_id == rc.id,
                                                                    RefTopic.status.in_(["new", "ready"]))) or 0)
        last = rc.last_read_at
        stale = last is None or now() - (last if last.tzinfo else last.replace(tzinfo=now().tzinfo)) > REFRESH_EVERY
        if stale or open_n < MIN_OPEN_TOPICS:
            out.append({"id": rc.id, **read_and_analyze(rc.id, reader, brain)})
    return out


def serialize(db, rc: RefChannel, with_topics: bool = True) -> dict:
    d: dict[str, Any] = {k: getattr(rc, k) for k in ("id", "url", "youtube_channel_id", "title", "note", "enabled", "status", "error",
                                                    "subscribers", "video_count", "total_videos", "last_read_at", "analyzed_at",
                                                    "analysis", "is_demo", "created_at")}
    vids = sorted(db.scalars(select(RefVideo).where(RefVideo.ref_channel_id == rc.id)), key=lambda v: -v.views)
    d["top_videos"] = [{"id": v.youtube_video_id, "title": v.title, "views": v.views,
                        "minutes": round(v.duration_seconds / 60, 1) if v.duration_seconds else None} for v in vids[:10]]
    d["total_views_read"] = sum(v.views for v in vids)
    if with_topics:
        d["topics"] = [{k: getattr(t, k) for k in ("id", "title", "angle", "why", "audience_questions", "ref_views", "pillar", "status",
                                                   "story_id", "sources", "error", "created_at", "score", "score_reasons", "potential")}
                       for t in db.scalars(select(RefTopic).where(RefTopic.ref_channel_id == rc.id)
                                           .order_by(RefTopic.score.desc(), RefTopic.ref_views.desc()))]
    return d
