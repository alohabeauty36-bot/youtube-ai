"""Viết kịch bản bằng Claude trên web (claude.ai) — chủ kênh dán tay (chủ kênh 30/11/2026: "prompt sẽ đẩy lên ô chat trên
trình duyệt claude… khi claude trả kết quả như bài luận thì tự động lấy về để làm video").

App KHÔNG điều khiển claude.ai bằng bot/script: điều khoản dịch vụ Anthropic cấm truy cập claude.ai bằng phương tiện tự động
(trừ khi dùng API key) — làm vậy tài khoản có thể bị khoá. Thay vào đó:

1. Đến bước viết kịch bản, app soạn PROMPT ĐẦY ĐỦ (hướng dẫn Biên kịch + tin + nguồn + claim + yêu cầu tít giật) và gửi:
   - trang "Claude web" của app: nút Sao chép prompt + Mở claude.ai + ô dán câu trả lời;
   - Telegram: file prompt_<video>.txt (đính kèm thẳng vào app Claude trên điện thoại cũng được) + hướng dẫn + nút.
2. Chủ kênh dán prompt vào claude.ai, bấm Copy câu trả lời, dán lại vào app hoặc gửi cho bot (bài dài Telegram tự chia
   nhiều tin → app ghép lại; JSON đủ thì tự nhận, bài chữ thường thì gửi /xong; gửi file .txt cũng được).
3. App đọc câu trả lời (JSON theo schema, hoặc bài chữ thường → tự dựng tiêu đề), lưu kịch bản, coi như chủ kênh đã duyệt,
   rồi chạy tiếp giọng đọc → hình ảnh → dựng → tải RIÊNG TƯ như mọi video. Audio lệch thời lượng → app soạn prompt
   "viết dài/ngắn hơn" mới và chờ dán lại.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ScriptVersion, Story, WebScriptRequest, now
from ..security import audit

log = logging.getLogger(__name__)
CLAUDE_URL = "https://claude.ai/new"
WORDS_PER_SECOND = 2.42
MIN_WORDS = 300  # ít hơn thế coi như dán thiếu/nhầm
WAIT_NOTE = "⏳ Chờ bài từ Claude web"


def on(story: Story | None = None, settings=None) -> bool:
    """Chế độ Claude web đang bật cho video này? Chế độ DEMO (giả lập/test) luôn dùng bộ viết DEMO."""
    s = settings or get_settings()
    if s.is_demo or (story is not None and story.is_demo):
        return False
    if story is not None:  # video từ chủ đề chủ kênh tự nhập: luôn viết bằng Claude web
        from .topic_video import is_topic

        if is_topic(story.news_item):  # (bài luận có sẵn cũng mang cờ chủ đề tự nhập)
            return True
    return getattr(s, "script_writer", "api") == "claude_web"


def pending(session: Session, story: Story) -> WebScriptRequest | None:
    return session.scalar(select(WebScriptRequest).where(WebScriptRequest.story_id == story.id,
                                                         WebScriptRequest.status == "waiting")
                          .order_by(WebScriptRequest.created_at.desc()))


def waiting(session: Session) -> list[WebScriptRequest]:
    return list(session.scalars(select(WebScriptRequest).where(WebScriptRequest.status == "waiting")
                                .order_by(WebScriptRequest.created_at)))


# ------------------------------------------------------------------ prompt

def build_prompt(ctx: dict, story: Story) -> tuple[str, int]:
    """Một khối văn bản duy nhất để dán vào ô chat claude.ai. Trả (prompt, số từ mục tiêu)."""
    from .claude_writer import load_prompts, render_developer_message, render_user_task
    from .fact_checker import prompt_note
    from .hooks import script_note

    b = load_prompts()
    system = b.system + prompt_note("script") + script_note() + "\n\n" + b.pillar_profiles[ctx["pillar"]]
    user = render_developer_message(b, ctx) + "\n\n" + render_user_task(b, ctx["core_question"])
    target_s = float(ctx.get("target_duration_seconds") or 660)
    if ctx.get("actual_audio_seconds") and ctx.get("previous_spoken_script"):
        prev_words = len(ctx["previous_spoken_script"].split())
        target_words = int(prev_words * target_s / float(ctx["actual_audio_seconds"]))
    else:
        target_words = int(target_s * WORDS_PER_SECOND)
    lo, hi = int(target_words * 0.92), int(target_words * 1.08)
    redo = ""
    if ctx.get("actual_audio_seconds"):
        a = float(ctx["actual_audio_seconds"])
        mins = float(ctx.get("min_duration_seconds") or 600)
        redo = (f"\n\nĐÂY LÀ LẦN VIẾT LẠI: bản trước đọc thành {a:.0f} giây "
                f"({'NGẮN hơn' if a < mins else 'DÀI hơn'} khung {mins:.0f}–{float(ctx.get('max_duration_seconds') or 720):.0f} giây). "
                f"Viết lại toàn bộ, spoken_script khoảng {lo}–{hi} từ; giữ các dữ kiện có nguồn, "
                + ("có thể giữ nguyên bài trước (PREVIOUS_SPOKEN_SCRIPT ở trên) rồi viết THÊM phân tích, bối cảnh, ví dụ, phản biện "
                   "cho đủ số từ — không độn câu lặp." if a < mins else "cắt bớt ý lặp, giữ kết luận."))
    head = (f"Bạn hãy làm đúng theo HƯỚNG DẪN và DỮ LIỆU dưới đây để viết kịch bản lời đọc cho một video YouTube tiếng Việt.\n"
            f"(Prompt do app EV Creator Studio soạn cho video: «{story.topic}» — mã {story.id[:8]})")
    from .topic_video import source_text

    material = source_text(story.news_item)
    if material:
        tail_src = f"""

