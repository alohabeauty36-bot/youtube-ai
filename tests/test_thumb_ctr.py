"""Tạo lại thumbnail + đặt lại lên video, agent theo dõi CTR (dưới 4% → đổi thumbnail)."""
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from ev_studio.config import get_settings
from ev_studio.db import SessionLocal
from ev_studio.models import Render, Story, ThumbnailChange, VideoReachDay, YouTubeUpload
from ev_studio.services import thumbnail as th
from ev_studio.services.youtube.reach import DemoReachClient, GoogleReachClient, aggregate, to_pct, window

TITLE = "Sạc miễn phí đến 2027: người mua xe điện được lợi thật hay có bẫy?"


def demo_youtube_db():
    p = get_settings().artifacts_dir / "demo_youtube" / "videos.json"
    return json.loads(p.read_text()) if p.exists() else {}


@pytest.fixture()
def clean_ctr(autopilot_story):
    def wipe():
        with SessionLocal() as s:
            s.execute(delete(VideoReachDay))
            s.execute(delete(ThumbnailChange).where(ThumbnailChange.actor != "upload"))
            s.commit()

    wipe()
    yield autopilot_story["story_id"]
    wipe()


def with_settings(monkeypatch, **kw):
    prod = get_settings().model_copy(update=kw)
    monkeypatch.setattr("ev_studio.agents.thumb_ctr.get_settings", lambda: prod)
    return prod


# ------------------------------------------------------------------ đơn vị

def test_ctr_scale_and_weighted_aggregate():
    assert to_pct([4.2, 3.1, 0.5])(4.2) == 4.2  # đã là phần trăm
    assert to_pct([0.042, 0.031, 0.05])(0.042) == pytest.approx(4.2)  # tỷ lệ → nhân 100
    assert to_pct([0.8, 0.6, 0.9])(0.8) == 0.8  # CTR thấp dưới 1% vẫn hiểu là phần trăm
    agg = aggregate([(1000, 2.0), (3000, 6.0)])  # 20 + 180 = 200 lượt nhấp / 4000
    assert agg == {"impressions": 4000, "ctr_pct": 5.0}
    assert aggregate([])["ctr_pct"] is None


def test_redo_brief_never_repeats_old_headline():
    old = [{"headline": "SẠC MIỄN PHÍ ĐẾN 2027"}]
    b = th.make_brief(title=TITLE, redo={"old": old, "title_options": ["Sạc miễn phí: ai được lợi nhất?"], "seed": 1})
    assert b["source"] == "title_option" and b["headline"] != "SẠC MIỄN PHÍ ĐẾN 2027" and b["highlight"] in b["headline"]
    assert b["image_prompt_en"].isascii()

    class Brain:  # thầy cứ lặp chữ cũ → vẫn giữ ảnh mới, đổi chữ
        def ask(self, task):
            assert "thumbnail_cu" in task.user and "CỨU CTR" in task.system and task.use_cache is False
            return task.validate({"image_prompt_en": "Close up of a charging cable glowing in the dark, subject on the right, "
                                                     "empty dark left side, high contrast cinematic",
                                  "headline": "SẠC MIỄN PHÍ ĐẾN 2027", "highlight": "2027"}), {}

    b2 = th.make_brief(title=TITLE, brain=Brain(), redo={"old": old, "ctr_pct": 2.1, "title_options": []})
    assert b2["source"] == "dao_dien" and b2["headline"] != "SẠC MIỄN PHÍ ĐẾN 2027" and "charging cable" in b2["image_prompt_en"]


class _Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


