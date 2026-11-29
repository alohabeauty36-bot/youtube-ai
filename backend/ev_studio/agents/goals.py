"""Mục tiêu & tiến độ: chỉ tiêu rõ ràng theo ngày / tuần / tháng, đo bằng số liệu thật, chỉ ra điểm nghẽn.

Chủ kênh 29/11/2026: "kênh đang đi chậm, không đúng tiến độ 3 video trên ngày. Đặt mục tiêu rõ ràng, dựa vào tình hình kênh
để đạt chỉ tiêu KPI."

- Video "xong" = đã tải lên YouTube và YouTube xác nhận (YouTubeUpload.verified_at) — không phải "đã bắt đầu".
- Chỉ tiêu ngày = chỉ tiêu của chủ kênh (stories_per_day, mặc định 3), Ban Tăng trưởng chỉ được nâng (growth.effective_stories_per_day).
- Video hỏng hoặc phải chờ chủ kênh KHÔNG chiếm suất trong ngày: Autopilot mở tin khác để bù (alive_started_today).
- Mục tiêu kênh (lượt xem, doanh thu, YPP) lấy từ lần chạy gần nhất của Ban Tăng trưởng (số liệu YouTube Analytics).
Mọi con số ở đây đọc từ DB; không gọi AI, không tốn tiền.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from ..config import get_settings
from ..models import ChannelMetricDay, GrowthPlan, Job, NewsItem, Source, Story, YouTubeUpload, now
from ..state_machine import StoryState as S

DONE = {S.UPLOADED_PRIVATE.value, S.TELEGRAM_NOTIFIED.value, S.EDITOR_REVIEW.value, S.APPROVED_PRIVATE.value,
        S.PUBLISHED_MANUALLY_OBSERVED.value, S.PUBLISHED_AUTO.value}
PUBLISHED = {S.PUBLISHED_MANUALLY_OBSERVED.value, S.PUBLISHED_AUTO.value}
DEAD = {S.REJECTED.value, S.FAILED_PERMANENT.value}
WAITING = {S.NEEDS_REVIEW.value, S.FAILED_RETRYABLE.value, S.REVISION_REQUESTED.value}
PRODUCTION_END_HOUR = 20  # nhịp mong muốn: đủ chỉ tiêu trước 20:00 để video kịp lên trong ngày
MAX_START_FACTOR = 2  # một ngày mở tối đa 2× chỉ tiêu (bù video hỏng) — vẫn trong trần ngân sách của Ban Tài chính


def _tz():
    return ZoneInfo(get_settings().timezone)


def day_bounds(day=None) -> tuple[datetime, datetime]:
    tz = _tz()
    d = day or datetime.now(tz).date()
    start = datetime.combine(d, datetime.min.time(), tz).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)  # SQLite trả giờ không kèm múi (đã lưu theo UTC)


def is_dead(st: Story) -> bool:
    """Video không còn tự chạy tiếp được: bị loại, hỏng hẳn, đã giao chủ kênh, hoặc đang dừng mà Tự xử lý lỗi tắt."""
    from ..workers.autoops import heal_on, needs_owner

    if st.state in DEAD or needs_owner(st):
        return True
    return st.state in WAITING and not heal_on()


def _started(db, start: datetime, end: datetime) -> list[Story]:
    return list(db.scalars(select(Story).where(Story.created_at >= start, Story.created_at < end, Story.parent_story_id.is_(None))))


def alive_started_today(db) -> tuple[int, int]:
    """(số tin mở hôm nay còn sống hoặc đã xong, tổng số tin đã mở hôm nay). Budget dùng số đầu để quyết định có mở tin nữa không."""
    start, end = day_bounds()
    rows = _started(db, start, end)
    return sum(1 for st in rows if not is_dead(st)), len(rows)


def done_between(db, start: datetime, end: datetime) -> int:
    return int(db.scalar(select(func.count(func.distinct(YouTubeUpload.story_id))).where(
        YouTubeUpload.verified_at >= start, YouTubeUpload.verified_at < end)) or 0)


def in_progress(db) -> list[Story]:
    """Video đang chạy (chưa xong, chưa chết), mở trong 3 ngày gần nhất."""
    since = now() - timedelta(days=3)
    rows = db.scalars(select(Story).where(Story.created_at >= since, Story.state.not_in(DONE | DEAD)))
    return [st for st in rows if not is_dead(st)]


def _avg_pipeline_hours(db) -> float | None:
    """Thời gian máy chạy trung bình cho một video (tổng thời lượng job), 10 video xong gần nhất."""
    sids = [sid for (sid,) in db.execute(select(YouTubeUpload.story_id).where(YouTubeUpload.verified_at.is_not(None))
                                         .order_by(YouTubeUpload.verified_at.desc()).limit(10))]
    if not sids:
        return None
    rows = db.execute(select(Job.story_id, func.sum(Job.duration_seconds)).where(Job.story_id.in_(sids))
                      .group_by(Job.story_id)).all()
    vals = [float(v) for _, v in rows if v]
    return round(sum(vals) / len(vals) / 3600, 2) if vals else None


def _news_supply(db) -> dict:
    s = get_settings()
    used = select(Story.news_item_id).where(Story.news_item_id.is_not(None))
    base = select(func.count(NewsItem.id)).where(NewsItem.status == "shortlist", NewsItem.id.not_in(used))
    last = db.scalar(select(func.max(Source.last_fetched_at)))
    return {"ready_autopilot": int(db.scalar(base.where(NewsItem.score >= s.score_autopilot)) or 0),
            "ready_shortlist": int(db.scalar(base.where(NewsItem.score >= s.score_shortlist)) or 0),
            "score_autopilot": s.score_autopilot, "score_shortlist": s.score_shortlist,
            "last_scan_at": last.isoformat() if last else None}


def _ypp(db, channel_id: str | None, plan_status: dict) -> dict | None:
    y = (plan_status or {}).get("ypp") or {}
    if not channel_id or not y:
        return None
    days = list(db.scalars(select(ChannelMetricDay).where(ChannelMetricDay.channel_id == channel_id)
                           .order_by(ChannelMetricDay.day.desc()).limit(28)))
    subs_rate = sum(d.subs_gained - d.subs_lost for d in days) / len(days) if days else 0.0
    hours_rate = sum(d.watch_minutes for d in days) / 60 / len(days) if days else 0.0
    subs, hours = y.get("subscribers"), y.get("watch_hours_365")
    need_s = max(0, y["subscribers_needed"] - subs) if subs is not None else None
    need_h = max(0.0, y["watch_hours_needed"] - hours) if hours is not None else None

    def eta(need, rate):
        if need is None:
            return None
        if need <= 0:
            return 0
        return math.ceil(need / rate) if rate > 0 else None

    return {"subscribers": subs, "subscribers_needed": y["subscribers_needed"], "subscribers_left": need_s,
            "subs_per_day": round(subs_rate, 1), "eta_days_subs": eta(need_s, subs_rate),
            "watch_hours": hours, "watch_hours_needed": y["watch_hours_needed"],
            "watch_hours_left": round(need_h, 1) if need_h is not None else None,
            "hours_per_day": round(hours_rate, 1), "eta_days_hours": eta(need_h, hours_rate)}


def status(db) -> dict:
    """Bảng mục tiêu: chỉ tiêu + đã đạt + còn thiếu + đúng/chậm tiến độ + điểm nghẽn (kèm cách sửa)."""
    from ..models import Channel
    from ..workers.autoops import full_auto, is_on, needs_owner
    from .growth import effective_stories_per_day, owner_floor

    s = get_settings()
    tz = _tz()
    local = datetime.now(tz)
    today = local.date()
    target = effective_stories_per_day(db)
    floor = owner_floor()
    t0, t1 = day_bounds(today)
    done_today = done_between(db, t0, t1)
    alive, started = alive_started_today(db)
    running = in_progress(db)
    owner_wait = [st for st in db.scalars(select(Story).where(Story.created_at >= now() - timedelta(days=14),
                                                              Story.state.not_in(DONE | DEAD))) if needs_owner(st)]
    frac = min(1.0, (local.hour + local.minute / 60) / PRODUCTION_END_HOUR)
    expected_now = math.floor(target * frac + 1e-9)
    # 7 ngày gần nhất
    week = []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        a, b = day_bounds(d)
        week.append({"day": d.isoformat(), "done": done_between(db, a, b), "target": target})
    week_done = sum(w["done"] for w in week)
    # tháng
    m0 = today.replace(day=1)
    dim = (m0.replace(month=m0.month % 12 + 1, year=m0.year + (m0.month == 12)) - m0).days
    ms, _ = day_bounds(m0)
    month_done = done_between(db, ms, t1)
    month_target = target * dim
    days_left = dim - today.day + 1
    need_per_day = math.ceil(max(0, month_target - month_done) / max(1, days_left))
    published_month = int(db.scalar(select(func.count(Story.id)).where(Story.state.in_(PUBLISHED), Story.updated_at >= ms)) or 0)
    waiting_publish = int(db.scalar(select(func.count(Story.id)).where(
        Story.state.in_([S.EDITOR_REVIEW.value, S.APPROVED_PRIVATE.value]))) or 0)
    from ..workers.autoops import LOCKED_MSG

    locked = sum(1 for st in db.scalars(select(Story).where(Story.state.in_([S.EDITOR_REVIEW.value, S.APPROVED_PRIVATE.value])))
                 if LOCKED_MSG in (st.blockers or []))
    ch = db.scalar(select(Channel).where(Channel.selected.is_(True)))
    plan = db.scalar(select(GrowthPlan).order_by(GrowthPlan.at.desc()))
    ps = (plan.status or {}) if plan else {}
    supply = _news_supply(db)
    hours = _avg_pipeline_hours(db)
    capacity = math.floor(24 * max(1, s.job_concurrency) / hours) if hours else None

    from .growth import _affordable_per_day

    afford, bst = _affordable_per_day(db)

    # ---------------- điểm nghẽn (theo thứ tự nặng → nhẹ)
    issues: list[dict] = []

    def add(key, level, title, detail, href=None, action=None):
        issues.append({"key": key, "level": level, "title": title, "detail": detail, "href": href, "action": action})

    if ch is None:
        add("channel", "block", "Chưa chọn kênh YouTube đích", "App không có nơi để tải video lên.", "/settings/#youtube")
    if not is_on(db, "autopilot_enabled"):
        add("autopilot", "block", "Autopilot đang tắt — app không tự làm video",
            "Bật Autopilot ở Bảng điều khiển (hoặc bật Tự động hoàn toàn) để app tự chọn tin và làm đủ chỉ tiêu mỗi ngày.", "/",
            "autopilot_on")
    if not is_on(db, "scan_schedule_enabled"):
        add("scan", "block", "Lịch quét tin đang tắt", "Không quét tin thì Autopilot không có tin mới để làm.", "/", "scan_on")
    remaining_today = max(0, target - alive)
    if remaining_today and supply["ready_shortlist"] < remaining_today:
        add("news", "block" if supply["ready_shortlist"] == 0 else "warn",
            f"Thiếu tin đủ điểm: còn {supply['ready_shortlist']} tin chưa làm, hôm nay cần thêm {remaining_today}",
            f"Tin ≥ {supply['score_autopilot']} điểm: {supply['ready_autopilot']}; ≥ {supply['score_shortlist']} điểm: "
            f"{supply['ready_shortlist']}. Khi chậm tiến độ Autopilot đã tự lấy tin từ {supply['score_shortlist']} điểm. "
            "Thêm nguồn tin RSS hoặc hạ ngưỡng điểm ở Thiết lập.", "/settings/#editorial")
    elif remaining_today and supply["ready_autopilot"] < remaining_today:
        add("news_relaxed", "info", f"Chỉ còn {supply['ready_autopilot']} tin ≥ {supply['score_autopilot']} điểm",
            f"Đang chậm tiến độ nên Autopilot lấy thêm tin từ {supply['score_shortlist']} điểm để đủ chỉ tiêu.")
    if afford < target:
        need_usd = round(target * (bst.get("avg_story_usd") or 0.3) * dim / (1 - s.budget_safety_margin), 0)
        add("budget", "block" if afford == 0 else "warn", f"Ngân sách AI chỉ đủ ~{afford} video/ngày (chỉ tiêu {target})",
            f"Còn ${bst['remaining_month_usd']:.2f} cho {bst['days_left']} ngày, ~${bst['avg_story_usd'] or 0:.2f}/video. "
            f"Để đủ {target} video/ngày cả tháng cần trần ~${need_usd:.0f}/tháng (hiện ${s.budget_monthly_usd:.0f}).",
            "/settings/#budget")
    if math.ceil(s.max_videos_per_week / 7) < target:
        add("week_cap", "block", f"Trần {s.max_videos_per_week} video/tuần thấp hơn chỉ tiêu",
            f"Chỉ tiêu {target}/ngày cần {target * 7} video/tuần.", "/settings/#editorial")
    if capacity is not None and capacity < target:
        add("capacity", "warn", f"Máy dựng chậm: mỗi video ~{hours:.1f} giờ → tối đa ~{capacity} video/ngày",
            f"Đang chạy {s.job_concurrency} video song song. Giọng đọc VieNeu trên CPU thường là bước lâu nhất: dùng server GPU "
            "(vieneu_http) hoặc tăng 'Số job chạy song song' nếu máy còn khoẻ.", "/settings/#tts")
    if owner_wait:
        add("owner_wait", "warn", f"{len(owner_wait)} video đang chờ bạn xử lý",
            "App đã tự sửa tối đa số lần nhưng chưa được (thường thiếu key / kết nối). Mỗi video chờ là một suất bị mất.",
            "/stories/")
    from ..services import web_claude

    web_wait = web_claude.waiting(db)
    if web_wait:
        add("claude_web", "warn", f"{len(web_wait)} video chờ bạn dán bài từ Claude web",
            "Kịch bản đang viết bằng Claude trên web: sao chép prompt, dán vào claude.ai rồi dán câu trả lời lại "
            "(hoặc gửi cho bot Telegram). Video chưa dán bài thì chưa dựng được.", "/claude-web/")
    if locked:
        add("locked", "block", f"{locked} video bị YouTube giữ RIÊNG TƯ",
            "Project Google Cloud chưa qua audit nên video tải lên bằng API bị khoá riêng tư — video không có lượt xem. "
            "Nộp đơn audit theo docs/youtube-api-audit.md.", "/settings/#youtube")
    elif waiting_publish and not full_auto():
        add("publish", "warn", f"{waiting_publish} video riêng tư chờ bạn công khai",
            "Video riêng tư không có lượt xem, không có doanh thu. Duyệt rồi công khai trên YouTube Studio, "
            "hoặc bật Tự động hoàn toàn để app tự công khai sau thời gian chờ.", "/stories/")
    if not ps.get("kpi_set"):
        add("kpi", "info", "Chưa đặt KPI doanh thu tháng",
            "Đặt KPI để Ban Tăng trưởng tính số lượt xem và số video cần mỗi ngày.", "/settings/#growth")

    # ---------------- mục tiêu rõ ràng
    from .ref_channels import has_open_topics, today_mix

    mix = today_mix(db)
    hot_q = min(target, int(s.hot_news_per_day)) if has_open_topics(db) else target
    goals = [
        {"key": "today", "label": "Hôm nay", "unit": "video tải lên", "target": target, "done": done_today,
         "mix": {**mix, "hot_target": hot_q, "ref_target": target - hot_q},
         "expected_now": expected_now, "in_progress": len([st for st in running if _aware(st.created_at) >= t0]),
         "status": "done" if done_today >= target else ("on_track" if done_today + len(running) >= expected_now else "behind"),
         "note": f"Nhịp: {expected_now}/{target} video trước {local.strftime('%H:%M')}, đủ {target} trước {PRODUCTION_END_HOUR}:00."},
        {"key": "week", "label": "7 ngày gần nhất", "unit": "video", "target": target * 7, "done": week_done,
         "status": "done" if week_done >= target * 7 else ("on_track" if week_done >= target * 6 else "behind")},
        {"key": "month", "label": f"Tháng {today.month}/{today.year}", "unit": "video", "target": month_target, "done": month_done,
         "need_per_day": need_per_day, "days_left": days_left,
         "status": "done" if month_done >= month_target else ("on_track" if need_per_day <= target else "behind"),
         "note": f"Còn {days_left} ngày, cần {need_per_day} video/ngày để đủ {month_target} video cả tháng."},
        {"key": "published", "label": f"Đã công khai tháng {today.month}", "unit": "video", "target": month_done or None,
         "done": published_month, "status": "on_track" if not waiting_publish else "behind",
         "note": f"{waiting_publish} video riêng tư đang chờ công khai." if waiting_publish else None},
    ]
    if ps.get("required_views_per_day"):
        v_now, v_need = ps.get("views_per_day_7d") or 0, ps["required_views_per_day"]
        goals.append({"key": "views", "label": "Lượt xem mỗi ngày (theo KPI)", "unit": "lượt/ngày", "target": v_need, "done": v_now,
                      "status": "on_track" if v_now >= v_need else "behind",
                      "note": f"RPM ${ps.get('rpm_usd')}, mỗi video mới ~{ps.get('avg_views_per_new_video', 0):,} lượt xem/28 ngày."})
    if ps.get("kpi_set"):
        goals.append({"key": "revenue", "label": f"Doanh thu tháng {today.month} (KPI)", "unit": "USD", "target": ps.get("kpi_usd"),
                      "done": ps.get("mtd_usd"), "projected": ps.get("projected_usd"),
                      "status": "on_track" if (ps.get("projected_ratio") or 0) >= 1 else "behind",
                      "note": f"Dự báo cuối tháng ${ps.get('projected_usd', 0):.2f}."})
    ypp = _ypp(db, ch.youtube_channel_id if ch else None, ps)
    if ypp and ypp["subscribers"] is not None:
        goals.append({"key": "ypp_subs", "label": "Người đăng ký (điều kiện kiếm tiền)", "unit": "người", "target": ypp["subscribers_needed"],
                      "done": ypp["subscribers"], "status": "done" if not ypp["subscribers_left"] else (
                          "on_track" if ypp["eta_days_subs"] and ypp["eta_days_subs"] <= 90 else "behind"),
                      "note": f"+{ypp['subs_per_day']}/ngày" + (f", đủ sau ~{ypp['eta_days_subs']} ngày" if ypp["eta_days_subs"] else "")})
    if ypp and ypp["watch_hours"] is not None:
        goals.append({"key": "ypp_hours", "label": "Giờ xem 12 tháng (điều kiện kiếm tiền)", "unit": "giờ", "target": ypp["watch_hours_needed"],
                      "done": ypp["watch_hours"], "status": "done" if not ypp["watch_hours_left"] else (
                          "on_track" if ypp["eta_days_hours"] and ypp["eta_days_hours"] <= 120 else "behind"),
                      "note": f"+{ypp['hours_per_day']} giờ/ngày" + (f", đủ sau ~{ypp['eta_days_hours']} ngày" if ypp["eta_days_hours"] else "")})
    blocked = any(i["level"] == "block" for i in issues)
    overall = "blocked" if blocked else ("behind" if any(g["status"] == "behind" for g in goals[:3]) else "on_track")
    return {"at": now().isoformat(), "overall": overall, "target_per_day": target, "owner_target": floor,
            "growth_raised": target > floor, "goals": goals, "issues": issues, "week": week,
            "today": {"done": done_today, "started": started, "alive": alive, "running": [
                {"id": st.id, "topic": st.topic, "state": st.state} for st in running][:10]},
            "supply": supply, "pipeline_hours": hours, "capacity_per_day": capacity,
            "budget": {"afford_per_day": afford, "remaining_month_usd": bst.get("remaining_month_usd"),
                       "avg_story_usd": bst.get("avg_story_usd")}}


def behind_today(db) -> bool:
    """Còn thiếu so với chỉ tiêu hôm nay (tính cả video đang chạy)."""
    from .growth import effective_stories_per_day

    alive, started = alive_started_today(db)
    target = effective_stories_per_day(db)
    return alive < target and started < target * MAX_START_FACTOR


def telegram_summary(st: dict) -> str:
    icon = {"on_track": "✅", "behind": "⚠️", "blocked": "⛔", "done": "✅"}
    word = {"on_track": "đúng tiến độ", "behind": "CHẬM tiến độ", "blocked": "đang bị chặn"}[st["overall"]]
    lines = [f"🎯 Mục tiêu kênh — {icon.get(st['overall'], '')} {word}"]
    for g in st["goals"]:
        if g.get("target") is None:
            continue
        fmt = (lambda v: f"{v:,}") if isinstance(g["done"], int) and isinstance(g["target"], int) else str
        lines.append(f"{icon.get(g['status'], '•')} {g['label']}: {fmt(g['done'])} / {fmt(g['target'])} {g['unit']}")
    if st["issues"]:
        lines.append("\nCần xử lý:")
        lines += [f"• {i['title']}" for i in st["issues"][:5]]
    return "\n".join(lines)


def send_morning_report(db) -> bool:
    """Báo Telegram mỗi sáng (sau Ban Tăng trưởng): chỉ tiêu hôm nay + hôm qua đạt bao nhiêu + điểm nghẽn."""
    s = get_settings()
    if not s.allowed_chat_ids or s.is_demo:
        return False
    from ..providers import get_telegram

    st = status(db)
    y = st["week"][-2] if len(st["week"]) >= 2 else None
    text = telegram_summary(st)
    if y:
        text = f"Hôm qua: {y['done']}/{y['target']} video.\n" + text
    try:
        tg = get_telegram()
        for chat in sorted(s.allowed_chat_ids):
            tg.send(chat, text, [])
        return True
    except Exception:  # noqa: BLE001 — báo cáo lỗi không làm hỏng việc khác
        return False
