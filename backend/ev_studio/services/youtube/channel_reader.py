"""Đọc dữ liệu CÔNG KHAI của một kênh YouTube (kênh mẫu) qua YouTube Data API v3 — chỉ đọc.

Đọc được: tên kênh, số người đăng ký, danh sách video (tiêu đề, mô tả, tag, ngày đăng, thời lượng, lượt xem/thích/bình luận)
và bình luận nổi bật của các video nhiều view nhất. KHÔNG đọc được lời thoại/phụ đề video của kênh khác (API chỉ cho chủ video
tải phụ đề) — và app cũng không cần: video của mình được nghiên cứu độc lập từ nguồn gốc, không chép kênh mẫu.
Quota: ~1 đơn vị cho mỗi 50 video + 1 đơn vị/video lấy bình luận (mặc định 10.000 đơn vị/ngày).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

from ...errors import GateBlocked, PermanentError

CHANNEL_ID = re.compile(r"^UC[\w-]{22}$")


def parse_channel_url(url: str) -> tuple[str, str]:
    """Link kênh/video → (loại, giá trị): handle | id | user | custom | video."""
    u = (url or "").strip()
    if not u:
        raise GateBlocked("Chưa nhập link kênh")
    if u.startswith("@"):
        return "handle", u
    if CHANNEL_ID.match(u):
        return "id", u
    if "://" not in u:
        u = "https://" + u
    p = urlparse(u)
    host = (p.hostname or "").lower()
    parts = [x for x in p.path.split("/") if x]
    if host in ("youtu.be",) and parts:
        return "video", parts[0]
    if not host.endswith("youtube.com"):
        raise GateBlocked("Link không phải YouTube. Ví dụ đúng: https://www.youtube.com/@tenkenh")
    if not parts:
        raise GateBlocked("Link chưa có tên kênh. Ví dụ đúng: https://www.youtube.com/@tenkenh")
    if parts[0].startswith("@"):
        return "handle", parts[0]
    if parts[0] == "channel" and len(parts) > 1:
        return "id", parts[1]
    if parts[0] == "user" and len(parts) > 1:
        return "user", parts[1]
    if parts[0] == "c" and len(parts) > 1:
        return "custom", parts[1]
    if parts[0] in ("watch",) and "v" in parse_qs(p.query):
        return "video", parse_qs(p.query)["v"][0]
    if parts[0] in ("shorts", "live", "embed") and len(parts) > 1:
        return "video", parts[1]
    return "custom", parts[0]


def iso_duration(d: str | None) -> int | None:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    if not m:
        return None
    dd, h, mi, s = (int(x or 0) for x in m.groups())
    return dd * 86400 + h * 3600 + mi * 60 + s


class GoogleChannelReader:
    is_demo = False

    def __init__(self, credentials: Any = None, service: Any = None):
        if service is None:
            from googleapiclient.discovery import build

            service = build("youtube", "v3", credentials=credentials, cache_discovery=False)
        self.yt = service

    def _x(self, req):
        from googleapiclient.errors import HttpError

        try:
            return req.execute()
        except HttpError as e:
            if e.resp.status == 403 and "commentsDisabled" in str(e):
                return {"items": []}
            raise PermanentError(f"YouTube API {e.resp.status}: {str(e)[:300]}") from e

    def resolve(self, url: str) -> dict:
        kind, val = parse_channel_url(url)
        part = "id,snippet,statistics,contentDetails"
        if kind == "video":
            v = self._x(self.yt.videos().list(part="snippet", id=val)).get("items") or []
            if not v:
                raise GateBlocked("Không tìm thấy video trong link")
            kind, val = "id", v[0]["snippet"]["channelId"]
        if kind == "id":
            r = self._x(self.yt.channels().list(part=part, id=val))
        elif kind == "handle":
            r = self._x(self.yt.channels().list(part=part, forHandle=val))
        elif kind == "user":
            r = self._x(self.yt.channels().list(part=part, forUsername=val))
        else:  # /c/ten-tuy-chinh: không có tra cứu trực tiếp → tìm kênh (100 đơn vị quota)
            s = self._x(self.yt.search().list(part="snippet", q=val, type="channel", maxResults=1)).get("items") or []
            if not s:
                raise GateBlocked("Không tìm thấy kênh. Hãy dán link dạng https://www.youtube.com/@tenkenh")
            r = self._x(self.yt.channels().list(part=part, id=s[0]["snippet"]["channelId"]))
        items = r.get("items") or []
        if not items:
            raise GateBlocked("Không tìm thấy kênh. Kiểm tra lại link (ví dụ https://www.youtube.com/@tenkenh)")
        it = items[0]
        st = it.get("statistics", {})
        return {"id": it["id"], "title": it["snippet"]["title"], "description": it["snippet"].get("description", ""),
                "subscribers": None if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0) or 0),
                "video_count": int(st.get("videoCount", 0) or 0),
                "uploads": it.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")}

    def videos(self, uploads: str, limit: int = 200) -> list[dict]:
        ids, token = [], None
        while len(ids) < limit:
            kw = {"part": "contentDetails", "playlistId": uploads, "maxResults": 50}
            if token:
                kw["pageToken"] = token
            r = self._x(self.yt.playlistItems().list(**kw))
            ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
            token = r.get("nextPageToken")
            if not token:
                break
        out = []
        for i in range(0, min(len(ids), limit), 50):
            r = self._x(self.yt.videos().list(part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])))
            for it in r.get("items", []):
                sn, st = it.get("snippet", {}), it.get("statistics", {})
                pub = sn.get("publishedAt")
                out.append({"id": it["id"], "title": sn.get("title", ""), "description": (sn.get("description") or "")[:3000],
                            "tags": sn.get("tags") or [],
                            "published_at": datetime.fromisoformat(pub.replace("Z", "+00:00")) if pub else None,
                            "duration": iso_duration(it.get("contentDetails", {}).get("duration")),
                            "views": int(st.get("viewCount", 0) or 0),
                            "likes": int(st["likeCount"]) if "likeCount" in st else None,
                            "comments": int(st["commentCount"]) if "commentCount" in st else None})
        return out

    def top_comments(self, video_id: str, n: int = 20) -> list[str]:
        r = self._x(self.yt.commentThreads().list(part="snippet", videoId=video_id, order="relevance", maxResults=min(100, n),
                                                  textFormat="plainText"))
        return [c["snippet"]["topLevelComment"]["snippet"].get("textDisplay", "")[:400] for c in r.get("items", [])]


class DemoChannelReader:
    """Kênh mẫu GIẢ LẬP (nhãn DEMO) để thử tính năng khi chưa kết nối YouTube."""
    is_demo = True
    TITLES = [
        ("VF 3 sau 6 tháng: chi phí thật mỗi tháng là bao nhiêu?", 182000, 742),
        ("Sạc xe điện ở chung cư: những điều không ai nói với bạn", 151000, 655),
        ("So sánh VF 5 và Kia Sonet: tiền nào của nấy?", 133000, 812),
        ("Pin xe điện chai sau 3 năm? Sự thật từ chủ xe", 120500, 690),
        ("Đi Hà Nội – Đà Nẵng bằng xe điện: sạc ở đâu, mất bao lâu?", 98000, 1105),
        ("Thuê pin hay mua pin: phép tính cho người đi 50 km/ngày", 87000, 604),
        ("Xe máy điện đổi pin: tiện thật hay chỉ là quảng cáo?", 64000, 512),
        ("5 lỗi khiến xe điện tốn điện hơn bạn nghĩ", 52000, 455),
        ("Bảo hiểm xe điện có đắt hơn xe xăng?", 31000, 498),
        ("Mua xe điện cũ: kiểm tra pin thế nào cho khỏi hớ", 27500, 731),
    ]

    def resolve(self, url: str) -> dict:
        parse_channel_url(url)
        return {"id": "UC_DEMO_REF_000000000000", "title": "[DEMO] Kênh mẫu xe điện", "description": "Kênh giả lập",
                "subscribers": 125000, "video_count": len(self.TITLES), "uploads": "UU_DEMO_REF"}

    def videos(self, uploads: str, limit: int = 200) -> list[dict]:
        base = datetime.now(timezone.utc) - timedelta(days=200)
        return [{"id": f"DEMO-ref-{i:02d}", "title": f"[DEMO] {t}", "description": "Mô tả video mẫu (giả lập).", "tags": ["xe điện"],
                 "published_at": base + timedelta(days=i * 15), "duration": d, "views": v, "likes": v // 40, "comments": v // 300}
                for i, (t, v, d) in enumerate(self.TITLES[:limit])]

    def top_comments(self, video_id: str, n: int = 20) -> list[str]:
        return ["[DEMO] Thế còn chi phí bảo dưỡng sau 2 năm thì sao?", "[DEMO] Ở tỉnh lẻ thì trạm sạc có đủ không?",
                "[DEMO] Mong có video so sánh với xe xăng cùng tầm giá."][: max(0, n)]
