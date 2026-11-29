"""Agent theo dõi CTR thumbnail (thuộc Ban Tăng trưởng).

Mỗi sáng (sau Ban Tăng trưởng) hoặc khi chủ kênh bấm "Kiểm tra CTR ngay":
1. Đọc lượt hiển thị + CTR từng video app đã tải lên (services/youtube/reach.py, CHỈ ĐỌC).
2. Với mỗi video, đo CTR từ ngày SAU lần đặt thumbnail gần nhất (hoặc 28 ngày gần nhất).
3. Đủ lượt hiển thị (`thumb_ctr_min_impressions`) mà CTR < `thumb_ctr_threshold_pct` (mặc định 4%) → Phòng Đạo diễn thiết kế
   lại thumbnail (góc nhìn khác, gây tò mò, khớp từ khoá tiêu đề, không sai sự thật) và đặt lên video trên YouTube.
Giới hạn: chờ `thumb_ctr_cooldown_days` sau mỗi lần đổi, tối đa `thumb_ctr_max_changes` lần/video, `thumb_ctr_max_per_run`
video/lượt. Agent CHỈ đổi ảnh thumbnail — không đổi tiêu đề, mô tả, trạng thái riêng tư/công khai.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ..config import get_settings
from ..errors import BlockedByCredentials
from ..models import Channel, SEOVariant, Story, ThumbnailChange, YouTubeUpload, now

log = logging.getLogger(__name__)
S_LAST = "thumb_ctr_last_run"
LOOKBACK_DAYS = 28


def reach_client_for(db, channel: Channel):
    from ..providers import youtube_mode
    from ..security import decrypt_str, encrypt_str
    from ..services.youtube.client import ANALYTICS_SCOPE, credentials_from_json
    from ..services.youtube.reach import DemoReachClient, GoogleReachClient

    if youtube_mode() == "demo":
        return DemoReachClient()
    if not channel.oauth_token_encrypted:
        raise BlockedByCredentials("Kênh chưa kết nối OAuth. Vào Thiết lập → Kết nối kênh YouTube.")
    if ANALYTICS_SCOPE not in (channel.scopes or []):
        raise BlockedByCredentials("Kênh chưa cấp quyền đọc Analytics nên chưa đọc được CTR. Bấm 'Kết nối kênh YouTube' lại.")
    from google.auth.transport.requests import Request

    creds = credentials_from_json(decrypt_str(channel.oauth_token_encrypted))
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as e:  # noqa: BLE001
            raise BlockedByCredentials(f"Không làm mới được OAuth token, cần kết nối lại kênh: {type(e).__name__}") from e
        channel.oauth_token_encrypted = encrypt_str(creds.to_json())
        channel.token_refreshed_at = now()
    return GoogleReachClient(creds)


def _title(db, story: Story) -> str:
    v = db.scalar(select(SEOVariant).where(SEOVariant.story_id == story.id).order_by(SEOVariant.created_at.desc()))
    return v.selected_title if v else story.topic


def _last_set(db, video_id: str) -> ThumbnailChange | None:
    return db.scalar(select(ThumbnailChange).where(ThumbnailChange.youtube_video_id == video_id, ThumbnailChange.uploaded.is_(True))
                     .order_by(ThumbnailChange.at.desc(), ThumbnailChange.id.desc()))


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _notify(db, items: list[dict]) -> None:
    """Báo Telegram (nếu có) các video vừa được đổi thumbnail. Lỗi gửi không làm hỏng lượt chạy."""
    s = get_settings()
    if not items or not s.allowed_chat_ids or s.is_demo:
        return
    from ..providers import get_telegram

    try:
        tg = get_telegram()
        for it in items:
            text = (f"🖼 Agent CTR đã đổi thumbnail\n{it['title']}\nCTR {it['ctr_pct']}% trên {it['impressions']:,} lượt hiển thị "
                    f"(ngưỡng {s.thumb_ctr_threshold_pct}%).\nChữ mới: {it.get('headline')}\n"
                    f"https://studio.youtube.com/video/{it['video_id']}/edit")
            for chat in sorted(s.allowed_chat_ids):
                tg.send(chat, text, [], Path(it["path"]) if it.get("path") else None)
    except Exception as e:  # noqa: BLE001
        log.info("Không gửi được Telegram báo đổi thumbnail: %s", e)


def ctr_watch(db, actor: str = "scheduler", reach=None, p=None, today: date | None = None) -> dict:
    from ..services import thumbnail_refresh as tr
    from ..services.youtube.reach import window
    from ..workers.jobs import set_setting

    s = get_settings()
    today = today or datetime.now(ZoneInfo(s.timezone)).date()
    thr, min_imp = float(s.thumb_ctr_threshold_pct), int(s.thumb_ctr_min_impressions)
    out = {"at": now().isoformat(), "actor": actor, "threshold_pct": thr, "min_impressions": min_imp, "enabled": s.thumb_ctr_watch,
           "videos": [], "changed": 0, "source": None, "notes": [], "error": None}
    ch = db.scalar(select(Channel).where(Channel.selected.is_(True)))
    if ch is None:
        out["error"] = "Chưa chọn kênh đích"
        set_setting(db, S_LAST, out)
        db.commit()
        return out
    ups = [(u, st) for u, st in db.execute(select(YouTubeUpload, Story).join(Story, Story.id == YouTubeUpload.story_id).where(
        YouTubeUpload.channel_id == ch.id, YouTubeUpload.youtube_video_id.is_not(None)))]
    vids = [u.youtube_video_id for u, _ in ups]
    start = today - timedelta(days=LOOKBACK_DAYS)
    out["is_demo"] = ch.is_demo
    try:
        reach = reach or reach_client_for(db, ch)
        info = reach.sync(db, ch.youtube_channel_id, vids, start, today)
        out["source"], out["notes"] = info.get("source"), info.get("notes") or []
        db.commit()
    except BlockedByCredentials as e:
        out["error"] = str(e)
    except Exception as e:  # noqa: BLE001 — API lỗi: vẫn đánh giá trên số liệu đã lưu
        log.warning("Agent CTR: đọc số liệu lỗi: %s", e, extra={"evcs_source": "pipeline"})
        out["error"] = f"Đọc số liệu CTR lỗi: {type(e).__name__}: {e}"
    changed: list[dict] = []
    for up, st in ups:
        vid = up.youtube_video_id
        last = _last_set(db, vid)
        since = max(start, (_aware(last.at).date() + timedelta(days=1)) if last else start)
        m = window(db, ch.youtube_channel_id, vid, since, today)
        row = {"story_id": st.id, "video_id": vid, "title": _title(db, st), "since": since.isoformat(),
               "impressions": m["impressions"], "ctr_pct": m["ctr_pct"], "agent_changes": tr.agent_changes(db, vid),
               "last_change_at": last.at.isoformat() if last else None}
        days_since = (today - _aware(last.at).date()).days if last else None
        if m["impressions"] < min_imp or m["ctr_pct"] is None:
            row["status"], row["note"] = "wait", f"Mới {m['impressions']:,}/{min_imp:,} lượt hiển thị — chưa đủ để đánh giá"
        elif m["ctr_pct"] >= thr:
            row["status"], row["note"] = "ok", f"CTR {m['ctr_pct']}% ≥ {thr}%"
        elif last and last.actor != "upload" and days_since is not None and days_since < s.thumb_ctr_cooldown_days:
            row["status"], row["note"] = "cooldown", f"Vừa đổi {days_since} ngày trước, chờ đủ {s.thumb_ctr_cooldown_days} ngày"
        elif row["agent_changes"] >= s.thumb_ctr_max_changes:
            row["status"] = "owner"
            row["note"] = (f"CTR {m['ctr_pct']}% vẫn dưới {thr}% sau {row['agent_changes']} lần đổi thumbnail — nên xem lại tiêu đề "
                           "hoặc góc nội dung (agent không đổi thêm).")
        elif not s.thumb_ctr_watch:
            row["status"], row["note"] = "low", f"CTR {m['ctr_pct']}% < {thr}% (agent tự đổi đang tắt)"
        elif len(changed) >= s.thumb_ctr_max_per_run:
            row["status"], row["note"] = "queued", f"CTR {m['ctr_pct']}% < {thr}% — để lượt sau (tối đa {s.thumb_ctr_max_per_run}/lượt)"
        else:
            db.commit()  # nhả khoá ghi SQLite trước khi Phòng Đạo diễn/Ban Tài chính ghi sổ
            reason = f"CTR {m['ctr_pct']}% < {thr}% trên {m['impressions']:,} lượt hiển thị (từ {since.strftime('%d/%m')})"
            try:
                res = tr.regenerate(db, st, actor="ctr_agent", reason=reason, upload=True, ctr_pct=m["ctr_pct"],
                                    impressions=m["impressions"], p=p)
                db.commit()
            except Exception as e:  # noqa: BLE001 — một video lỗi không chặn các video khác
                db.rollback()
                row["status"], row["note"] = "error", f"Không tạo lại được thumbnail: {type(e).__name__}: {e}"
                out["videos"].append(row)
                continue
            row["headline"] = res["headline"]
            if res["uploaded"]:
                row["status"], row["note"] = "changed", reason + f" → đã đặt thumbnail mới “{res['headline']}”"
                changed.append({**row, "path": tr.on_youtube(db, st.id)})
            else:
                row["status"], row["note"] = "error", f"{reason}. Đã tạo ảnh mới nhưng chưa đặt lên YouTube: {res['upload_error']}"
                changed.append({})  # vẫn tính vào giới hạn mỗi lượt (đã tốn ảnh AI)
        out["videos"].append(row)
    out["changed"] = sum(1 for v in out["videos"] if v["status"] == "changed")
    _notify(db, [c for c in changed if c])
    order = {"changed": 0, "error": 1, "owner": 2, "low": 3, "queued": 4, "cooldown": 5, "wait": 6, "ok": 7}
    out["videos"].sort(key=lambda v: (order.get(v["status"], 9), v["ctr_pct"] if v["ctr_pct"] is not None else 99))
    set_setting(db, S_LAST, out)
    db.commit()
    return out


def last_run(db) -> dict | None:
    from ..workers.jobs import get_setting

    return get_setting(db, S_LAST)


def story_ctr(db, story_id: str) -> dict | None:
    r = last_run(db) or {}
    return next(({**v, "threshold_pct": r.get("threshold_pct"), "at": r.get("at")} for v in r.get("videos", [])
                 if v.get("story_id") == story_id), None)
