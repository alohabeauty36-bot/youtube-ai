"""Viết kịch bản bằng Claude trên web (chủ kênh dán tay qua trang app / Telegram) — 30/11/2026."""
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from ev_studio.db import SessionLocal
from ev_studio.models import NewsItem, ScriptVersion, Story, WebScriptRequest, now
from ev_studio.providers import Providers
from ev_studio.services import web_claude as wc
from ev_studio.services.claude_writer import DemoWriter
from ev_studio.services.telegram.bot import DemoTelegramClient

SCRIPT = " ".join(["Trạm sạc công cộng đang quá tải vào giờ cao điểm, và người dùng phải xếp hàng chờ khá lâu."] * 40)


class _St:
    topic, pillar, core_question, is_demo, id = "VinFast miễn phí sạc", "P3", "Ai được lợi?", False, "x" * 36


def test_on_respects_setting_and_demo():
    from ev_studio.config import get_settings

    s = get_settings()
    assert wc.on(settings=s.model_copy(update={"script_writer": "claude_web", "app_mode": "demo"})) is False  # DEMO: bộ viết DEMO
    prod = s.model_copy(update={"script_writer": "claude_web", "app_mode": "production"})
    assert wc.on(settings=prod) is True
    assert wc.on(settings=s.model_copy(update={"script_writer": "api", "app_mode": "production"})) is False


def test_parse_json_in_fence_with_prose_and_fills_missing_fields():
    ans = {"title_options": [{"title": "VinFast miễn phí sạc: Ai thực sự được lợi?", "strategy": "question"}],
           "selected_title_index": 0, "spoken_script": SCRIPT}
    text = "Đây là kịch bản của bạn:\n```json\n" + json.dumps(ans, ensure_ascii=False) + "\n```\nChúc kênh thành công!"
    out = wc.parse_answer(text, _St())
    assert len(out["title_options"]) == 3 and out["title_options"][0]["title"].startswith("VinFast")
    assert out["pillar"] == "P3" and out["spoken_script"].rstrip().endswith(out["closing_teaser"])
    # Telegram chia tin giữa chuỗi JSON → có xuống dòng trong chuỗi: vẫn đọc được
    raw = json.dumps(ans, ensure_ascii=False)
    cut = raw.index("người dùng")
    assert wc.extract_json(raw[:cut] + "\n" + raw[cut:]) is not None


def test_parse_plain_essay_and_errors():
    text = "# Kịch bản\nTiêu đề 1: Sạc miễn phí có bẫy?\n**Tiêu đề 2:** Ai thắng trong cuộc chiến trạm sạc\n\n" + SCRIPT
    out = wc.parse_answer(text, _St())
    assert out["title_options"][0]["title"] == "Sạc miễn phí có bẫy?" and "Ai thắng" in out["title_options"][1]["title"]
    assert "Tiêu đề" not in out["spoken_script"] and "#" not in out["spoken_script"]
    with pytest.raises(wc.AnswerError, match="chưa đủ"):
        wc.parse_answer('```json\n{"title_options": [], "spoken_script": "' + SCRIPT[:500], _St())
    with pytest.raises(wc.AnswerError, match="quá ngắn"):
        wc.parse_answer("Một câu thôi.", _St())


@pytest.fixture()
def web_story(seeded, monkeypatch):
    monkeypatch.setattr(wc, "on", lambda story=None, settings=None: True)
    with SessionLocal() as s:
        n = clone_news(s, "claude-web")
        st = Story(news_item_id=n.id, pillar=n.pillar or "P1", topic=n.title.replace("[DEMO] ", ""), mode="AUTOPILOT_PRIVATE",
                   autopilot_authorized=True, is_demo=True)
        s.add(st)
        s.commit()
        sid = st.id
    yield sid
    with SessionLocal() as s:  # không tính vào hạn mức video/ngày của các test Autopilot khác
        s.execute(Story.__table__.update().where(Story.id == sid).values(created_at=now() - timedelta(days=3)))
        s.commit()


