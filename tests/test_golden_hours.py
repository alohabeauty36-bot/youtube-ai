"""Agent Giờ vàng: học giờ công khai tốt từ số liệu kênh, chọn giờ tự công khai (giãn cách, không chờ quá lâu)."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete

from ev_studio.agents import golden_hours as gh
from ev_studio.config import get_settings, reset_settings_cache
from ev_studio.db import SessionLocal
from ev_studio.models import AppSetting, ChannelMetricDay, Story, VideoMetric, now
from ev_studio.runtime_config import PREFIX, save

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
CH = "UC_GOLDEN_TEST"


@pytest.fixture()
def clean(db_ready, monkeypatch):
    monkeypatch.setattr(gh, "_publish_times", lambda db, ch: {})  # chỉ dùng publishedAt trong VideoMetric của test

    def wipe(s):
        s.execute(delete(VideoMetric).where(VideoMetric.channel_id == CH))
        s.execute(delete(ChannelMetricDay).where(ChannelMetricDay.channel_id == CH))
        s.execute(delete(AppSetting).where(AppSetting.key == gh.S_MODEL))
        s.execute(delete(Story).where(Story.topic.like("golden-test%")))
        s.commit()

    with SessionLocal() as s:
        wipe(s)
    yield
    with SessionLocal() as s:
        wipe(s)
        s.execute(delete(AppSetting).where(AppSetting.key.like(PREFIX + "golden_%")))
        s.commit()
    reset_settings_cache()


def _use_channel(monkeypatch):
    """Cho agent đọc số liệu của kênh test (không phụ thuộc kênh DEMO đang chọn)."""
    real = gh._video_signal, gh._weekday_signal
    monkeypatch.setattr(gh, "_video_signal", lambda db, ch, tz: real[0](db, CH, tz))
    monkeypatch.setattr(gh, "_weekday_signal", lambda db, ch, today: real[1](db, CH, today))


def _video(s, vid, local_dt, views, end):
    s.add(VideoMetric(channel_id=CH, youtube_video_id=vid, title=vid, published_at=local_dt.astimezone(timezone.utc),
                      privacy="public", period_start=(end - timedelta(days=27)).isoformat(), period_end=end.isoformat(),
                      views=views))


def test_prior_only_prefers_evening_before_peak(clean, monkeypatch):
    _use_channel(monkeypatch)
    with SessionLocal() as s:
        m = gh.learn(s, today=date(2026, 12, 1))
    assert m["videos_used"] == 0 and "khung giờ tham khảo" in m["notes"][0]
    wk = m["best_by_type"]["weekday"]
    # khán giả xem đông nhất 20–21 giờ, công khai trước 60 phút → 19–20 giờ
    assert set(wk[:2]) <= {18, 19, 20}
    assert all(0 <= v <= 100 for row in m["days"] for v in row) and max(max(r) for r in m["days"]) == 100
    assert m["days"][1][3] < 10  # 3 giờ sáng gần như không ai xem


def test_learns_from_channel_videos(clean, monkeypatch):
    """Kênh này: video công khai buổi sáng (9 giờ) lên view gấp nhiều lần video buổi tối → agent dời giờ vàng sang sáng."""
    _use_channel(monkeypatch)
    end = date(2026, 12, 1)
    with SessionLocal() as s:
        for i in range(12):
            day = end - timedelta(days=5 + i)
            _video(s, f"am{i}", datetime(day.year, day.month, day.day, 9, 10, tzinfo=TZ), 9000, end)
            _video(s, f"pm{i}", datetime(day.year, day.month, day.day, 19, 10, tzinfo=TZ), 1000, end)
        for i in range(56):
            d = end - timedelta(days=i)
            s.add(ChannelMetricDay(channel_id=CH, day=d.isoformat(), views=3000 if d.weekday() == 5 else 1000))
        s.commit()
        m = gh.learn(s, today=end)
    assert m["videos_used"] == 24
    f = m["hour_factors"]
    assert f["9"]["factor"] > 1.5 > 0.7 > f["18"]["factor"]
    sat, mon = m["weekday_factors"][5], m["weekday_factors"][0]
    assert sat > 1.1 and mon < 1.0
    assert any("09:00–11:59" in n for n in m["notes"]) and any("Thứ Bảy" in n for n in m["notes"])
    assert m["days"][0][9] > m["days"][0][19]  # Thứ Hai: 9 giờ giờ vàng hơn 19 giờ


def test_pick_slot_waits_for_golden_hour_and_keeps_gap(clean, monkeypatch):
    _use_channel(monkeypatch)
    with SessionLocal() as s:
        save(s, {"golden_lead_minutes": 60, "golden_max_wait_hours": 24, "golden_min_gap_hours": 2}, [], "test")
    reset_settings_cache()
    with SessionLocal() as s:
        earliest = datetime(2026, 12, 1, 9, 30, tzinfo=TZ)  # Thứ Ba 9:30 sáng
        at, why = gh.pick_slot(s, earliest)
        local = at.astimezone(TZ)
        assert local.date() == earliest.date() and local.hour in (11, 18, 19, 20), why
        assert at >= earliest and "Giờ vàng" in why["reason"]
        # đã có video hẹn đúng giờ đó → video sau cách tối thiểu 2 giờ
        s.add(Story(pillar="P1", topic="golden-test-1", mode="AUTOPILOT_PRIVATE", publish_after=at, is_demo=True))
        s.commit()
        at2, _ = gh.pick_slot(s, earliest)
        assert abs(at2 - at) >= timedelta(hours=2)
        # không bao giờ chờ quá golden_max_wait_hours
        late = datetime(2026, 12, 1, 23, 50, tzinfo=TZ)
        at3, why3 = gh.pick_slot(s, late)
        assert late <= at3 <= late + timedelta(hours=24) and why3["wait_hours"] <= 24


def test_publish_time_uses_golden_hours_and_can_be_turned_off(clean, monkeypatch):
    from ev_studio.workers import autoops

    _use_channel(monkeypatch)
    with SessionLocal() as s:
        save(s, {"auto_publish_delay_minutes": 120, "golden_hours_enabled": True}, [], "test")
    reset_settings_cache()
    with SessionLocal() as s:
        st = Story(pillar="P1", topic="golden-test-2", mode="AUTOPILOT_PRIVATE", is_demo=True)
        s.add(st)
        s.commit()
        t0 = now()
        at = autoops.publish_time(st)
        assert at >= t0 + timedelta(minutes=119) and at <= t0 + timedelta(minutes=120, hours=24)
        save(s, {"golden_hours_enabled": False}, [], "test")
        reset_settings_cache()
        at_off = autoops.publish_time(st)
        assert abs((at_off - now()) - timedelta(minutes=120)) < timedelta(minutes=1)
    with SessionLocal() as s:
        s.execute(delete(AppSetting).where(AppSetting.key == PREFIX + "auto_publish_delay_minutes"))
        s.commit()


def test_golden_hours_api(clean, monkeypatch):
    from fastapi.testclient import TestClient

    from ev_studio.api.main import app

    _use_channel(monkeypatch)
    with TestClient(app) as c:
        d = c.get("/api/golden-hours").json()
        assert len(d["model"]["days"]) == 7 and len(d["model"]["days"][0]) == 24
        assert d["next_if_now"]["reason"] and d["config"]["golden_hours_enabled"] is True
        r = c.post("/api/golden-hours/run").json()
        assert r["model"]["at"] >= d["model"]["at"]
    assert get_settings().golden_lead_minutes == 60
