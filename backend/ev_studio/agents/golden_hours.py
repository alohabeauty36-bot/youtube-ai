"""Agent Giờ vàng (thuộc Ban Tăng trưởng): chọn giờ TỰ CÔNG KHAI video sao cho video lên đúng lúc khán giả xem nhiều nhất.

Chủ kênh 30/11/2026: "bổ sung tính năng agent nghiên cứu giờ vàng để public video trên kênh".

Agent tự nghiên cứu từ 3 nguồn, nguồn sau càng nhiều dữ liệu thì càng được tin hơn nguồn trước:
1. Khung giờ tham khảo cho khán giả Việt Nam (dùng khi kênh còn ít dữ liệu): video dài được xem nhiều nhất buổi tối
   (19–22 giờ), tiếp theo là giờ nghỉ trưa (11–13 giờ); cuối tuần ban ngày xem nhiều hơn ngày thường.
2. Lượt xem kênh theo ngày (ChannelMetricDay, 8 tuần gần nhất, YouTube Analytics — chỉ đọc) → ngày nào trong tuần
   khán giả xem nhiều hơn mức trung bình.
3. Hiệu suất từng video (VideoMetric) theo GIỜ CÔNG KHAI (giờ địa phương): video công khai ở khung giờ nào lên lượt xem
   nhanh hơn trung vị của kênh. Giờ công khai lấy từ chính app (lần tự công khai), không có thì lấy publishedAt của YouTube.
YouTube Analytics API không cho đọc "giờ khán giả online" theo từng giờ, nên app phải học từ chính video của kênh.

Video được công khai TRƯỚC giờ cao điểm `golden_lead_minutes` (mặc định 60 phút) để YouTube kịp xử lý và đề xuất.
Tin nóng không nên chờ quá lâu: điểm của một khung giờ giảm dần theo số giờ phải chờ (`FRESH_HALF_LIFE_H`), và không bao giờ
chờ quá `golden_max_wait_hours`. Hai video tự công khai cách nhau tối thiểu `golden_min_gap_hours` để không tranh lượt xem.
Agent CHỈ chọn giờ (Story.publish_after); việc công khai, nút Dừng, kiểm chứng lại vẫn do workers/autoops.py làm như cũ.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ..config import get_settings
from ..models import Channel, ChannelMetricDay, ReviewEvent, Story, VideoMetric, YouTubeUpload, now

log = logging.getLogger(__name__)
S_MODEL = "golden_hours_model"
MODEL_MAX_AGE = timedelta(hours=36)
FRESH_HALF_LIFE_H = 24.0  # chờ 24 giờ thì điểm khung giờ còn một nửa (tin nóng mất dần độ mới)
BUCKET_H = 3  # gom giờ công khai theo khung 3 tiếng để đủ mẫu
SHRINK_VIDEOS = 5.0  # cần khoảng 5 video trong một khung giờ thì dữ liệu kênh mới nặng ngang khung giờ tham khảo
SHRINK_WEEKS = 3.0
MIN_AGE_DAYS = 3  # video công khai chưa đủ 3 ngày thì chưa đánh giá
WEEKDAY_NAMES = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]

# Mức xem tương đối của khán giả Việt theo giờ (0–1), video dài. Ngày thường: tối cao nhất, trưa thứ hai.
PRIOR_WEEKDAY = [0.25, 0.12, 0.06, 0.04, 0.04, 0.08, 0.22, 0.32, 0.32, 0.32, 0.38, 0.58,
                 0.70, 0.55, 0.42, 0.42, 0.48, 0.58, 0.70, 0.85, 1.00, 1.00, 0.85, 0.55]
# Cuối tuần: dậy muộn hơn, ban ngày xem nhiều hơn, tối vẫn cao nhất.
PRIOR_WEEKEND = [0.30, 0.15, 0.07, 0.04, 0.04, 0.05, 0.12, 0.22, 0.35, 0.48, 0.58, 0.66,
                 0.72, 0.64, 0.60, 0.60, 0.62, 0.66, 0.74, 0.88, 1.00, 1.00, 0.86, 0.58]


def _tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _get(db, key, default=None):
    from ..workers.jobs import get_setting

    return get_setting(db, key, default)


def _set(db, key, value):
    from ..workers.jobs import set_setting

    set_setting(db, key, value)


def bucket_of(hour: int) -> int:
    return (hour // BUCKET_H) * BUCKET_H


def _bucket_label(b: int) -> str:
    return f"{b:02d}:00–{b + BUCKET_H - 1:02d}:59"


# ------------------------------------------------------------------ nghiên cứu (học từ dữ liệu kênh)

def _publish_times(db, channel_yt_id: str | None) -> dict[str, datetime]:
    """video_id → giờ công khai. Ưu tiên giờ app tự công khai (ReviewEvent auto_published), rồi publishedAt của YouTube."""
    out: dict[str, datetime] = {}
    q = (select(YouTubeUpload.youtube_video_id, ReviewEvent.created_at)
         .join(ReviewEvent, ReviewEvent.story_id == YouTubeUpload.story_id)
         .where(ReviewEvent.action == "auto_published", YouTubeUpload.youtube_video_id.is_not(None)))
    for vid, at in db.execute(q):
        out.setdefault(vid, _aware(at))
    mq = select(VideoMetric.youtube_video_id, VideoMetric.published_at).where(VideoMetric.published_at.is_not(None))
    if channel_yt_id:
        mq = mq.where(VideoMetric.channel_id == channel_yt_id)
    for vid, at in db.execute(mq):
        out.setdefault(vid, _aware(at))
    return out


def _video_signal(db, channel_yt_id: str | None, tz: ZoneInfo) -> tuple[dict[int, dict], int, list[dict]]:
    """Mỗi khung giờ công khai → hệ số (so với trung vị kênh), số video. Chỉ số = lượt xem / số ngày đã công khai (tối đa 28)."""
    pub = _publish_times(db, channel_yt_id)
    q = select(VideoMetric)
    if channel_yt_id:
        q = q.where(VideoMetric.channel_id == channel_yt_id)
    rows = []
    for m in db.scalars(q):
        at = pub.get(m.youtube_video_id) or _aware(m.published_at)
        if at is None or (m.privacy and m.privacy != "public"):
            continue
        try:
            end = date.fromisoformat(m.period_end)
        except (TypeError, ValueError):
            continue
        local = at.astimezone(tz)
        age = (end - local.date()).days + 1
        if age < MIN_AGE_DAYS:
            continue
        rate = (m.views or 0) / min(age, 28)
        rows.append({"video_id": m.youtube_video_id, "title": m.title, "hour": local.hour, "weekday": local.weekday(),
                     "rate": rate, "published_local": local.strftime("%H:%M %d/%m/%Y")})
    rates = [r["rate"] for r in rows if r["rate"] > 0]
    if len(rates) < 3:
        return {}, len(rows), rows
    med = median(rates)
    by: dict[int, list[float]] = {}
    for r in rows:
        ratio = max(r["rate"], 0.05 * med) / med  # video gần như 0 lượt xem không kéo cả khung giờ xuống quá sâu
        r["ratio"] = round(ratio, 2)
        by.setdefault(bucket_of(r["hour"]), []).append(math.log(ratio))
    out = {}
    for b, logs in by.items():
        n = len(logs)
        w = n / (n + SHRINK_VIDEOS)
        factor = math.exp(w * (sum(logs) / n))
        out[b] = {"factor": round(min(2.0, max(0.5, factor)), 3), "videos": n, "trust": round(w, 2)}
    return out, len(rows), rows


def _weekday_signal(db, channel_yt_id: str | None, today: date) -> tuple[list[float], int]:
    """Hệ số theo thứ trong tuần từ lượt xem kênh 8 tuần gần nhất (co về 1 khi ít tuần dữ liệu)."""
    start = (today - timedelta(days=56)).isoformat()
    q = select(ChannelMetricDay.day, ChannelMetricDay.views).where(ChannelMetricDay.day >= start)
    if channel_yt_id:
        q = q.where(ChannelMetricDay.channel_id == channel_yt_id)
    by: dict[int, list[int]] = {i: [] for i in range(7)}
    for d, v in db.execute(q):
        try:
            by[date.fromisoformat(d).weekday()].append(v or 0)
        except (TypeError, ValueError):
            continue
    days = sum(len(x) for x in by.values())
    total = sum(sum(x) for x in by.values())
    if days < 14 or total <= 0:
        return [1.0] * 7, days
    mean_all = total / days
    out = []
    for i in range(7):
        vals = by[i]
        if not vals:
            out.append(1.0)
            continue
        w = len(vals) / (len(vals) + SHRINK_WEEKS)
        raw = (sum(vals) / len(vals)) / mean_all
        out.append(round(min(1.3, max(0.7, 1 + w * (raw - 1))), 3))
    return out, days


def learn(db, actor: str = "system", today: date | None = None) -> dict:
    """Nghiên cứu giờ vàng từ dữ liệu kênh, lưu kết quả (AppSetting) để chọn giờ công khai và hiện trên trang Tăng trưởng."""
    s = get_settings()
    tz = _tz()
    today = today or now().astimezone(tz).date()
    ch = db.scalar(select(Channel).where(Channel.selected.is_(True)))
    yt_id = ch.youtube_channel_id if ch else None
    hour_sig, n_videos, rows = _video_signal(db, yt_id, tz)
    wd, n_days = _weekday_signal(db, yt_id, today)
    lead_h = max(0, int(s.golden_lead_minutes)) / 60

    def publish_curve(prior: list[float]) -> list[float]:
        # giờ CÔNG KHAI tốt = giờ khán giả xem nhiều sau đó `lead` phút (YouTube cần thời gian xử lý, đề xuất)
        out = []
        for h in range(24):
            t = h + lead_h
            lo, frac = int(math.floor(t)) % 24, t - math.floor(t)
            aud = prior[lo] * (1 - frac) + prior[(lo + 1) % 24] * frac
            out.append(aud * hour_sig.get(bucket_of(h), {}).get("factor", 1.0))
        return out

    weekday_curve, weekend_curve = publish_curve(PRIOR_WEEKDAY), publish_curve(PRIOR_WEEKEND)
    top = max(max(weekday_curve), max(weekend_curve), 1e-9)
    days = []
    for i in range(7):
        base = weekend_curve if i >= 5 else weekday_curve
        days.append([round(100 * v * wd[i] / (top * max(wd)), 1) for v in base])
    best = sorted(((days[d][h], d, h) for d in range(7) for h in range(24)), reverse=True)
    best_by_type = {}
    for label, idx in (("weekday", range(5)), ("weekend", range(5, 7))):
        avg = [sum(days[d][h] for d in idx) / len(idx) for h in range(24)]
        best_by_type[label] = sorted(range(24), key=lambda h: -avg[h])[:3]
    notes = []
    if n_videos < 3:
        notes.append(f"Kênh mới có {n_videos} video công khai đủ {MIN_AGE_DAYS} ngày để đánh giá: đang dùng khung giờ tham khảo cho "
                     "khán giả Việt Nam (tối 19–22 giờ, trưa 11–13 giờ). Càng nhiều video, agent càng theo đúng khán giả của kênh.")
    else:
        strong = sorted(hour_sig.items(), key=lambda kv: -kv[1]["factor"])
        if strong:
            b, x = strong[0]
            notes.append(f"Video công khai khung {_bucket_label(b)} lên lượt xem gấp {x['factor']:.2f} lần trung vị kênh "
                         f"({x['videos']} video, mức tin cậy {int(x['trust'] * 100)}%).")
        if len(strong) > 1 and strong[-1][1]["factor"] < 0.95:
            b, x = strong[-1]
            notes.append(f"Khung {_bucket_label(b)} yếu nhất: {x['factor']:.2f} lần trung vị ({x['videos']} video).")
    if n_days >= 14:
        hi = max(range(7), key=lambda i: wd[i])
        lo = min(range(7), key=lambda i: wd[i])
        if wd[hi] - wd[lo] >= 0.05:
            notes.append(f"Theo lượt xem kênh {n_days} ngày gần nhất: {WEEKDAY_NAMES[hi]} xem nhiều nhất, {WEEKDAY_NAMES[lo]} ít nhất.")
    else:
        notes.append("Chưa đủ 14 ngày số liệu kênh từ YouTube Analytics nên chưa chỉnh theo thứ trong tuần.")
    model = {
        "at": now().isoformat(), "actor": actor, "lead_minutes": int(s.golden_lead_minutes), "days": days,
        "best": [{"weekday": d, "hour": h, "score": sc} for sc, d, h in best[:5]],
        "best_by_type": best_by_type, "hour_factors": {str(b): v for b, v in sorted(hour_sig.items())},
        "weekday_factors": wd, "videos_used": n_videos, "metric_days": n_days, "notes": notes,
        "videos": sorted(rows, key=lambda r: -r.get("ratio", 0))[:30],
        "is_demo": bool(ch and ch.is_demo) or s.is_demo,
    }
    _set(db, S_MODEL, model)
    db.commit()
    log.info("Giờ vàng: học từ %s video, %s ngày số liệu kênh", n_videos, n_days)
    return model


def model(db) -> dict:
    """Kết quả nghiên cứu gần nhất; cũ quá 36 giờ (hoặc đổi số phút công khai sớm) thì nghiên cứu lại."""
    m = _get(db, S_MODEL)
    fresh = False
    if m and m.get("days"):
        try:
            fresh = now() - _aware(datetime.fromisoformat(m["at"])) < MODEL_MAX_AGE
        except (KeyError, ValueError):
            fresh = False
        fresh = fresh and m.get("lead_minutes") == int(get_settings().golden_lead_minutes)
    return m if fresh else learn(db)


# ------------------------------------------------------------------ chọn giờ công khai

def slot_score(m: dict, local: datetime) -> float:
    return float(m["days"][local.weekday()][local.hour])


def _taken(db, exclude_story_id: str | None) -> list[datetime]:
    """Giờ công khai đã hẹn (hoặc vừa công khai) của các video khác, để giãn cách."""
    lo = now() - timedelta(hours=24)
    q = select(Story.publish_after).where(Story.publish_after.is_not(None), Story.publish_after >= lo)
    if exclude_story_id:
        q = q.where(Story.id != exclude_story_id)
    return [_aware(x) for (x,) in db.execute(q)]


def pick_slot(db, earliest: datetime, exclude_story_id: str | None = None) -> tuple[datetime, dict]:
    """Giờ công khai tốt nhất từ `earliest` tới `earliest + golden_max_wait_hours`. Trả về (giờ UTC, lý do)."""
    s = get_settings()
    tz = _tz()
    m = model(db)
    earliest = _aware(earliest)
    gap = timedelta(hours=max(0, int(s.golden_min_gap_hours)))
    taken = _taken(db, exclude_story_id) if gap else []
    horizon = timedelta(hours=max(1, int(s.golden_max_wait_hours)))
    cands = [earliest]
    t = earliest.astimezone(tz).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    while t <= earliest + horizon:
        cands.append(t.astimezone(timezone.utc))
        t += timedelta(hours=1)
    best = None
    for c in cands:
        if any(abs(c - x) < gap for x in taken):
            continue
        local = c.astimezone(tz)
        wait_h = (c - earliest).total_seconds() / 3600
        value = slot_score(m, local) * 0.5 ** (wait_h / FRESH_HALF_LIFE_H)
        if best is None or value > best[0] + 1e-9:
            best = (value, c, local, wait_h)
    if best is None:  # khung nào cũng sát video khác → giờ sớm nhất (vẫn còn nút Dừng)
        local = earliest.astimezone(tz)
        return earliest, {"score": slot_score(m, local), "wait_hours": 0.0, "reason": "Không còn khung trống cách đủ giãn cách"}
    _, c, local, wait_h = best
    reason = (f"Giờ vàng {local.strftime('%H:%M')} {WEEKDAY_NAMES[local.weekday()]}: điểm {slot_score(m, local):.0f}/100"
              + (f", chờ thêm {wait_h:.1f} giờ" if wait_h >= 0.5 else ""))
    return c, {"score": slot_score(m, local), "wait_hours": round(wait_h, 2), "reason": reason}


def overview(db) -> dict:
    """Cho trang Tăng trưởng: kết quả nghiên cứu, giờ sẽ chọn nếu một video xong bây giờ, các video đang hẹn giờ."""
    s = get_settings()
    m = model(db)
    tz = _tz()
    earliest = now() + timedelta(minutes=max(0, int(s.auto_publish_delay_minutes)))
    nxt, why = pick_slot(db, earliest)
    up = [{"story_id": st.id, "topic": st.topic, "publish_after": _aware(st.publish_after).isoformat(),
           "local": _aware(st.publish_after).astimezone(tz).strftime("%H:%M %d/%m"), "hold": st.publish_hold}
          for st in db.scalars(select(Story).where(Story.publish_after.is_not(None), Story.publish_after >= now(),
                                                   Story.state.in_(["EDITOR_REVIEW", "APPROVED_PRIVATE"]))
                               .order_by(Story.publish_after))]
    return {"model": m, "next_if_now": {"at": nxt.isoformat(), "local": nxt.astimezone(tz).strftime("%H:%M %d/%m"), **why},
            "scheduled": up, "weekday_names": WEEKDAY_NAMES,
            "config": {k: getattr(s, k) for k in ("golden_hours_enabled", "golden_lead_minutes", "golden_max_wait_hours",
                                                  "golden_min_gap_hours", "full_auto", "auto_publish_delay_minutes")}}
