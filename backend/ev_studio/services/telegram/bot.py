"""Telegram Bot API: thông báo video nháp RIÊNG TƯ + nút duyệt/sửa. 'Đã kiểm duyệt' KHÔNG công khai video."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Protocol

import httpx

from ...config import get_settings
from ...errors import BlockedByCredentials, PermanentError, RetryableError
from ...security import redact

log = logging.getLogger(__name__)


class TelegramClient(Protocol):
    is_demo: bool

    def send(self, chat_id: str, text: str, buttons: list[list[dict]], photo: Path | None = None) -> str: ...
    def answer_callback(self, callback_id: str, text: str) -> None: ...
    def get_updates(self, offset: int | None) -> list[dict]: ...
    def send_document(self, chat_id: str, path: Path, caption: str = "") -> str: ...
    def download_file(self, file_id: str) -> bytes: ...


class RealTelegramClient:
    is_demo = False

    def __init__(self, token: str, client: httpx.Client | None = None):
        if not token:
            raise BlockedByCredentials("Thiếu TELEGRAM_BOT_TOKEN")
        self._base = f"https://api.telegram.org/bot{token}"
        self.client = client or httpx.Client(timeout=30)

    def _call(self, method: str, data: dict | None = None, files: dict | None = None, timeout: float | None = None) -> dict:
        kw = {"timeout": httpx.Timeout(15.0, read=timeout)} if timeout else {}
        try:
            if files:
                r = self.client.post(f"{self._base}/{method}", data=data, files=files, **kw)
            else:
                r = self.client.post(f"{self._base}/{method}", json=data or {}, **kw)
        except httpx.HTTPError as e:
            raise RetryableError(f"Telegram mất kết nối: {type(e).__name__}") from None
        if r.status_code == 429 or r.status_code >= 500:
            raise RetryableError(f"Telegram {r.status_code}")
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if not body.get("ok"):
            if r.status_code in (401, 404):
                raise BlockedByCredentials("TELEGRAM_BOT_TOKEN không hợp lệ")
            if r.status_code == 409:
                raise PermanentError("Telegram 409 Conflict: bot đang được một chương trình khác nhận tin (app thứ hai đang chạy, "
                                     "hoặc bot còn gắn webhook). Tắt bản app chạy trùng, hoặc xoá webhook của bot.")
            raise PermanentError(f"Telegram lỗi: {redact(body.get('description', r.status_code))}")
        return body["result"]

    def send(self, chat_id, text, buttons, photo=None):
        markup = json.dumps({"inline_keyboard": buttons})
        if photo and photo.exists():
            with open(photo, "rb") as f:
                res = self._call("sendPhoto", data={"chat_id": chat_id, "caption": text[:1024], "reply_markup": markup},
                                 files={"photo": (photo.name, f, "image/jpeg")})
            if len(text) > 1024:
                self._call("sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})
        else:
            res = self._call("sendMessage", {"chat_id": chat_id, "text": text, "reply_markup": json.loads(markup),
                                             "disable_web_page_preview": True})
        return str(res["message_id"])

    def answer_callback(self, callback_id, text):
        self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})

    def send_document(self, chat_id, path: Path, caption: str = "") -> str:
        with open(path, "rb") as f:
            res = self._call("sendDocument", data={"chat_id": chat_id, "caption": caption[:1024]},
                             files={"document": (path.name, f, "text/plain")})
        return str(res["message_id"])

    def download_file(self, file_id: str) -> bytes:
        """Tải file chủ kênh gửi cho bot (vd. câu trả lời Claude web dạng .txt)."""
        info = self._call("getFile", {"file_id": file_id})
        try:
            r = self.client.get(f"{self._base.replace('/bot', '/file/bot', 1)}/{info['file_path']}")
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise RetryableError(f"Telegram tải file lỗi: {type(e).__name__}") from None
        return r.content

    POLL_SECONDS = 25

    def get_updates(self, offset):
        # long-poll: Telegram giữ kết nối tối đa POLL_SECONDS → chờ đọc dư 20 giây để mạng chậm không bị tính là lỗi
        return self._call("getUpdates", {"offset": offset, "timeout": self.POLL_SECONDS,
                                         "allowed_updates": ["callback_query", "message"]},
                          timeout=self.POLL_SECONDS + 20)


class DemoTelegramClient:
    """Không gửi Telegram thật: ghi outbox JSONL. `offline=True` mô phỏng bot mất kết nối."""
    is_demo = True

    def __init__(self, offline: bool = False, outbox: Path | None = None):
        self.offline = offline
        self.outbox = outbox or (get_settings().artifacts_dir / "demo_telegram" / "outbox.jsonl")
        self.outbox.parent.mkdir(parents=True, exist_ok=True)
        self.answers: list[str] = []

    def send(self, chat_id, text, buttons, photo=None):
        if self.offline:
            raise RetryableError("DEMO: bot Telegram mất kết nối (giả lập)")
        mid = str(sum(1 for _ in open(self.outbox, encoding="utf-8")) + 1 if self.outbox.exists() else 1)
        with open(self.outbox, "a", encoding="utf-8") as f:
            f.write(json.dumps({"message_id": mid, "chat_id": chat_id, "text": text, "buttons": buttons,
                                "photo": str(photo) if photo else None}, ensure_ascii=False) + "\n")
        return mid

    def answer_callback(self, callback_id, text):
        self.answers.append(text)

    def send_document(self, chat_id, path, caption=""):
        return self.send(chat_id, f"[file {Path(path).name}] {caption}", [])

    def download_file(self, file_id):
        p = Path(file_id)  # DEMO: file_id là đường dẫn file trên máy
        return p.read_bytes() if p.exists() else b""

    def get_updates(self, offset):
        return []


def build_review_message(*, topic: str, pillar: str, title: str, duration_s: float, source_line: str,
                         qa_summary: str, unverified: int, review_url: str, studio_url: str, video_id: str,
                         is_demo: bool, publish_at: str | None = None) -> str:
    mm, ss = divmod(int(round(duration_s)), 60)
    lines = []
    if is_demo:
        lines.append("[DEMO — không có upload thật]")
    lines += [
        "🎬 VIDEO NHÁP SẴN SÀNG KIỂM DUYỆT",
        f"Chủ đề: {topic} — {pillar}",
        f"Tiêu đề: {title}",
        f"Độ dài: {mm:02d}:{ss:02d}",
        f"Tin gốc: {source_line}",
        "Trạng thái YouTube: RIÊNG TƯ",
        f"YouTube video ID: {video_id}",
        f"Kiểm tra: {qa_summary} — {unverified} claim chưa xác minh",
        f"Xem bản xem trước: {review_url}",
        f"Mở YouTube Studio: {studio_url}",
    ]
    if publish_at:
        lines.append(f"⏰ TỰ ĐỘNG CÔNG KHAI lúc {publish_at} nếu bạn không bấm '⛔ Dừng tự công khai'. "
                     "Bấm 'Yêu cầu sửa' cũng huỷ lần công khai này.")
    else:
        lines.append("Lưu ý: bấm 'Đã kiểm duyệt' KHÔNG công khai video. Hãy tự đổi trạng thái trên YouTube Studio.")
    return "\n".join(lines)


def build_buttons(approve_token: str, revise_token: str, studio_url: str, review_url: str,
                  hold_token: str | None = None) -> list[list[dict]]:
    rows = [[{"text": "✏️ Yêu cầu sửa", "callback_data": f"rv|{revise_token}"},
             {"text": "✅ Đã kiểm duyệt", "callback_data": f"rv|{approve_token}"}]]
    if hold_token:
        rows.insert(0, [{"text": "⛔ Dừng tự công khai", "callback_data": f"rv|{hold_token}"}])
    links = []
    if studio_url.startswith("https://"):
        links.append({"text": "Mở Studio", "url": studio_url})
    if review_url.startswith("https://"):  # Telegram chỉ chấp nhận URL công khai hợp lệ
        links.append({"text": "Xem preview", "url": review_url})
    if links:
        rows.append(links)
    return rows