===== TƯ LIỆU THAM KHẢO (ghi chú của chủ kênh + tư liệu app tìm được — chỉ lấy số liệu từ đây) =====
{material}"""
    else:
        tail_src = ""
    tail = tail_src + f"""

===== CÁCH TRẢ LỜI (bắt buộc) =====
- Trả về DUY NHẤT một khối ```json … ``` chứa MỘT JSON object đúng schema ở mục QUY TẮC OUTPUT (pillar, source_ids_used,
  main_angle, title_options gồm đúng 3 tiêu đề, selected_title_index, spoken_script, closing_teaser, editorial_claim_map,
  production_notes, unresolved_questions_for_editor). Không viết gì ngoài khối đó.
- KHÔNG dùng artifact / tệp đính kèm / công cụ tìm kiếm; trả lời thẳng trong khung chat để chép lại được.
- ĐỘ DÀI LÀ YÊU CẦU CỨNG: spoken_script phải có {lo}–{hi} từ tiếng Việt (≈ {target_s / 60:.0f} phút đọc; video dưới 10 phút
  sẽ không dùng được). Đừng viết ngắn hơn — chưa đủ số từ thì thêm phân tích, ví dụ đời thường, phản biện, tác động tới người xem.
- Nếu câu trả lời quá dài cho một tin nhắn: dừng ở cuối một câu; tôi sẽ nhắn "tiếp", bạn viết tiếp ĐÚNG chỗ đang dừng
  (không mở lại khối ```json, không lặp lại phần đã viết).{redo}"""
    text = f"{head}\n\n===== HƯỚNG DẪN =====\n{system}\n\n===== DỮ LIỆU & NHIỆM VỤ =====\n{user}{tail}\n"
    return text, target_words


def _latest_audio_feedback(session: Session, story: Story) -> tuple[float | None, ScriptVersion | None]:
    """Video bị trả về vì quá ngắn/dài (auto_heal xoá kịch bản): lấy độ dài audio đo được của bản gần nhất."""
    s = get_settings()
    sv = session.scalar(select(ScriptVersion).where(ScriptVersion.story_id == story.id,
                                                    ScriptVersion.actual_audio_seconds.is_not(None))
                        .order_by(ScriptVersion.version.desc()))
    if sv and not (s.duration_min_seconds <= (sv.actual_audio_seconds or 0) <= s.duration_max_seconds):
        return sv.actual_audio_seconds, sv
    return None, None


def request(session: Session, story: Story, *, actual_audio_seconds: float | None = None, prev: ScriptVersion | None = None,
            notify: bool = True, tg=None) -> WebScriptRequest:
    """Tạo (hoặc trả lại) yêu cầu đang chờ: soạn prompt, lưu file, báo Telegram một lần."""
    from ..workers.jobs import script_ctx, story_dir

    req = pending(session, story)
    if req is not None:
        return req
    if actual_audio_seconds is None:
        actual_audio_seconds, prev = _latest_audio_feedback(session, story)
    ctx = script_ctx(session, story, actual_audio_seconds, prev=prev)
    text, words = build_prompt(ctx, story)
    req = session.scalar(select(WebScriptRequest).where(WebScriptRequest.story_id == story.id,  # chủ đề tự nhập: dùng lại dòng
                                                        WebScriptRequest.status.in_(["preparing", "failed"])))
    if req is None:
        req = WebScriptRequest(story_id=story.id, reason="duration" if actual_audio_seconds else "first")
        session.add(req)
    req.status, req.error, req.actual_audio_seconds, req.target_words = "waiting", None, actual_audio_seconds, words
    req.prompt_chars, req.selected_at = len(text), now()
    if actual_audio_seconds:
        req.reason = "duration"
    session.flush()
    why = wait_reason(req, prev)
    path = story_dir(story) / f"claude_web_prompt_{req.id[:8]}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    req.prompt_path = str(path)
    story.blockers = [f"{WAIT_NOTE}: {why} Dán prompt vào claude.ai rồi dán câu trả lời ở trang Claude web hoặc gửi cho bot Telegram."]
    audit(session, "system", "claude_web.request", "story", story.id, reason=req.reason, words=words)
    if notify:
        notify_telegram(session, req, story, tg=tg)
    return req


def _mmss(sec: float | None) -> str:
    sec = int(round(sec or 0))
    return f"{sec // 60} phút {sec % 60:02d} giây"


def wait_reason(req: WebScriptRequest, prev: ScriptVersion | None = None) -> str:
    """Vì sao video đang chờ bài — câu dễ hiểu cho chủ kênh (không phải lỗi)."""
    s = get_settings()
    if req.reason == "duration" and req.actual_audio_seconds:
        a = req.actual_audio_seconds
        lo, hi = s.duration_min_seconds, s.duration_max_seconds
        what = f"bản v{prev.version} ({prev.word_count} từ)" if prev is not None else "bản trước"
        side = "NGẮN hơn" if a < lo else "DÀI hơn"
        return (f"cần viết lại vì {what} đọc thành {_mmss(a)} — {side} khung {_mmss(lo)}–{_mmss(hi)}. "
                f"Bản mới cần khoảng {req.target_words} từ.")
    if req.reason == "topic":
        return "chủ đề bạn nhập đã có prompt, chờ bạn dán bài."
    return f"video cần kịch bản (khoảng {req.target_words} từ)."


def prompt_text(req: WebScriptRequest) -> str:
    try:
        return Path(req.prompt_path).read_text(encoding="utf-8")
    except OSError:
        return ""


# ------------------------------------------------------------------ đọc câu trả lời

def _json_candidates(text: str) -> list[str]:
    out = [m.group(1) for m in re.finditer(r"```(?:json|JSON)?\s*(\{.*?\})\s*```", text, re.S)]
    i, j = text.find("{"), text.rfind("}")
    if 0 <= i < j:
        out.append(text[i:j + 1])
    return out


def _loads(raw: str) -> dict | None:
    for cand in (raw, raw.replace("“", '"').replace("”", '"')):
        try:
            v = json.loads(cand, strict=False)  # strict=False: chấp nhận xuống dòng trong chuỗi (Telegram chia tin)
            return v if isinstance(v, dict) else None
        except ValueError:
            continue
    return None


def extract_json(text: str) -> dict | None:
    for c in _json_candidates(text or ""):
        d = _loads(c)
        if d and str(d.get("spoken_script") or "").strip():
            return d
    return None


TITLE_LINE = re.compile(r"^\s*(?:#+\s*)?(?:\*\*)?\s*(?:tiêu đề|tieu de|title)\s*(?:\d+)?\s*[:：.\-–]\s*(.+?)\s*(?:\*\*)?\s*$", re.I)


def _fallback_titles(topic: str, script: str) -> list[dict]:
    t = re.sub(r"\s+", " ", topic or "").strip(" .")[:60] or "Xe điện"
    first = re.split(r"(?<=[.!?…])\s+", script.strip())[0][:70].rstrip(" .")
    return [{"title": f"{t}: Ai thực sự được lợi?", "strategy": "question"},
            {"title": f"{t}: Sự thật phía sau ít ai nói", "strategy": "paradox"},
            {"title": first if 20 <= len(first) <= 90 else f"{t}: Điều bạn cần biết trước khi quyết định", "strategy": "practical"}]


def normalize(data: dict | None, text: str, story: Story) -> dict:
    """JSON (có thể thiếu trường) hoặc bài chữ thường → dict đúng ScriptOutput. Tự vá thay vì chặn."""
    from ..schemas import ScriptOutput
    from .script_qa import clean_for_tts

    if data is None:  # bài chữ thường: bỏ dòng tiêu đề / heading, phần còn lại là lời đọc
        titles, body = [], []
        for line in (text or "").splitlines():
            m = TITLE_LINE.match(line)
            if m and len(titles) < 3:
                titles.append(m.group(1).strip(" *\"'“”"))
            elif re.match(r"^\s*#{1,6}\s", line) or re.match(r"^\s*(?:\*\*)?(?:lời đọc|kịch bản|spoken_script)\s*:?\s*(?:\*\*)?\s*$", line, re.I):
                continue
            else:
                body.append(line)
        data = {"spoken_script": "\n".join(body).strip(), "title_options": [{"title": t, "strategy": "question"} for t in titles]}
    spoken = clean_for_tts(str(data.get("spoken_script") or "")).strip()
    titles = [t if isinstance(t, dict) else {"title": str(t)} for t in (data.get("title_options") or [])]
    titles = [{"title": str(t.get("title") or "").strip(), "strategy": str(t.get("strategy") or "question")} for t in titles
              if str(t.get("title") or "").strip()][:3]
    for fb in _fallback_titles(story.topic, spoken):
        if len(titles) >= 3:
            break
        titles.append(fb)
    teaser = str(data.get("closing_teaser") or "").strip()
    if not teaser or not spoken.rstrip().endswith(teaser.rstrip()):
        sents = [x for x in re.split(r"(?<=[.!?…])\s+", spoken) if x.strip()]
        teaser = sents[-1].strip() if sents else ""
    idx = data.get("selected_title_index")
    idx = idx if isinstance(idx, int) and 0 <= idx < 3 else 0
    pillar = data.get("pillar") if data.get("pillar") in ("P1", "P2", "P3") else story.pillar
    cmap = [e for e in (data.get("editorial_claim_map") or []) if isinstance(e, dict) and e.get("claim_id")]
    cmap = [{"claim_id": str(e["claim_id"]), "source_ids": [str(x) for x in (e.get("source_ids") or [])],
             "relevant_script_excerpt": str(e.get("relevant_script_excerpt") or "")} for e in cmap]
    notes = data.get("production_notes") if isinstance(data.get("production_notes"), dict) else {}
    out = {"pillar": pillar, "source_ids_used": [str(x) for x in (data.get("source_ids_used") or [])],
           "main_angle": str(data.get("main_angle") or story.core_question or story.topic),
           "title_options": titles, "selected_title_index": idx, "spoken_script": spoken, "closing_teaser": teaser,
           "editorial_claim_map": cmap, "production_notes": notes,
           "unresolved_questions_for_editor": [str(x) for x in (data.get("unresolved_questions_for_editor") or [])]}
    try:
        return ScriptOutput.model_validate(out).model_dump()
    except Exception:  # noqa: BLE001 — ghi chú dựng sai kiểu: bỏ, lời đọc mới là phần chính
        out["production_notes"] = {}
        out["editorial_claim_map"] = []
        return ScriptOutput.model_validate(out).model_dump()


class AnswerError(ValueError):
    pass


def parse_answer(text: str, story: Story) -> dict:
    data = extract_json(text)
    if data is None and re.search(r'"spoken_script"\s*:', text or ""):
        raise AnswerError("JSON chưa đủ (có vẻ còn thiếu phần cuối). Dán nốt phần còn lại, hoặc bảo Claude 'viết tiếp' rồi dán cả bài.")
    out = normalize(data, text, story)
    words = len(out["spoken_script"].split())
    if words < MIN_WORDS:
        raise AnswerError(f"Bài quá ngắn ({words} từ) — có thể dán thiếu. Bài cần khoảng 1.500–1.700 từ.")
    return out


def submit(session: Session, req: WebScriptRequest, text: str, *, actor: str, via: str, resume: bool = True) -> dict:
    """Nhận câu trả lời của Claude web → lưu kịch bản (Script QA như thường; bật "Bỏ qua mọi kiểm tra" thì chỉ cảnh báo),
    coi như chủ kênh đã duyệt, chạy tiếp làm video."""
    from ..errors import GateBlocked
    from ..workers.jobs import save_script_version

    story = session.get(Story, req.story_id)
    if req.status != "waiting":
        raise AnswerError("Video này đã nhận bài rồi")
    out = parse_answer(text, story)
    note = (f"Claude web (dán tay) — viết lại theo audio {req.actual_audio_seconds:.0f}s" if req.actual_audio_seconds
            else "Claude web (dán tay) — bản đầu")
    try:
        res = save_script_version(session, story, out, created_by="claude_web", model="claude.ai", is_demo=False, change_note=note)
        ok = True
    except GateBlocked as e:
        res, ok = {"qa_reasons": e.reasons}, False
    story = session.get(Story, req.story_id)
    req.status, req.done_at, req.done_by, req.via = "done", now(), actor, via
    req.script_version_id, req.paste_buffer, req.error = story.current_script_version_id, "", None
    story.script_approved_by = actor  # chủ kênh tự dán bài = đã duyệt kịch bản
    story.blockers = [b for b in (story.blockers or []) if not b.startswith(WAIT_NOTE)]
    audit(session, actor, "claude_web.submit", "story", story.id, via=via, words=len(out["spoken_script"].split()), qa=ok)
    session.commit()
    if resume:
        from ..workers.executor import submit_pipeline

        submit_pipeline(story.id, actor=actor)
    sv = session.get(ScriptVersion, story.current_script_version_id)
    title = out["title_options"][sv.content.get("selected_title_index", 0) if sv else 0]["title"]
    return {"ok": True, "story_id": story.id, "qa_passed": ok, "words": len(out["spoken_script"].split()), "title": title,
            "target_words": req.target_words, **res}


def cancel(session: Session, req: WebScriptRequest, actor: str) -> None:
    req.status, req.done_at, req.done_by = "cancelled", now(), actor
    audit(session, actor, "claude_web.cancel", "story", req.story_id)


def ser(session: Session, req: WebScriptRequest, with_prompt: bool = False) -> dict:
    st = session.get(Story, req.story_id)
    from .topic_video import is_topic

    prev = None
    if req.reason == "duration" and st is not None:
        prev = session.scalar(select(ScriptVersion).where(ScriptVersion.story_id == st.id, ScriptVersion.actual_audio_seconds.is_not(None))
                              .order_by(ScriptVersion.version.desc()))
    s = get_settings()
    out = {"id": req.id, "story_id": req.story_id, "topic": st.topic if st else "", "pillar": st.pillar if st else "",
           "own_topic": bool(st and is_topic(st.news_item)), "why": wait_reason(req, prev),
           "min_seconds": s.duration_min_seconds, "max_seconds": s.duration_max_seconds,
           "prev_version": prev.version if prev else None, "prev_words": prev.word_count if prev else None,
           "state": st.state if st else None, "status": req.status, "reason": req.reason,
           "actual_audio_seconds": req.actual_audio_seconds, "target_words": req.target_words, "prompt_chars": req.prompt_chars,
           "created_at": req.created_at, "done_at": req.done_at, "done_by": req.done_by, "via": req.via,
           "notified": bool(req.notified_at), "paste_chunks": req.paste_chunks, "error": req.error, "claude_url": CLAUDE_URL}
    if with_prompt:
        out["prompt"] = prompt_text(req)
    return out


# ------------------------------------------------------------------ Telegram

HELP = ("Cách dùng Claude web:\n"
        "1) Mở file prompt (hoặc đính kèm file vào app Claude), dán vào claude.ai và gửi.\n"
        "2) Claude trả lời xong → bấm Copy → dán vào đây (trả lời tin nhắn này cho chắc). Bài dài Telegram tự chia nhiều tin — "
        "cứ gửi hết; JSON đủ thì app tự nhận, bài chữ thường thì gửi /xong. Gửi file .txt cũng được.\n"
        "Lệnh: /chude <chủ đề> | <ghi chú> — làm video từ chủ đề của bạn · /bai — danh sách video chờ bài · "
        "/xong — chốt bài đang dán · /huy — xoá phần đã dán.")


def _buttons(req: WebScriptRequest) -> list[list[dict]]:
    return [[{"text": "📥 Dán bài cho video này", "callback_data": f"wc|sel|{req.id}"}],
            [{"text": "Mở claude.ai", "url": CLAUDE_URL}]]


def notify_telegram(session: Session, req: WebScriptRequest, story: Story, tg=None) -> bool:
    s = get_settings()
    chats = sorted(s.allowed_chat_ids)
    if not chats or not (s.telegram_bot_token or tg is not None):
        return False
    try:
        if tg is None:
            from ..providers import get_telegram

            tg = get_telegram()
        ids = []
        why = (f"Viết lại vì audio {req.actual_audio_seconds:.0f} giây. " if req.actual_audio_seconds else "")
        for chat in chats:
            if hasattr(tg, "send_document"):
                tg.send_document(chat, Path(req.prompt_path), f"Prompt Claude web — {story.topic[:200]}")
            mid = tg.send(chat, f"✍️ Video chờ bài từ Claude web\nChủ đề: {story.topic} — {story.pillar}\n{why}"
                                f"Bài cần khoảng {req.target_words} từ.\n\n{HELP}", _buttons(req))
            ids.append(f"{chat}:{mid}")
        req.tg_message_ids, req.notified_at = ids, now()
        return True
    except Exception as e:  # noqa: BLE001 — Telegram lỗi: vẫn dán được trên trang web của app
        log.warning("Không gửi được prompt Claude web qua Telegram: %s", e, extra={"evcs_story_id": story.id})
        req.error = f"Telegram: {e}"
        return False


def _reply(tg, chat_id: str, text: str, buttons: list | None = None) -> None:
    try:
        tg.send(chat_id, text, buttons or [])
    except Exception as e:  # noqa: BLE001
        log.info("Không trả lời được Telegram: %s", e)


def _req_for_chat(session: Session, chat_id: str, msg: dict) -> WebScriptRequest | None:
    reqs = waiting(session)
    if not reqs:
        return None
    rid = (msg.get("reply_to_message") or {}).get("message_id")
    if rid is not None:
        key = f"{chat_id}:{rid}"
        hit = next((r for r in reqs if key in (r.tg_message_ids or [])), None)
        if hit is not None:
            return hit
    return max(reqs, key=lambda r: (r.selected_at or r.created_at))


def _download_text(tg, doc: dict) -> str | None:
    name = (doc.get("file_name") or "").lower()
    if not (name.endswith((".txt", ".md", ".json")) or (doc.get("mime_type") or "").startswith("text/")):
        return None
    if (doc.get("file_size") or 0) > 2_000_000 or not hasattr(tg, "download_file"):
        return None
    raw = tg.download_file(doc["file_id"])
    for enc in ("utf-8-sig", "utf-16", "cp1258"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _finalize(session: Session, req: WebScriptRequest, chat_id: str, tg, text: str, resume: bool) -> dict:
    try:
        res = submit(session, req, text, actor=f"telegram:{chat_id}", via="telegram", resume=resume)
    except AnswerError as e:
        req.error = str(e)
        session.commit()
        _reply(tg, chat_id, f"⚠️ {e}")
        return {"ok": False, "error": str(e)}
    warn = "" if res["qa_passed"] else "\n⚠️ Script QA chưa đạt — xem trang Biên tập."
    short = (f"\nℹ️ Bài {res['words']} từ (cần ~{res['target_words']}): nếu video lệch 10–12 phút app sẽ gửi prompt viết lại."
             if res["target_words"] and abs(res["words"] - res["target_words"]) > 0.15 * res["target_words"] else "")
    _reply(tg, chat_id, f"✅ Đã nhận bài ({res['words']} từ).\nTiêu đề: {res['title']}\nApp đang làm giọng đọc, hình ảnh, dựng video…"
                        f"{warn}{short}")
    return res


def handle_message(session: Session, msg: dict, tg, resume: bool = True) -> dict:
    """Tin nhắn chủ kênh gửi bot: câu trả lời của Claude web (một hay nhiều tin, hoặc file .txt) + lệnh /bai /xong /huy."""
    s = get_settings()
    chat_id = str((msg.get("chat") or {}).get("id") or "")
    allowed = s.allowed_chat_ids or ({"DEMO_CHAT"} if s.is_demo else set())
    if chat_id not in allowed:
        return {"ok": False, "ignored": "chat không trong allowlist"}
    text = msg.get("text") or msg.get("caption") or ""
    if msg.get("document"):
        try:
            got = _download_text(tg, msg["document"])
        except Exception as e:  # noqa: BLE001
            _reply(tg, chat_id, f"⚠️ Không tải được file: {e}")
            return {"ok": False}
        if got is None:
            _reply(tg, chat_id, "⚠️ Chỉ nhận file chữ .txt / .md / .json")
            return {"ok": False}
        text = got
    cmd = text.strip().split()[0].lower().split("@")[0] if text.strip().startswith("/") else ""
    if cmd in ("/start", "/help", "/huongdan"):
        _reply(tg, chat_id, HELP)
        return {"ok": True, "cmd": cmd}
    if cmd in ("/chude", "/chude@"):  # /chude <chủ đề> | <ghi chú, dữ kiện, link>
        from . import topic_video

        body = text.strip()[len(text.strip().split()[0]):].strip()
        topic, _, notes = body.partition("|")
        if len(topic.strip()) < 4:
            _reply(tg, chat_id, "Gửi: /chude <chủ đề> | <ghi chú, dữ kiện, link (tuỳ chọn)>\n"
                                "Ví dụ: /chude Có nên mua xe điện cũ năm 2027? | Mình muốn nói về pin và giá bán lại")
            return {"ok": False, "cmd": cmd}
        req = topic_video.create(session, topic, notes=notes, actor=f"telegram:{chat_id}", via="telegram")
        _reply(tg, chat_id, f"🔎 Đang tìm tư liệu và soạn prompt cho: {topic.strip()}\nKhoảng 1–3 phút, xong app gửi file prompt vào đây.")
        topic_video.start(req.id, tg=tg)
        return {"ok": True, "cmd": cmd, "request_id": req.id}
    if cmd in ("/bai", "/claude"):
        reqs = waiting(session)
        if not reqs:
            _reply(tg, chat_id, "Không có video nào đang chờ bài từ Claude web.")
        for r in reqs[:10]:
            st = session.get(Story, r.story_id)
            _reply(tg, chat_id, f"✍️ {st.topic if st else r.story_id} — cần ~{r.target_words} từ", _buttons(r))
        return {"ok": True, "cmd": cmd, "waiting": len(reqs)}
    req = _req_for_chat(session, chat_id, msg)
    if req is None:
        if cmd or text.strip():
            _reply(tg, chat_id, "Không có video nào đang chờ bài từ Claude web.")
        return {"ok": False, "error": "no_request"}
    if cmd == "/huy":
        req.paste_buffer, req.paste_chunks = "", 0
        session.commit()
        _reply(tg, chat_id, "🗑 Đã xoá phần đã dán. Dán lại từ đầu.")
        return {"ok": True, "cmd": cmd}
    if cmd == "/xong":
        if not req.paste_buffer.strip():
            _reply(tg, chat_id, "Chưa nhận được nội dung nào. Dán câu trả lời của Claude vào đây trước.")
            return {"ok": False}
        return _finalize(session, req, chat_id, tg, req.paste_buffer, resume)
    if cmd:
        _reply(tg, chat_id, HELP)
        return {"ok": False, "cmd": cmd}
    if msg.get("document"):  # file = trọn bài
        req.paste_buffer, req.paste_chunks = "", 0
        return _finalize(session, req, chat_id, tg, text, resume)
    req.paste_buffer = (req.paste_buffer + "\n" + text) if req.paste_buffer else text
    req.paste_chunks += 1
    req.selected_at = now()
    session.commit()
    if extract_json(req.paste_buffer) is not None:  # JSON đủ → tự nhận, không cần /xong
        return _finalize(session, req, chat_id, tg, req.paste_buffer, resume)
    if req.paste_chunks == 1:
        st = session.get(Story, req.story_id)
        _reply(tg, chat_id, f"📥 Đang nhận bài cho: {st.topic if st else ''}\nGửi tiếp phần còn lại (nếu có). "
                            "Bài dạng JSON đủ thì app tự nhận; bài chữ thường gửi /xong khi dán hết.")
    return {"ok": True, "buffered": req.paste_chunks}


def handle_callback(session: Session, data: str, chat_id: str) -> str:
    """Nút 'Dán bài cho video này' (wc|sel|<id>): chọn video nhận các tin nhắn tiếp theo."""
    parts = data.split("|")
    if len(parts) != 3 or parts[1] != "sel":
        return "⛔ Dữ liệu không hợp lệ"
    req = session.get(WebScriptRequest, parts[2])
    if req is None or req.status != "waiting":
        return "⛔ Video này không còn chờ bài"
    req.selected_at = now()
    if req.paste_buffer:
        req.paste_buffer, req.paste_chunks = "", 0
    session.commit()
    return "✅ Giờ dán câu trả lời của Claude vào chat này"