def test_google_reach_falls_back_to_reporting_api(db):
    from googleapiclient.errors import HttpError

    from ev_studio.models import AppSetting

    for k in ("reach_reporting_job", "reach_reporting_seen", "reach_targeted_unsupported_at"):
        row = db.get(AppSetting, k)
        if row:
            db.delete(row)
    db.flush()

    def bad():
        raise HttpError(SimpleNamespace(status=400, reason="Bad Request"), b'{"error":{"message":"Unknown identifier"}}')

    analytics = SimpleNamespace(reports=lambda: SimpleNamespace(query=lambda **kw: _Req(bad)))
    created = []
    jobs = SimpleNamespace(
        list=lambda: _Req(lambda: {"jobs": []}),
        create=lambda body: _Req(lambda: created.append(body) or {"id": "job1", "createTime": "2026-11-01T00:00:00Z"}),
        reports=lambda: SimpleNamespace(list=lambda **kw: _Req(lambda: {"reports": [
            {"id": "r1", "createTime": "2026-11-20T00:00:00Z", "downloadUrl": "https://x/r1"}]})))
    reporting = SimpleNamespace(jobs=lambda: jobs)
    csv_body = ("date,channel_id,video_id,video_thumbnail_impressions,video_thumbnail_impressions_ctr\n"
                "20261118,UC1,VID1,1000,0.02\n20261119,UC1,VID1,1000,0.04\n20261119,UC1,VID2,500,0.08\n").encode()
    c = GoogleReachClient(None, analytics=analytics, reporting=reporting, http_get=lambda url: csv_body)
    info = c.sync(db, "UC_REACH_T", ["VID1", "VID2"], date(2026, 11, 1), date(2026, 11, 28))
    assert info["source"] == "reporting" and info["rows"] == 3 and created[0]["reportTypeId"] == "channel_reach_basic_a1"
    m = window(db, "UC_REACH_T", "VID1", date(2026, 11, 1), date(2026, 11, 28))
    assert m["impressions"] == 2000 and m["ctr_pct"] == 3.0
    # file đã tải không tải lại; Analytics không hỗ trợ → không hỏi lại trong 7 ngày
    info2 = GoogleReachClient(None, analytics=SimpleNamespace(reports=lambda: pytest.fail("không được gọi lại")), reporting=reporting,
                              http_get=lambda url: pytest.fail("không tải lại")).sync(db, "UC_REACH_T", ["VID1"], date(2026, 11, 1),
                                                                                       date(2026, 11, 28))
    assert info2["rows"] == 0
    db.rollback()


# ------------------------------------------------------------------ agent + nút trên trang Kiểm duyệt

def test_low_ctr_agent_regenerates_and_pushes_thumbnail(clean_ctr, monkeypatch):
    from ev_studio.agents.thumb_ctr import ctr_watch, story_ctr

    sid = clean_ctr
    with_settings(monkeypatch, thumb_ctr_watch=True, thumb_ctr_threshold_pct=4.0, thumb_ctr_min_impressions=500,
                  thumb_ctr_cooldown_days=3, thumb_ctr_max_changes=3, thumb_ctr_max_per_run=5)
    with SessionLocal() as s:
        up = s.scalar(select(YouTubeUpload).where(YouTubeUpload.story_id == sid))
        vid = up.youtube_video_id
        first = s.scalar(select(ThumbnailChange).where(ThumbnailChange.story_id == sid, ThumbnailChange.actor == "upload"))
        assert first and first.uploaded and first.headline  # thumbnail lúc tải lên đã được ghi lịch sử
        before = list(s.get(Render, s.get(Story, sid).current_render_id).thumbnail_paths)
        today = first.at.date() + timedelta(days=10)

        # chưa đủ lượt hiển thị → chờ
        res = ctr_watch(s, actor="test", reach=DemoReachClient({vid: 2.0}, impressions_per_day=10), today=today)
        row = next(v for v in res["videos"] if v["video_id"] == vid)
        assert row["status"] == "wait" and res["changed"] == 0

        # CTR 2% trên 9 ngày × 400 lượt → đổi thumbnail + đặt lên YouTube
        s.execute(delete(VideoReachDay))
        res = ctr_watch(s, actor="test", reach=DemoReachClient({vid: 2.0}), today=today)
        row = next(v for v in res["videos"] if v["video_id"] == vid)
        assert row["status"] == "changed", row
        assert row["ctr_pct"] == 2.0 and row["impressions"] >= 500
        r = s.get(Render, s.get(Story, sid).current_render_id)
        assert r.thumbnail_paths != before and "thumbnail_r1_A" in r.thumbnail_paths[0]
        ch = s.scalar(select(ThumbnailChange).where(ThumbnailChange.actor == "ctr_agent", ThumbnailChange.story_id == sid))
        assert ch.uploaded and ch.ctr_before_pct == 2.0 and ch.headline != first.headline
        assert demo_youtube_db()[vid]["thumbnail"] == r.thumbnail_paths[0]
        assert story_ctr(s, sid)["status"] == "changed"

        # vừa đổi → chờ đủ số ngày, không đổi liên tục
        res = ctr_watch(s, actor="test", reach=DemoReachClient({vid: 1.0}), today=ch.at.date() + timedelta(days=1))
        assert next(v for v in res["videos"] if v["video_id"] == vid)["status"] in ("cooldown", "wait")

        # CTR đạt ngưỡng → giữ nguyên
        s.execute(delete(VideoReachDay))
        res = ctr_watch(s, actor="test", reach=DemoReachClient({vid: 6.5}), today=ch.at.date() + timedelta(days=8))
        assert next(v for v in res["videos"] if v["video_id"] == vid)["status"] == "ok"