def test_pipeline_waits_for_web_answer_then_continues(web_story, tmp_path):
    from ev_studio.workers.jobs import run_pipeline, script_ctx

    tg = DemoTelegramClient(outbox=tmp_path / "out.jsonl")
    res = run_pipeline(web_story, Providers(telegram=tg))
    assert res["state"] == "SCRIPT_DRAFT" and "Claude web" in res["waiting_for"]
    with SessionLocal() as s:
        req = s.scalar(select(WebScriptRequest).where(WebScriptRequest.story_id == web_story))
        st = s.get(Story, web_story)
        prompt = wc.prompt_text(req)
        assert req.status == "waiting" and st.current_script_version_id is None
        assert "===== HƯỚNG DẪN =====" in prompt and "RESEARCH_PACK" in prompt and "```json" in prompt and "GIẬT TÍT" in prompt
        assert any(b.startswith(wc.WAIT_NOTE) for b in st.blockers)
        from ev_studio.api.main import ser_story

        assert ser_story(st)["next_steps"][0]["action"] == "claude_web"
        # chạy lại không tạo yêu cầu thứ hai
        assert run_pipeline(web_story, Providers(telegram=tg))["waiting_for"]
        assert s.scalar(select(WebScriptRequest).where(WebScriptRequest.story_id == web_story, WebScriptRequest.id != req.id)) is None
        out, _ = DemoWriter().write_script(script_ctx(s, st))
        rid = req.id
    answer = "Kịch bản:\n```json\n" + json.dumps(out, ensure_ascii=False, indent=1) + "\n```"
    # Telegram: bài dài bị chia 3 tin → app ghép, JSON đủ thì tự nhận
    chunks = [answer[i:i + len(answer) // 3 + 1] for i in range(0, len(answer), len(answer) // 3 + 1)]
    chat = {"id": "DEMO_CHAT"}
    with SessionLocal() as s:
        r1 = wc.handle_message(s, {"chat": chat, "text": chunks[0], "message_id": 1}, tg, resume=False)
        assert r1.get("buffered") == 1
        for i, c in enumerate(chunks[1:]):
            last = wc.handle_message(s, {"chat": chat, "text": c, "message_id": 2 + i}, tg, resume=False)
        assert last["ok"] and last["words"] > 100
        req = s.get(WebScriptRequest, rid)
        st = s.get(Story, web_story)
        sv = s.get(ScriptVersion, st.current_script_version_id)
        assert req.status == "done" and req.via == "telegram" and sv.created_by == "claude_web"
        assert st.script_approved_by == "telegram:DEMO_CHAT" and not any(b.startswith(wc.WAIT_NOTE) for b in st.blockers or [])
        # tin nhắn sau đó: không còn video chờ
        assert wc.handle_message(s, {"chat": chat, "text": "abc"}, tg, resume=False)["error"] == "no_request"
    texts = [json.loads(x)["text"] for x in (tmp_path / "out.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(t.startswith("📥 Đang nhận bài") for t in texts) and any(t.startswith("✅ Đã nhận bài") for t in texts)
    res = run_pipeline(web_story, Providers(telegram=tg), stop_at="TTS_DONE")
    assert res["state"] == "TTS_DONE", res


def test_web_answer_api_and_unknown_chat_ignored(web_story, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ev_studio.api.main import app
    from ev_studio.workers import executor
    from ev_studio.workers.jobs import run_pipeline

    started = []
    monkeypatch.setattr(executor, "submit_pipeline", lambda sid, actor="system", stop_at=None: started.append(sid) or "queued")
    run_pipeline(web_story, Providers(telegram=DemoTelegramClient(outbox=tmp_path / "o.jsonl")))
    with SessionLocal() as s:
        rid = wc.pending(s, s.get(Story, web_story)).id
        assert wc.handle_message(s, {"chat": {"id": "999"}, "text": "hi"}, DemoTelegramClient(outbox=tmp_path / "o.jsonl"))["ignored"]
    c = TestClient(app)
    lst = c.get("/api/claude-web").json()
    assert any(r["id"] == rid and r["prompt"] for r in lst["waiting"])
    bad = c.post(f"/api/claude-web/{rid}/answer", json={"text": "ngắn quá"})
    assert bad.status_code == 400 and "quá ngắn" in bad.json()["detail"]
    ok = c.post(f"/api/claude-web/{rid}/answer", json={"text": "Tiêu đề: Sạc miễn phí có bẫy?\n\n" + SCRIPT})
    assert ok.status_code == 200 and ok.json()["ok"]
    assert c.post(f"/api/claude-web/{rid}/answer", json={"text": SCRIPT}).status_code == 400  # đã nhận rồi
    assert started == [web_story]  # làm video tiếp ngay sau khi nhận bài


def clone_news(s, suffix: str):
    """Bản sao tin DEMO (không dùng tin gốc — các test Autopilot khác còn cần tin chưa có video)."""
    from ev_studio.models import Claim, NewsItem as _N

    src = s.scalar(select(_N).where(_N.is_demo.is_(True), _N.status == "shortlist").order_by(_N.score.desc()))
    n = _N(**{c.name: getattr(src, c.name) for c in _N.__table__.columns if c.name != "id"})
    n.canonical_url, n.article_hash, n.status = src.canonical_url + "?" + suffix, suffix + "-" + src.article_hash, "dismissed"
    s.add(n)
    s.flush()
    for c in src.claims:
        s.add(Claim(**{k.name: getattr(c, k.name) for k in Claim.__table__.columns if k.name not in ("id", "news_item_id")},
                    news_item_id=n.id))
    s.flush()
    return n


def _age(story_ids):
    with SessionLocal() as s:  # không tính vào hạn mức video/ngày của các test Autopilot khác
        s.execute(Story.__table__.update().where(Story.id.in_(story_ids)).values(created_at=now() - timedelta(days=3)))
        s.execute(WebScriptRequest.__table__.update().where(WebScriptRequest.story_id.in_(story_ids),
                                                            WebScriptRequest.status == "waiting").values(status="cancelled"))
        s.commit()


def test_own_topic_to_prompt_to_video(seeded, monkeypatch, tmp_path):
    """Chủ kênh nhập chủ đề → app tìm tư liệu + soạn prompt → dán bài → làm video tiếp (07:05 30/11/2026)."""
    from fastapi.testclient import TestClient

    from ev_studio.api.main import app
    from ev_studio.services import topic_video
    from ev_studio.workers import executor
    from ev_studio.workers.jobs import run_pipeline

    monkeypatch.setattr(wc, "on", lambda story=None, settings=None: True)
    monkeypatch.setattr(topic_video, "start", lambda rid, tg=None: topic_video.prepare(rid, tg=tg) and "done")
    monkeypatch.setattr(executor, "submit_pipeline", lambda sid, actor="system", stop_at=None: "queued")
    c = TestClient(app)
    r = c.post("/api/claude-web/topic", json={"topic": "Có nên mua xe điện cũ năm 2027?", "pillar": "P1",
                                               "notes": "Pin xe cũ còn khoảng 85% dung lượng sau 5 năm. https://example.com/bai-pin"})
    assert r.status_code == 200, r.text
    rid, sid = r.json()["id"], r.json()["story_id"]
    try:
        lst = c.get("/api/claude-web").json()
        w = next(x for x in lst["waiting"] if x["id"] == rid)
        assert w["own_topic"] and "Có nên mua xe điện cũ" in w["prompt"] and "TƯ LIỆU THAM KHẢO" in w["prompt"]
        assert "85%" in w["prompt"] and "LUẬN ĐIỂM CÁ NHÂN" in w["prompt"]
        with SessionLocal() as s:
            st = s.get(Story, sid)
            assert st.mode == "AUTOPILOT_PRIVATE" and st.pillar == "P1" and topic_video.is_topic(st.news_item)
            assert st.news_item.status == "manual" and any(x["url"] == "https://example.com/bai-pin" for x in st.news_item.supporting_sources)
        out = {"title_options": [{"title": "Xe điện cũ năm 2027: Có nên mua?", "strategy": "question"}],
               "spoken_script": "\n\n".join([SCRIPT] * 4), "selected_title_index": 0}
        ok = c.post(f"/api/claude-web/{rid}/answer", json={"text": "```json\n" + json.dumps(out, ensure_ascii=False) + "\n```"})
        assert ok.status_code == 200 and ok.json()["ok"], ok.text
        # bài quá dài so với khung thời lượng (test: 120–200 giây) → app đọc thử rồi soạn prompt "viết ngắn hơn", chờ dán lại
        res = run_pipeline(sid, Providers(telegram=DemoTelegramClient(outbox=tmp_path / "t.jsonl")), stop_at="TTS_DONE")
        assert res["state"] == "SCRIPT_DRAFT" and "viết lại" in res["waiting_for"], res
        with SessionLocal() as s:
            again = s.get(WebScriptRequest, res["web_request_id"])
            assert again.reason == "duration" and again.actual_audio_seconds > 200 and "LẦN VIẾT LẠI" in wc.prompt_text(again)
            assert "DÀI hơn" in wc.prompt_text(again)
            from ev_studio.api.main import story_detail

            d = story_detail(s, s.get(Story, sid))
            assert d["web_request"]["id"] == again.id and "cần viết lại vì bản v1" in d["web_request"]["why"]
            assert "DÀI hơn khung" in d["web_request"]["why"] and d["web_request"]["prompt"]
            assert any("cần viết lại vì" in b for b in d["blockers"])
        # Telegram: /chude tạo chủ đề, bot gửi lại prompt
        tg = DemoTelegramClient(outbox=tmp_path / "tg.jsonl")
        with SessionLocal() as s:
            bad = wc.handle_message(s, {"chat": {"id": "DEMO_CHAT"}, "text": "/chude"}, tg)
            assert not bad["ok"]
            got = wc.handle_message(s, {"chat": {"id": "DEMO_CHAT"}, "text": "/chude Xe điện mini có hợp đô thị? | đi ngắn"}, tg)
            req2 = s.get(WebScriptRequest, got["request_id"])
            assert req2.status == "waiting" and req2.via == "telegram"
            sid2 = req2.story_id
        c.post(f"/api/claude-web/{got['request_id']}/cancel")
        with SessionLocal() as s:
            assert s.get(Story, sid2).state == "REJECTED"
        texts = (tmp_path / "tg.jsonl").read_text(encoding="utf-8")
        assert "Đang tìm tư liệu" in texts
    finally:
        _age([sid] + ([sid2] if "sid2" in locals() else []))
