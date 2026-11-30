"""Lịch: quét tin mỗi N giờ (+Autopilot nếu bật), làm mới trạng thái video đã upload. Chỉ chạy khi bật trong Settings."""
from __future__ import annotations

import logging

from sqlalchemy import select

from ..config import get_settings
from ..db import SessionLocal

log = logging.getLogger(__name__)
_scheduler = None


def scan_and_autopilot() -> dict:
    from ..services.ingest import run_scan, scan_writer
    from .jobs import autopilot_tick, get_setting

    from .autoops import full_auto, is_on

    with SessionLocal() as db:
        if not is_on(db, "scan_schedule_enabled"):
            return {"ran": False, "reason": "Lịch quét đang tắt"}
        writer, warn = scan_writer()
        stats = run_scan(db, writer=writer, actor="scheduler", warnings=[warn] if warn else None)
        for w in stats.get("warnings", []):
            log.info("Quét tin theo lịch: %s", w)
        for r in stats.get("sources", []):
            if not r["ok"]:
                log.warning("Quét tin theo lịch — nguồn %s: %s", r["source"], r.get("error"), extra={"evcs_source": "scheduler"})
        db.commit()
        if full_auto():
            return {"scan": stats, "autopilot": "Tự động hoàn toàn chạy Autopilot mỗi 10 phút"}
        ap = autopilot_tick(db)
        return {"scan": stats, "autopilot": ap}


def refresh_statuses() -> int:
    from ..models import Story
    from ..providers import Providers
    from .jobs import refresh_status_job

    n = 0
    with SessionLocal() as db:
        for st in db.scalars(select(Story).where(Story.state.in_(["EDITOR_REVIEW", "APPROVED_PRIVATE"]))):
            try:
                refresh_status_job(db, st, Providers())
                db.commit()
                n += 1
            except Exception:
                db.rollback()
                log.exception("RefreshStatusJob lỗi cho %s", st.id, extra={"evcs_story_id": st.id})
    return n


def weekly_reflect() -> list:
    """Ban Đào tạo đúc kết bài học thành sổ tay văn phong (model rẻ, có trần ngân sách riêng 3%)."""
    from ..agents.learning import reflect_all
    from ..agents.writer import build_brain
    from ..errors import BlockedByCredentials

    s = get_settings()
    if s.is_demo or not s.agents_enabled:
        return []
    try:
        brain = build_brain()
    except BlockedByCredentials:
        return []
    return reflect_all(brain)


def growth_daily() -> dict:
    """Ban Tăng trưởng: đồng bộ YouTube Analytics, đối chiếu KPI, chỉnh kế hoạch. Bản ghi nhớ AI tối đa 1 lần/tuần.
    Sau đó agent CTR kiểm tra thumbnail từng video."""
    from ..agents.growth import growth_tick

    with SessionLocal() as db:
        try:
            res = growth_tick(db, actor="scheduler")
            out = {"ran": True, "plan_id": res["id"]}
        except Exception:
            db.rollback()
            log.exception("Ban Tăng trưởng lỗi", extra={"evcs_source": "scheduler"})
            out = {"ran": False}
    out["ctr"] = thumb_ctr_daily()
    out["golden_hours"] = golden_hours_daily()
    from ..agents.goals import send_morning_report

    with SessionLocal() as db:
        try:
            out["goals_report"] = send_morning_report(db)  # Telegram: hôm qua đạt bao nhiêu, chỉ tiêu hôm nay, điểm nghẽn
        except Exception:
            db.rollback()
            log.exception("Báo cáo mục tiêu lỗi", extra={"evcs_source": "scheduler"})
    return out


def ref_channels_daily() -> list:
    """Kênh mẫu: đọc lại mỗi 7 ngày hoặc khi còn ít chủ đề chưa làm (để luôn có chủ đề cho các suất ngoài tin nóng)."""
    from ..agents.ref_channels import refresh_due

    with SessionLocal() as db:
        try:
            return refresh_due(db)
        except Exception:
            db.rollback()
            log.exception("Kênh mẫu: đọc lại lỗi", extra={"evcs_source": "scheduler"})
            return []


def golden_hours_daily() -> dict:
    """Agent Giờ vàng: nghiên cứu lại giờ công khai tốt nhất từ số liệu kênh vừa đồng bộ."""
    from ..agents.golden_hours import learn

    with SessionLocal() as db:
        try:
            m = learn(db, actor="scheduler")
        except Exception:
            db.rollback()
            log.exception("Agent Giờ vàng lỗi", extra={"evcs_source": "scheduler"})
            return {"ran": False}
        return {"ran": True, "videos_used": m["videos_used"]}


def thumb_ctr_daily() -> dict:
    """Agent CTR: video có tỷ lệ nhấp thumbnail dưới ngưỡng (đủ lượt hiển thị) → thiết kế lại + đặt thumbnail mới."""
    from ..agents.thumb_ctr import ctr_watch

    with SessionLocal() as db:
        try:
            res = ctr_watch(db, actor="scheduler")
        except Exception:
            db.rollback()
            log.exception("Agent CTR thumbnail lỗi", extra={"evcs_source": "scheduler"})
            return {"ran": False}
        return {"ran": True, "changed": res["changed"]}


def storage_cleanup() -> dict:
    """Dọn file nặng của video đã lên kênh quá 24 giờ + kho đệm lâu không dùng (services/storage.py)."""
    from ..services.storage import cleanup

    with SessionLocal() as db:
        try:
            return cleanup(db)
        except Exception:
            db.rollback()
            log.exception("Dọn dữ liệu lỗi", extra={"evcs_source": "scheduler"})
            return {"ran": False}


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    from apscheduler.schedulers.background import BackgroundScheduler

    s = get_settings()
    _scheduler = BackgroundScheduler(timezone=s.timezone)
    _scheduler.add_job(scan_and_autopilot, "interval", hours=s.scan_interval_hours, id="scan", max_instances=1, coalesce=True)
    _scheduler.add_job(refresh_statuses, "interval", hours=6, id="refresh", max_instances=1, coalesce=True)
    from .autoops import tick as auto_ops_tick

    _scheduler.add_job(auto_ops_tick, "interval", minutes=10, id="autoops", max_instances=1, coalesce=True)
    _scheduler.add_job(growth_daily, "cron", hour=6, minute=23, id="growth", max_instances=1, coalesce=True)
    _scheduler.add_job(ref_channels_daily, "cron", hour=5, minute=41, id="ref_channels", max_instances=1, coalesce=True)
    _scheduler.add_job(storage_cleanup, "interval", hours=1, id="cleanup", max_instances=1, coalesce=True)
    _scheduler.add_job(weekly_reflect, "cron", day_of_week="sun", hour=3, minute=17, id="reflect", max_instances=1, coalesce=True)
    _scheduler.start()
    log.info("Scheduler đã chạy (quét mỗi %.1fh nếu bật trong Settings)", s.scan_interval_hours)


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
