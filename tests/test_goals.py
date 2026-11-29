"""Mục tiêu & tiến độ: chỉ tiêu video/ngày là sàn, video hỏng không chiếm suất, chậm tiến độ thì bù, điểm nghẽn rõ ràng."""
from ev_studio.config import get_settings
from ev_studio.db import SessionLocal
from ev_studio.models import Story


def _story(s, state, **kw):
    st = Story(pillar="P1", topic=f"[test-goals] {state}", state=state, mode="AUTOPILOT_PRIVATE", **kw)
    s.add(st)
    s.flush()
    return st


def test_dead_stories_do_not_use_up_daily_quota(db_ready):
    from ev_studio.agents import goals

    with SessionLocal() as s:
        before_alive, before_started = goals.alive_started_today(s)
        dead = [_story(s, "REJECTED"), _story(s, "FAILED_PERMANENT"),
                _story(s, "NEEDS_REVIEW", blockers=["🔎 Cần bạn xem: thiếu key"])]
        alive = _story(s, "RENDERING")
        a, n = goals.alive_started_today(s)
        assert n == before_started + 4 and a == before_alive + 1  # chỉ video đang chạy chiếm suất
        assert all(goals.is_dead(x) for x in dead) and not goals.is_dead(alive)
        s.rollback()


def test_goal_status_shows_targets_progress_and_bottlenecks(seeded, monkeypatch):
    from ev_studio.agents import goals
    from ev_studio.workers.jobs import set_setting

    with SessionLocal() as s:
        set_setting(s, "autopilot_enabled", False)
        set_setting(s, "scan_schedule_enabled", False)
        s.commit()
        st = goals.status(s)
        keys = [g["key"] for g in st["goals"]]
        assert keys[:4] == ["today", "week", "month", "published"]
        today = st["goals"][0]
        assert today["target"] == st["target_per_day"] >= get_settings().stories_per_day
        month = st["goals"][2]
        assert month["target"] % st["target_per_day"] == 0 and 28 * st["target_per_day"] <= month["target"] <= 31 * st["target_per_day"]
        issues = {i["key"]: i for i in st["issues"]}
        assert issues["autopilot"]["level"] == "block" and issues["autopilot"]["action"] == "autopilot_on"
        assert "scan" in issues and st["overall"] == "blocked"
        assert len(st["week"]) == 7 and all(w["target"] == st["target_per_day"] for w in st["week"])
        text = goals.telegram_summary(st)
        assert "Mục tiêu kênh" in text and "Autopilot đang tắt" in text
        set_setting(s, "autopilot_enabled", True)
        s.commit()


def test_catch_up_starts_next_video_in_background_when_behind(db_ready, monkeypatch):
    from ev_studio.agents import goals
    from ev_studio.workers import autoops, jobs
    from ev_studio.workers.jobs import set_setting

    calls = []
    monkeypatch.setattr(jobs, "autopilot_tick", lambda db, p=None, wait=True: calls.append(wait) or {"ran": True, "story_id": "x"})
    with SessionLocal() as s:
        set_setting(s, "autopilot_enabled", True)
        s.commit()
        monkeypatch.setattr(goals, "behind_today", lambda db: False)
        assert autoops.catch_up(s)["ran"] is False and calls == []
        monkeypatch.setattr(goals, "behind_today", lambda db: True)
        assert autoops.catch_up(s)["ran"] is True and calls == [False]  # chạy nền, không chặn vòng 10 phút
        set_setting(s, "autopilot_enabled", False)
        s.commit()
        assert autoops.catch_up(s)["reason"] == "Autopilot đang tắt"
        set_setting(s, "autopilot_enabled", True)
        s.commit()


def test_budget_gate_counts_alive_videos_not_started_ones(db_ready, monkeypatch):
    from ev_studio.agents import budget, goals

    monkeypatch.setattr("ev_studio.agents.growth.effective_stories_per_day", lambda db: 3)
    with SessionLocal() as s:
        monkeypatch.setattr(goals, "alive_started_today", lambda db: (1, 3))  # 3 tin đã mở, 2 tin hỏng
        ok, why = budget.can_start_story(s)
        assert ok or "Ngân sách" in why  # còn suất: chỉ bị chặn nếu hết tiền
        monkeypatch.setattr(goals, "alive_started_today", lambda db: (3, 3))
        assert budget.can_start_story(s) == (False, "Hôm nay đã có 3/3 video (xong hoặc đang làm)")
        monkeypatch.setattr(goals, "alive_started_today", lambda db: (2, 6))  # đã mở gấp đôi chỉ tiêu
        assert "tối đa 6" in budget.can_start_story(s)[1]


def test_goals_api(seeded, monkeypatch):
    from fastapi.testclient import TestClient

    from ev_studio.agents import goals
    from ev_studio.api.main import app

    monkeypatch.setattr(goals, "behind_today", lambda db: False)  # không mở video thật chạy nền trong lúc test
    with TestClient(app) as c:
        r = c.get("/api/goals")
        assert r.status_code == 200 and r.json()["goals"][0]["key"] == "today"
        cu = c.post("/api/goals/catch-up")
        assert cu.status_code == 200 and cu.json()["ran"] is False
        cfg = c.get("/api/config").json()
        f = next(x for x in cfg["fields"] if x["key"] == "stories_per_day")
        assert "Chỉ tiêu" in f["label"]
