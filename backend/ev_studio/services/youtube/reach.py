"""Lượt hiển thị thumbnail + CTR (tỷ lệ nhấp) từng video — CHỈ ĐỌC.

Nguồn số liệu, theo thứ tự:
1. YouTube Analytics API (truy vấn nhanh): metrics `videoThumbnailImpressions`, `videoThumbnailImpressionsClickRate`,
   dimensions=video. Google thêm hai metric này 15/01/2026 nhưng nhiều kênh vẫn bị trả 400 → ghi nhớ "không hỗ trợ" 7 ngày.
2. YouTube Reporting API (báo cáo hằng ngày `channel_reach_basic_a1`: date, channel_id, video_id, video_thumbnail_impressions,
   video_thumbnail_impressions_ctr). Lần đầu app tạo "job" báo cáo; YouTube cần ~1–2 ngày mới có file đầu tiên. Mỗi file được
   tải một lần, lưu theo ngày vào bảng `video_reach_days`.
Cả hai chỉ cần quyền yt-analytics.readonly (đã có từ Ban Tăng trưởng).

CTR luôn quy về PHẦN TRĂM (4.2 = 4,2%). Gộp nhiều ngày: CTR = Σ(lượt hiển thị × CTR ngày) / Σ lượt hiển thị.
"""
from __future__ import annotations

import csv
import hashlib
import io
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Protocol

from sqlalchemy import select

from ...errors import BlockedByCredentials, PermanentError
from ...security import redact

log = logging.getLogger(__name__)
REACH_REPORT = "channel_reach_basic_a1"
S_JOB = "reach_reporting_job"  # {"job_id", "created_at"}
S_SEEN = "reach_reporting_seen"  # id các file báo cáo đã tải
S_TARGETED_OFF = "reach_targeted_unsupported_at"  # lần cuối Analytics API trả 400 cho metric CTR
TARGETED_RETRY = timedelta(days=7)


