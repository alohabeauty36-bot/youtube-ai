"""Kênh mẫu: đọc kênh nhiều view → chủ đề MỚI (không chép) → tự nghiên cứu → 1 tin nóng/ngày, còn lại theo kênh mẫu."""
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from ev_studio.db import SessionLocal
from ev_studio.models import NewsItem, RefChannel, RefTopic, RefVideo, Story
from ev_studio.services.research.web import SearchHit
from ev_studio.services.youtube.channel_reader import DemoChannelReader, GoogleChannelReader, iso_duration, parse_channel_url

TEXT = ("Theo số liệu công bố, chi phí điện cho một xe điện cỡ nhỏ đi 1.000 km mỗi tháng vào khoảng vài trăm nghìn đồng, "
        "thấp hơn đáng kể so với xe xăng cùng cỡ. Chi phí bảo dưỡng định kỳ cũng thấp hơn do ít chi tiết chuyển động. ") * 3


class Searcher:
    name = "fake"

    def __init__(self, hits=True):
        self.hits = hits

    def search(self, q, k=5):
        return [SearchHit(title="Chi phí nuôi xe điện", url="https://example.vn/chi-phi", publisher="example.vn", provider="fake",
                          text=TEXT)] if self.hits else []


@pytest.fixture()
def clean_ref(db_ready):
    def wipe():
        with SessionLocal() as s:
            for m in (RefVideo, RefTopic, RefChannel):
                s.execute(delete(m))
            s.commit()

    wipe()
    yield
    wipe()


def test_parse_channel_links():
    assert parse_channel_url("https://www.youtube.com/@VuaTin365") == ("handle", "@VuaTin365")
    assert parse_channel_url("youtube.com/channel/UC6-0esZ-9mdYTUXshi3iU_g") == ("id", "UC6-0esZ-9mdYTUXshi3iU_g")
    assert parse_channel_url("https://youtu.be/abc123") == ("video", "abc123")
    assert parse_channel_url("https://m.youtube.com/watch?v=xyz") == ("video", "xyz")
    assert parse_channel_url("https://www.youtube.com/c/TenKenh") == ("custom", "TenKenh")
    assert iso_duration("PT11M5S") == 665 and iso_duration("PT1H2M") == 3720
    from ev_studio.errors import GateBlocked

    with pytest.raises(GateBlocked):
        parse_channel_url("https://facebook.com/abc")


def test_google_reader_reads_all_pages():
    class R:
        def __init__(self, v):
            self.v = v

        def execute(self):
            return self.v

    pages = {None: {"items": [{"contentDetails": {"videoId": f"v{i}"}} for i in range(50)], "nextPageToken": "p2"},
             "p2": {"items": [{"contentDetails": {"videoId": f"v{i}"}} for i in range(50, 70)]}}
    yt = SimpleNamespace(
        channels=lambda: SimpleNamespace(list=lambda **kw: R({"items": [{"id": "UCx", "snippet": {"title": "Kênh X"},
                                                                         "statistics": {"subscriberCount": "5000", "videoCount": "70"},
                                                                         "contentDetails": {"relatedPlaylists": {"uploads": "UUx"}}}]})),
        playlistItems=lambda: SimpleNamespace(list=lambda **kw: R(pages[kw.get("pageToken")])),
        videos=lambda: SimpleNamespace(list=lambda **kw: R({"items": [
            {"id": i, "snippet": {"title": f"T {i}", "publishedAt": "2026-10-01T00:00:00Z"}, "statistics": {"viewCount": "100"},
             "contentDetails": {"duration": "PT10M"}} for i in kw["id"].split(",")]})),
        commentThreads=lambda: SimpleNamespace(list=lambda **kw: R({"items": [
            {"snippet": {"topLevelComment": {"snippet": {"textDisplay": "Hay quá, còn pin thì sao?"}}}}]})))
    r = GoogleChannelReader(service=yt)
    info = r.resolve("https://www.youtube.com/@kenhx")
    assert info["id"] == "UCx" and info["subscribers"] == 5000
    vids = r.videos(info["uploads"], limit=300)
    assert len(vids) == 70 and vids[0]["duration"] == 600 and vids[0]["views"] == 100
    assert r.top_comments("v1") == ["Hay quá, còn pin thì sao?"]


