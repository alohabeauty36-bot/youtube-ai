"""Dán bài luận có sẵn → video (chủ kênh 30/11/2026 16:58)."""
from datetime import timedelta

from fastapi.testclient import TestClient

from ev_studio.db import SessionLocal
from ev_studio.models import ScriptVersion, Story, now
from ev_studio.services import own_essay

PARA = ("Xe điện cũ đang là lựa chọn được nhiều gia đình cân nhắc vì giá mềm hơn xe mới khá nhiều. "
        "Theo trải nghiệm của mình, pin sau 5 năm thường còn khoảng 87% dung lượng nếu được sạc đúng cách. "
        "Điều quan trọng là kiểm tra lịch sử bảo dưỡng và tình trạng pin trước khi xuống tiền.")
ESSAY = "Tiêu đề: Có nên mua xe điện cũ năm 2027 không?\n\n" + "\n\n".join([PARA] * 22) + \
        "\n\nChuyện này cũng liên quan tới bầu cử năm sau.\n\nBạn sẽ chọn xe mới hay xe cũ? Hãy để lại bình luận."


def test_essay_becomes_video_without_ai_writing(seeded, monkeypatch):
    from ev_studio.providers import Providers
    from ev_studio.workers import executor
    from ev_studio.workers.jobs import run_pipeline

    from ev_studio.config import get_settings
    from ev_studio.services import content_rules, quality_gates

    personal = lambda: get_settings().model_copy(update={"review_rules": "kenh_ca_nhan"})  # noqa: E731 — luật kênh mặc định
    monkeypatch.setattr(content_rules, "get_settings", personal)
    monkeypatch.setattr(quality_gates, "get_settings", personal)
    started = []
    monkeypatch.setattr(executor, "submit_pipeline", lambda sid, actor="system", stop_at=None: started.append(sid) or "queued")
    c = TestClient(__import__("ev_studio.api.main", fromlist=["app"]).app)
    bad = c.post("/api/own-essay", json={"essay": "Ngắn quá. " * 20})
    assert bad.status_code == 400 and "quá ngắn" in bad.json()["detail"]
    assert c.post("/api/own-essay", json={"essay": ESSAY, "title": "Ngắn"}).status_code == 400  # tiêu đề < 10 ký tự
    r = c.post("/api/own-essay", json={"essay": ESSAY, "title": "Xe điện cũ: Mua hay chờ? Sự thật ít ai nói", "pillar": "P1"})
    assert r.status_code == 200, r.text
    d = r.json()
    sid = d["story_id"]
    try:
        assert d["ok"] and started == [sid] and d["title"] == "Xe điện cũ: Mua hay chờ? Sự thật ít ai nói"
        with SessionLocal() as s:
            st = s.get(Story, sid)
            sv = s.get(ScriptVersion, st.current_script_version_id)
            assert st.state == "SCRIPT_DRAFT" and st.script_approved_by and own_essay.is_essay(st.news_item)
            assert sv.created_by == "chu_kenh" and sv.qa_passed and sv.content["title_locked"]
            assert sv.content["selected_title_index"] == 0  # tiêu đề chủ kênh không bị đổi sang tít khác
            assert "87%" in sv.spoken_script  # số liệu của chủ kênh được giữ
            assert "bầu cử" not in sv.spoken_script and "Tiêu đề:" not in sv.spoken_script  # luật kênh vẫn áp dụng
        lst = c.get("/api/own-essay").json()
        assert any(x["story_id"] == sid for x in lst["recent"]) and lst["min_words"] == 1452
        res = run_pipeline(sid, Providers(), stop_at="TTS_DONE")
        assert res["state"] == "TTS_DONE", res  # độ dài giữ nguyên như bài (không ép khung 15–20 phút)
    finally:
        with SessionLocal() as s:
            s.execute(Story.__table__.update().where(Story.id == sid).values(created_at=now() - timedelta(days=3)))
            s.commit()


def test_estimate():
    e = own_essay.estimate("từ " * 1452)
    assert e["words"] == 1452 and not e["too_short"] and own_essay.estimate("từ " * 100)["too_short"]