def to_pct(values: list[float]) -> Callable[[float], float]:
    """Tài liệu chỉ nói CTR là "percentage", không nói 4.2 hay 0.042. Nhìn cả lô số liệu để đoán thang đo:
    có giá trị > 1 → đã là phần trăm; mọi giá trị ≤ 1 và trung vị < 0.2 → tỷ lệ (nhân 100)."""
    vals = sorted(v for v in values if v is not None and v > 0)
    if not vals or vals[-1] > 1 or vals[len(vals) // 2] >= 0.2:
        return lambda v: float(v or 0)
    return lambda v: float(v or 0) * 100


def aggregate(rows: list[tuple[int, float]]) -> dict:
    """[(lượt hiển thị, CTR %)] → {impressions, ctr_pct} có trọng số."""
    imp = sum(int(i or 0) for i, _ in rows)
    clicks = sum(int(i or 0) * float(c or 0) / 100 for i, c in rows)
    return {"impressions": imp, "ctr_pct": round(clicks / imp * 100, 2) if imp else None}


class ReachClient(Protocol):
    is_demo: bool

    def sync(self, db, channel_id: str, video_ids: list[str], start: date, end: date) -> dict: ...


def _store(db, channel_id: str, rows: list[dict], is_demo: bool) -> int:
    """rows: {video, day, impressions, ctr_pct} → upsert bảng video_reach_days."""
    from ...models import VideoReachDay, now

    if not rows:
        return 0
    vids = {r["video"] for r in rows}
    days = {r["day"] for r in rows}
    existing = {(m.youtube_video_id, m.day): m for m in db.scalars(select(VideoReachDay).where(
        VideoReachDay.channel_id == channel_id, VideoReachDay.youtube_video_id.in_(vids), VideoReachDay.day.in_(days)))}
    for r in rows:
        m = existing.get((r["video"], r["day"]))
        if m is None:
            m = VideoReachDay(channel_id=channel_id, youtube_video_id=r["video"], day=r["day"])
            existing[(r["video"], r["day"])] = m
        m.impressions, m.ctr_pct, m.fetched_at, m.is_demo = int(r["impressions"] or 0), float(r["ctr_pct"] or 0), now(), is_demo
        db.add(m)
    db.flush()
    return len(rows)


def window(db, channel_id: str, video_id: str, start: date, end: date) -> dict:
    """Lượt hiển thị + CTR gộp của một video trong [start, end] từ bảng đã đồng bộ."""
    from ...models import VideoReachDay

    rows = db.execute(select(VideoReachDay.impressions, VideoReachDay.ctr_pct).where(
        VideoReachDay.channel_id == channel_id, VideoReachDay.youtube_video_id == video_id,
        VideoReachDay.day >= start.isoformat(), VideoReachDay.day <= end.isoformat())).all()
    out = aggregate([(i, c) for i, c in rows])
    out["days"] = len(rows)
    return out


# ---------------------------------------------------------------- Google


class GoogleReachClient:
    is_demo = False

    def __init__(self, credentials: Any, analytics: Any = None, reporting: Any = None, http_get: Callable[[str], bytes] | None = None):
        if analytics is None or reporting is None:
            from googleapiclient.discovery import build

            analytics = analytics or build("youtubeAnalytics", "v2", credentials=credentials, cache_discovery=False)
            reporting = reporting or build("youtubereporting", "v1", credentials=credentials, cache_discovery=False)
        self.ya, self.yr = analytics, reporting
        self.credentials = credentials
        self._http_get = http_get
        self.notes: list[str] = []

    # ---- 1. Analytics API (truy vấn theo khoảng ngày)
    def _targeted(self, video_ids: list[str], start: date, end: date) -> list[dict] | None:
        """None = API không hỗ trợ metric này cho kênh (400). Truy vấn theo từng ngày để lưu được số liệu ngày."""
        from googleapiclient.errors import HttpError

        out: list[dict] = []
        for i in range(0, len(video_ids), 200):
            chunk = video_ids[i:i + 200]
            try:
                r = self.ya.reports().query(
                    ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(),
                    metrics="videoThumbnailImpressions,videoThumbnailImpressionsClickRate", dimensions="day,video",
                    filters="video==" + ",".join(chunk), maxResults=10000).execute()
            except HttpError as e:
                if e.resp.status == 400:
                    return None
                if e.resp.status in (401, 403):
                    raise BlockedByCredentials(f"YouTube Analytics từ chối quyền đọc CTR ({e.resp.status}). Bấm 'Kết nối kênh "
                                               f"YouTube' lại: {redact(e)}") from e
                raise PermanentError(f"YouTube Analytics {e.resp.status}: {redact(e)}") from e
            cols = [h["name"] for h in r.get("columnHeaders", [])]
            for row in r.get("rows", []) or []:
                d = dict(zip(cols, row))
                out.append({"video": d["video"], "day": d["day"], "impressions": int(d.get("videoThumbnailImpressions") or 0),
                            "ctr": float(d.get("videoThumbnailImpressionsClickRate") or 0)})
        scale = to_pct([r["ctr"] for r in out])
        return [{**r, "ctr_pct": scale(r["ctr"])} for r in out]

    # ---- 2. Reporting API (file CSV hằng ngày)
    def _job_id(self, db) -> str:
        from ...workers.jobs import get_setting, set_setting
        from googleapiclient.errors import HttpError

        saved = get_setting(db, S_JOB) or {}
        try:
            jobs = self.yr.jobs().list().execute().get("jobs", []) or []
            for j in jobs:
                if j.get("reportTypeId") == REACH_REPORT:
                    if saved.get("job_id") != j["id"]:
                        set_setting(db, S_JOB, {"job_id": j["id"], "created_at": j.get("createTime")})
                    return j["id"]
            j = self.yr.jobs().create(body={"reportTypeId": REACH_REPORT, "name": "EV Studio — CTR thumbnail"}).execute()
        except HttpError as e:
            text = str(e)
            if e.resp.status == 403 and ("accessNotConfigured" in text or "SERVICE_DISABLED" in text or "has not been used" in text):
                raise BlockedByCredentials("Project Google Cloud chưa bật YouTube Reporting API (cần để đọc CTR thumbnail). Vào "
                                           "console.cloud.google.com → APIs & Services → Library → YouTube Reporting API → Enable.") from e
            if e.resp.status in (401, 403):
                raise BlockedByCredentials(f"YouTube Reporting từ chối quyền ({e.resp.status}). Kết nối kênh lại: {redact(e)}") from e
            raise PermanentError(f"YouTube Reporting {e.resp.status}: {redact(e)}") from e
        set_setting(db, S_JOB, {"job_id": j["id"], "created_at": j.get("createTime") or datetime.now(timezone.utc).isoformat()})
        self.notes.append("Đã đăng ký báo cáo CTR với YouTube (channel_reach_basic_a1). File đầu tiên thường có sau 1–2 ngày.")
        return j["id"]

    def _download(self, url: str) -> bytes:
        if self._http_get:
            return self._http_get(url)
        from google.auth.transport.requests import AuthorizedSession

        r = AuthorizedSession(self.credentials).get(url, timeout=120)
        r.raise_for_status()
        return r.content

    def _reporting(self, db, start: date) -> list[dict]:
        from ...workers.jobs import get_setting, set_setting

        job = self._job_id(db)
        seen = set(get_setting(db, S_SEEN) or [])
        after = (datetime.combine(start, datetime.min.time(), timezone.utc) - timedelta(days=3)).isoformat().replace("+00:00", "Z")
        reports, token = [], None
        while True:
            kw = {"jobId": job, "startTimeAtOrAfter": after, "pageSize": 100}
            if token:
                kw["pageToken"] = token
            r = self.yr.jobs().reports().list(**kw).execute()
            reports += r.get("reports", []) or []
            token = r.get("nextPageToken")
            if not token:
                break
        rows: list[dict] = []
        new_ids = []
        for rep in sorted(reports, key=lambda x: x.get("createTime") or ""):
            if rep["id"] in seen or not rep.get("downloadUrl"):
                continue
            raw = self._download(rep["downloadUrl"]).decode("utf-8-sig")
            for d in csv.DictReader(io.StringIO(raw)):
                day = d.get("date") or ""
                if len(day) == 8 and day.isdigit():
                    day = f"{day[:4]}-{day[4:6]}-{day[6:]}"
                rows.append({"video": d.get("video_id"), "day": day, "impressions": int(float(d.get("video_thumbnail_impressions") or 0)),
                             "ctr": float(d.get("video_thumbnail_impressions_ctr") or 0)})
            new_ids.append(rep["id"])
        if new_ids:
            set_setting(db, S_SEEN, sorted(seen | set(new_ids))[-400:])
        if not reports:
            self.notes.append("YouTube chưa tạo file báo cáo CTR nào (job mới cần 1–2 ngày).")
        scale = to_pct([r["ctr"] for r in rows])
        # một video có thể có nhiều dòng/ngày (bản sửa số liệu): giữ dòng cuối
        merged = {(r["video"], r["day"]): {**r, "ctr_pct": scale(r["ctr"])} for r in rows if r["video"]}
        return list(merged.values())

    def sync(self, db, channel_id: str, video_ids: list[str], start: date, end: date) -> dict:
        from ...workers.jobs import get_setting, set_setting

        off = get_setting(db, S_TARGETED_OFF)
        rows, source = None, None
        if not off or datetime.fromisoformat(off) < datetime.now(timezone.utc) - TARGETED_RETRY:
            rows = self._targeted(video_ids, start, end) if video_ids else []
            if rows is None:
                set_setting(db, S_TARGETED_OFF, datetime.now(timezone.utc).isoformat())
            else:
                source = "analytics"
        if rows is None:
            rows, source = self._reporting(db, start), "reporting"
        n = _store(db, channel_id, rows, False)
        return {"source": source, "rows": n, "notes": self.notes}


# ---------------------------------------------------------------- DEMO


class DemoReachClient:
    """Số liệu CTR GIẢ LẬP (nhãn DEMO). CTR phụ thuộc video + số lần đã đổi thumbnail, để thấy agent hoạt động."""
    is_demo = True

    def __init__(self, ctr_by_video: dict[str, float] | None = None, impressions_per_day: int = 400):
        self.ctr_by_video = ctr_by_video or {}
        self.impressions_per_day = impressions_per_day

    def _ctr(self, db, vid: str) -> float:
        if vid in self.ctr_by_video:
            return self.ctr_by_video[vid]
        from sqlalchemy import func

        from ...models import ThumbnailChange

        n = int(db.scalar(select(func.count(ThumbnailChange.id)).where(ThumbnailChange.youtube_video_id == vid,
                                                                       ThumbnailChange.uploaded.is_(True))) or 0)
        h = int(hashlib.sha1(f"{vid}:{n}".encode()).hexdigest()[:6], 16)
        return round(2.2 + (h % 600) / 100, 2)  # 2,2–8,2%

    def sync(self, db, channel_id: str, video_ids: list[str], start: date, end: date) -> dict:
        rows, d = [], start
        while d <= end:
            for vid in video_ids:
                rows.append({"video": vid, "day": d.isoformat(), "impressions": self.impressions_per_day, "ctr_pct": self._ctr(db, vid)})
            d += timedelta(days=1)
        return {"source": "demo", "rows": _store(db, channel_id, rows, True), "notes": ["[DEMO] Số liệu CTR giả lập."]}