def test_read_analyze_prepare_and_schedule(clean_ref, seeded, monkeypatch):
    from ev_studio.agents import ref_channels as refc

    with SessionLocal() as s:
        rc = RefChannel(url="https://www.youtube.com/@demo")
        s.add(rc)
        s.commit()
        res = refc.read_channel(s, rc, DemoChannelReader())
        assert res["videos"] == len(DemoChannelReader.TITLES) and rc.title.startswith("[DEMO]")
        vids = list(s.scalars(select(RefVideo).where(RefVideo.ref_channel_id == rc.id)))
        assert any(v.top_comments for v in vids)
        out = refc.analyze(s, rc)
        topics = list(s.scalars(select(RefTopic).where(RefTopic.ref_channel_id == rc.id)))
        assert out["topics_added"] == len(topics) >= 5 and rc.status == "ready" and rc.analysis["summary"]
        from ev_studio.services.ranker import jaccard

        for t in topics:  # không chủ đề nào gần như chép tiêu đề video mẫu
            assert max(jaccard(t.title, v.title) for v in vids) < refc.SIMILAR_MAX

        # thiếu tư liệu → chủ đề "Thiếu tư liệu", không bịa video
        t0 = topics[0]
        assert refc.prepare_topic(s, t0, None, searchers=[Searcher(hits=False)]) is None and t0.status == "failed"
        # có tư liệu → "tin" nội bộ cờ kenh_mau, sẵn sàng cho Autopilot
        t1 = topics[1]
        n = refc.prepare_topic(s, t1, None, searchers=[Searcher()])
        assert n is not None and refc.is_ref(n) and n.status == "shortlist" and t1.status == "ready" and t1.sources >= 1
        assert n.supporting_sources[0]["url"] == "https://example.vn/chi-phi"

        # lịch: chưa đủ tin nóng hôm nay → tin nóng; đủ rồi → kênh mẫu
        monkeypatch.setattr(refc, "today_mix", lambda db: {"hot": 0, "ref": 0})
        assert refc.next_origin(s) == "hot"
        monkeypatch.setattr(refc, "today_mix", lambda db: {"hot": 1, "ref": 0})
        assert refc.next_origin(s) == "ref"
        monkeypatch.setattr(refc, "prepare_topic", lambda db, t, w=None, **kw: None)  # không tự nghiên cứu thêm trong test
        assert refc.ref_candidate(s).id == n.id
        st = Story(news_item_id=n.id, pillar="P1", topic=n.title, mode="AUTOPILOT_PRIVATE")
        s.add(st)
        s.flush()
        refc.attach_story(s, n, st)
        assert "kênh mẫu" in st.editorial_notes and "KHÔNG" in st.editorial_notes and t1.status == "used"
        s.rollback()
        rc.enabled = False
        s.commit()
        assert refc.next_origin(s) == "hot"  # kênh mẫu tạm dừng → làm tin nóng như cũ


def test_ref_channels_api(clean_ref, seeded, monkeypatch):
    from fastapi.testclient import TestClient

    from ev_studio.agents import ref_channels as refc
    from ev_studio.api.main import app
    from ev_studio.workers import executor

    monkeypatch.setattr(executor, "submit_callable", lambda key, fn: "queued")  # chạy tay bên dưới, không chạy nền
    monkeypatch.setattr(executor, "submit_pipeline", lambda sid, actor="x", stop_at=None: "queued")
    with TestClient(app) as c:
        assert c.post("/api/ref-channels", json={"url": "https://facebook.com/x"}).status_code == 409
        r = c.post("/api/ref-channels", json={"url": "https://www.youtube.com/@demo", "note": "học cách đặt tiêu đề"})
        assert r.status_code == 200, r.text
        rid = r.json()["id"]
        assert refc.read_and_analyze(rid)["ok"]
        d = c.get("/api/ref-channels").json()
        ch = d["channels"][0]
        assert ch["status"] == "ready" and ch["topics"] and ch["top_videos"] and d["hot_per_day"] == 1
        tid = ch["topics"][0]["id"]
        monkeypatch.setattr("ev_studio.services.research.build_searchers", lambda *a, **k: [Searcher()])
        m = c.post(f"/api/ref-topics/{tid}/make")
        assert m.status_code == 200, m.text
        sid = m.json()["story_id"]
        with SessionLocal() as s:
            st = s.get(Story, sid)
            assert st.mode == "AUTOPILOT_PRIVATE" and "kênh mẫu" in st.editorial_notes and refc.is_ref(st.news_item)
            s.delete(st)  # không để video thử ảnh hưởng hạn mức ngày của test khác
            s.commit()
        assert c.post(f"/api/ref-topics/{ch['topics'][1]['id']}/skip").json()["status"] == "skipped"
        assert c.patch(f"/api/ref-channels/{rid}", json={"enabled": False}).json()["enabled"] is False
        assert c.delete(f"/api/ref-channels/{rid}").json()["ok"]
        cfg = c.get("/api/config").json()
        assert "ref" in cfg["groups"] and any(f["key"] == "hot_news_per_day" for f in cfg["fields"])
    with SessionLocal() as s:
        for n in s.scalars(select(NewsItem).where(NewsItem.canonical_url.like("%#kenh-mau-%"))):
            n.status = "dismissed"
        s.commit()


