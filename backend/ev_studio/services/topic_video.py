"""Video từ CHỦ ĐỀ chủ kênh tự nhập (chủ kênh 30/11/2026 07:05: "Tôi sẽ nhập chủ đề, bạn tạo prompt để tôi dán lên web rồi nhập
kịch bản rồi bạn làm tiếp").

Luồng: chủ kênh nhập chủ đề (+ ghi chú / dữ kiện / link tuỳ chọn) ở trang Claude web hoặc gửi bot "/chude <chủ đề>"
→ app tạo "tin" giả cờ `chu_de_tu_nhap` + video (Autopilot riêng tư, chủ kênh đã cho phép) → chạy nền: tìm tư liệu web miễn phí
(Wikipedia / SearXNG / Brave nếu có, + tin đã quét gần giống) → gói nghiên cứu → soạn prompt Claude web → gửi trang web + Telegram
→ chủ kênh dán bài → app làm giọng đọc, hình ảnh, dựng, tải RIÊNG TƯ như mọi video.
Số liệu trong bài chỉ được lấy từ ghi chú của chủ kênh + tư liệu tìm được (luật kênh "không bịa số liệu").
"""
from __future__ import annotations

import hashlib
import logging
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Channel, NewsItem, Story, WebScriptRequest, now, uid
from ..security import audit

log = logging.getLogger(__name__)
FLAG = "chu_de_tu_nhap"
MAX_NOTES = 8000


def is_topic(news: NewsItem | None) -> bool:
    return bool(news is not None and FLAG in (news.flags or []))


def _links(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"https?://[^\s<>\"']+", text or "")))[:8]


def create(session: Session, topic: str, *, notes: str = "", pillar: str | None = None, web_research: bool = True,
           actor: str = "owner", via: str = "web", style: str | None = None) -> WebScriptRequest:
    """Tạo tin + video + yêu cầu Claude web (trạng thái "preparing"). Gọi prepare() ở nền để tìm tư liệu và soạn prompt."""
    from .ranker import classify_pillar

    topic = re.sub(r"\s+", " ", topic or "").strip()
    if len(topic) < 4:
        raise ValueError("Chủ đề quá ngắn")
    notes = (notes or "").strip()[:MAX_NOTES]
    if pillar not in ("P1", "P2", "P3"):
        pillar = classify_pillar(topic, notes)[0]
    s = get_settings()
    ch = session.scalar(select(Channel).where(Channel.selected.is_(True)))
    key = uid()
    n = NewsItem(title=topic[:500], url=f"chu-de://{key}", canonical_url=f"chu-de://{key}", publisher="Chủ kênh (chủ đề tự nhập)",
                 published_at=now(), raw_excerpt=notes, article_hash=hashlib.sha256(f"chu-de:{key}".encode()).hexdigest(),
                 flags=[FLAG] + (["web_research"] if web_research else [])
                 + ([f"style:{style}"] if style in ("stock", "hoat_hinh", "giai_thich") else []), pillar=pillar, score=100.0,
                 score_reasons=["Chủ đề chủ kênh tự nhập"], status="manual", supporting_sources=[], is_demo=s.is_demo)
    session.add(n)
    session.flush()
    guide = ("Chủ đề do CHỦ KÊNH TỰ CHỌN (không có bài báo gốc): viết bài LUẬN ĐIỂM CÁ NHÂN của kênh về chủ đề này. Chỉ dùng số "
             "liệu có trong ghi chú của chủ kênh hoặc TƯ LIỆU THAM KHẢO; không có số thì nói định tính, không đoán số.")
    st = Story(news_item_id=n.id, pillar=pillar, topic=topic[:500], core_question=topic if topic.endswith("?") else "",
               editorial_notes=(guide + (f"\nGhi chú của chủ kênh: {notes}" if notes else ""))[:MAX_NOTES + 400],
               mode="AUTOPILOT_PRIVATE", autopilot_authorized=True, channel_id=ch.id if ch else None, is_demo=s.is_demo)
    session.add(st)
    session.flush()
    req = WebScriptRequest(story_id=st.id, status="preparing", reason="topic", selected_at=now(), via=via)
    session.add(req)
    audit(session, actor, "topic.create", "story", st.id, topic=topic[:200], via=via, web_research=web_research)
    session.commit()
    return req