def test_agent_respects_off_switch_and_max_changes(clean_ctr, monkeypatch):
    from ev_studio.agents.thumb_ctr import ctr_watch

    sid = clean_ctr
    with SessionLocal() as s:
        vid = s.scalar(select(YouTubeUpload).where(YouTubeUpload.story_id == sid)).youtube_video_id
        today = date.today() + timedelta(days=10)
        with_settings(monkeypatch, thumb_ctr_watch=False, thumb_ctr_threshold_pct=4.0, thumb_ctr_min_impressions=100)
        res = ctr_watch(s, actor="test", reach=DemoReachClient({vid: 1.5}), today=today)
        assert next(v for v in res["videos"] if v["video_id"] == vid)["status"] == "low" and res["changed"] == 0
        with_settings(monkeypatch, thumb_ctr_watch=True, thumb_ctr_threshold_pct=4.0, thumb_ctr_min_impressions=100,
                      thumb_ctr_max_changes=0)
        res = ctr_watch(s, actor="test", reach=DemoReachClient({vid: 1.5}), today=today)
        row = next(v for v in res["videos"] if v["video_id"] == vid)
        assert row["status"] == "owner" and "tiêu đề" in row["note"]


def test_review_page_buttons_regenerate_and_upload(clean_ctr):
    from fastapi.testclient import TestClient

    from ev_studio.api.main import app

    sid = clean_ctr
    with TestClient(app) as c:
        d = c.get(f"/api/stories/{sid}").json()
        assert d["thumbnail"]["can_push"] and "&v=" in d["render"]["thumbnails"][0]
        old_urls = d["render"]["thumbnails"]
        r = c.post(f"/api/stories/{sid}/thumbnail/regenerate", json={"upload": False})
        assert r.status_code == 200, r.text
        assert r.json()["uploaded"] is False and r.json()["headline"]
        d2 = c.get(f"/api/stories/{sid}").json()
        assert d2["render"]["thumbnails"] != old_urls and d2["thumbnail"]["history"][0]["action"] == "regenerate"
        img = c.get(d2["render"]["thumbnails"][1])
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
        u = c.post(f"/api/stories/{sid}/thumbnail/upload", json={"index": 1})
        assert u.status_code == 200 and u.json()["uploaded"] is True, u.text
        d3 = c.get(f"/api/stories/{sid}").json()
        assert d3["thumbnail"]["on_youtube_index"] == 1
        r2 = c.post(f"/api/stories/{sid}/thumbnail/regenerate", json={"upload": True, "variant": 0})
        assert r2.json()["uploaded"] is True
        assert c.get(f"/api/stories/{sid}").json()["thumbnail"]["on_youtube_index"] == 0
        run = c.post("/api/thumbnails/ctr/run")
        assert run.status_code == 200 and run.json()["is_demo"]
        assert c.get("/api/thumbnails/ctr").json()["config"]["thumb_ctr_threshold_pct"] == 4.0
        cfg = c.get("/api/config").json()
        assert any(f["key"] == "thumb_ctr_threshold_pct" for f in cfg["fields"])