def test_autopilot_makes_full_video_from_ref_topic(clean_ref, seeded, monkeypatch):
    from datetime import timedelta

    from ev_studio.agents import budget
    from ev_studio.agents import ref_channels as refc
    from ev_studio.models import now
    from ev_studio.workers.jobs import autopilot_tick, set_setting

    monkeypatch.setattr(budget, "can_start_story", lambda db: (True, "ok"))
    monkeypatch.setattr(refc, "next_origin", lambda db: "ref")
    with SessionLocal() as s:
        set_setting(s, "autopilot_enabled", True)
        rc = RefChannel(url="https://www.youtube.com/@demo")
        s.add(rc)
        s.commit()
        refc.read_channel(s, rc, DemoChannelReader())
        refc.analyze(s, rc)
        t = s.scalars(select(RefTopic).where(RefTopic.ref_channel_id == rc.id)).first()
        n = refc.prepare_topic(s, t, None, searchers=[Searcher()])
        res = autopilot_tick(s)
        assert res.get("ran") and res["story_id"], res
        st = s.get(Story, res["story_id"])
        assert st.news_item_id == n.id and st.state == "EDITOR_REVIEW", (st.state, st.blockers, st.last_error)
        assert s.get(RefTopic, t.id).status == "used"
        st.created_at = now() - timedelta(days=3)  # không tính vào hạn mức ngày của các test khác
        s.commit()


def test_scoring_ranks_across_channels_and_bulk_add(clean_ref, seeded, monkeypatch):
    from fastapi.testclient import TestClient

    from ev_studio.agents import ref_channels as refc
    from ev_studio.api.main import app
    from ev_studio.workers import executor

    # điểm: video vượt mức thường của kênh nhiều lần + mới + nhiều câu hỏi > video bình thường, cũ
    from datetime import timedelta

    from ev_studio.models import now
    vids = {"a": RefVideo(youtube_video_id="a", title="A", views=100_000, published_at=now() - timedelta(days=20)),
            "b": RefVideo(youtube_video_id="b", title="B", views=10_000, published_at=now() - timedelta(days=700))}
    hot = RefTopic(title="x", ref_video_ids=["a"], potential=8, audience_questions=["q1", "q2", "q3"])
    meh = RefTopic(title="y", ref_video_ids=["b"], potential=5, audience_questions=[])
    s_hot, why = refc.score_topic(hot, vids, 10_000, 0)
    s_meh, _ = refc.score_topic(meh, vids, 10_000, 0)
    assert s_hot > s_meh and 0 <= s_meh <= s_hot <= 100 and any("10.0×" in w for w in why)
    assert refc.score_topic(meh, vids, 10_000, 2)[0] == round(s_meh + 20, 1)  # cùng chủ đề ở 2 kênh khác: +20

    calls = []
    monkeypatch.setattr(executor, "submit_callable", lambda key, fn: calls.append(fn) or "queued")
    with TestClient(app) as c:
        r = c.post("/api/ref-channels/bulk", json={"urls": "https://www.youtube.com/@kenh1\nhttps://www.youtube.com/@kenh2, sai-link.com\n"
                                                         "https://www.youtube.com/@kenh1"})
        assert r.status_code == 200, r.text
        d = r.json()
        assert len(d["added"]) == 2 and [x["url"] for x in d["invalid"]] == ["sai-link.com"] and len(calls) == 1
        calls[0]()  # đọc + phân tích lần lượt từng kênh (thường chạy nền)
        o = c.get("/api/ref-channels").json()
        assert all(ch["status"] == "ready" for ch in o["channels"]) and len(o["channels"]) == 2
        best = o["best_topics"]
        assert best and [t["score"] for t in best] == sorted((t["score"] for t in best), reverse=True)
        assert any("kênh mẫu khác" in " ".join(t["reasons"]) for t in best)  # 2 kênh có chủ đề trùng → cộng điểm
        top = best[0]
        assert {"channel", "reasons", "score"} <= set(top)