def _research(session: Session, n: NewsItem, notes: str) -> int:
    """Tìm tư liệu web miễn phí + tin đã quét gần giống → raw_excerpt + nguồn. Lỗi thì bỏ qua (vẫn viết từ ghi chú)."""
    from ..agents.ref_channels import _local_news
    from .research import PageFetcher, build_dossier, build_searchers, plan_queries

    docs = []
    try:
        fetcher = None if n.is_demo else PageFetcher()
        d = build_dossier(n.title, notes, plan_queries(n.title, notes), build_searchers(), fetcher, max_sources=5, max_chars=9000)
        docs = [{"url": x.url, "publisher": x.publisher or x.provider, "title": x.title, "text": "\n".join(x.passages)}
                for x in d.sources]
    except Exception as e:  # noqa: BLE001
        log.info("Tìm tư liệu cho chủ đề '%s' lỗi: %s", n.title, e)
    docs += [{"url": x.url, "publisher": x.publisher, "title": x.title, "text": x.raw_excerpt or ""}
             for x in _local_news(session, n.title, limit=3)]
    docs += [{"url": u, "publisher": "Link chủ kênh đưa", "title": u, "text": ""} for u in _links(notes)]
    docs = [x for x in docs if x["url"]]
    seen, srcs, texts = set(), [], []
    for x in docs:
        if x["url"] in seen:
            continue
        seen.add(x["url"])
        sid = f"s{len(srcs) + 1}"
        srcs.append({"source_id": sid, "url": x["url"], "publisher": (x["publisher"] or "")[:200], "trust_tier": 3,
                     "published_at": None, "text": (x["text"] or "")[:4000]})
        if (x["text"] or "").strip():
            texts.append(f"[{sid}] {x['title']} ({x['publisher']}): {x['text'][:3000]}")
    n.supporting_sources = srcs
    if texts:
        n.raw_excerpt = ((notes + "\n\n") if notes else "") + "TƯ LIỆU THAM KHẢO:\n" + "\n\n".join(texts)
        n.raw_excerpt = n.raw_excerpt[:16000]
    return len(texts)


def prepare(request_id: str, tg=None) -> dict:
    """Chạy nền: tìm tư liệu → nghiên cứu → soạn prompt Claude web (yêu cầu chuyển preparing → waiting) + báo Telegram."""
    from ..db import SessionLocal
    from ..providers import Providers
    from ..workers.jobs import run_pipeline
    from . import web_claude as wc

    with SessionLocal() as s:
        req = s.get(WebScriptRequest, request_id)
        if req is None or req.status not in ("preparing", "failed"):
            return {"ok": False}
        st = s.get(Story, req.story_id)
        n = st.news_item
        found = 0
        try:
            if "web_research" in (n.flags or []) and not n.supporting_sources:
                found = _research(s, n, n.raw_excerpt or "")
                s.commit()
            res = run_pipeline(st.id, Providers(telegram=tg), actor="chu-de", session=s, stop_at="SCRIPT_DRAFT")
            st = s.get(Story, req.story_id)
            if st.state != "SCRIPT_DRAFT":
                raise RuntimeError("; ".join(st.blockers or []) or st.last_error or res.get("error") or st.state)
            req = wc.request(s, st, tg=tg)
            s.commit()
            return {"ok": True, "request_id": req.id, "sources": found}
        except Exception as e:  # noqa: BLE001
            s.rollback()
            req = s.get(WebScriptRequest, request_id)
            req.status, req.error = "failed", f"Chưa soạn được prompt: {e}"[:1000]
            s.commit()
            log.warning("Chủ đề tự nhập: chưa soạn được prompt cho %s: %s", req.story_id, e, exc_info=e,
                        extra={"evcs_story_id": req.story_id})
            return {"ok": False, "error": str(e)}


def start(request_id: str, tg=None) -> str:
    from ..workers.executor import submit_callable

    return submit_callable(f"topic:{request_id}", lambda: prepare(request_id, tg=tg))


def source_text(news: NewsItem | None, limit: int = 9000) -> str:
    """Tư liệu của chủ đề tự nhập để đưa vào prompt Claude web (gói nghiên cứu không mang toàn văn nguồn)."""
    if not is_topic(news):
        return ""
    return (news.raw_excerpt or "")[:limit]
