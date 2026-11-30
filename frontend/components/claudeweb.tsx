"use client";
import Link from "next/link";
import { useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, Card, ErrorBox } from "@/components/ui";

export const WAIT_NOTE = "⏳ Chờ bài từ Claude web";

/** Viết kịch bản bằng Claude trên web: sao chép prompt → dán vào claude.ai → dán câu trả lời lại → app làm video tiếp. */
export function WebReqCard({ r, reload, focus = false, inStory = false }: { r: any; reload: () => void; focus?: boolean; inStory?: boolean }) {
  const [text, setText] = useState(""); const [busy, setBusy] = useState(""); const [err, setErr] = useState<any>(null);
  const [copied, setCopied] = useState(false); const [done, setDone] = useState<any>(null); const [show, setShow] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(r.prompt); setCopied(true); setTimeout(() => setCopied(false), 4000); }
    catch { setShow(true); }
  };
  const download = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([r.prompt], { type: "text/plain;charset=utf-8" }));
    a.download = `prompt_${r.story_id.slice(0, 8)}.txt`; a.click();
  };
  const paste = async () => { try { setText(await navigator.clipboard.readText()); } catch { /* trình duyệt chặn: dán tay */ } };
  const submit = async () => {
    setBusy("send"); setErr(null);
    try { setDone(await api(`/api/claude-web/${r.id}/answer`, { method: "POST", json: { text } })); setTimeout(reload, 1500); }
    catch (e) { setErr(e); } finally { setBusy(""); }
  };
  const cancel = async () => {
    if (!confirm("Huỷ yêu cầu này? Video sẽ chạy lại theo cài đặt 'Ai viết kịch bản' khi bạn bấm Chạy lại.")) return;
    try { await api(`/api/claude-web/${r.id}/cancel`, { method: "POST" }); reload(); } catch (e) { setErr(e); }
  };
  const words = text.trim() ? text.trim().split(/\s+/).length : 0;
  const short = words > 50 && r.target_words && words < r.target_words * 0.85;
  return (
    <Card title={inStory ? <>✍️ Video đang chờ bài từ Claude web <span className="small muted">(không phải lỗi)</span></>
      : <><Link href={`/story/?id=${r.story_id}`}>{r.topic}</Link> <Badge>{r.pillar}</Badge></>}
      right={<>{r.own_topic && <Badge kind="ok">Chủ đề của bạn</Badge>}{r.reason === "duration" ? <Badge kind="warn">Viết lại: audio {Math.round(r.actual_audio_seconds)} giây</Badge> : <Badge>Bản đầu</Badge>}
        {focus && <Badge kind="ok">video bạn vừa mở</Badge>}</>}>
      {done ? <div className="hint">✅ Đã nhận bài ({done.words} từ). Tiêu đề: <b>{done.title}</b>.
        {done.qa_passed ? " App đang làm giọng đọc, hình ảnh và dựng video." : " Script QA chưa đạt — xem trang Biên tập."}
        {" "}<Link href={`/story/?id=${r.story_id}`}>Mở video →</Link></div> : <>
        {r.why && <div className="hint small"><b>Vì sao đang chờ:</b> {r.why.charAt(0).toUpperCase() + r.why.slice(1)}
          {r.reason === "duration" && " Prompt bên dưới đã kèm bài cũ và yêu cầu viết lại cho đúng độ dài — dán vào một cuộc chat mới trên claude.ai."}</div>}
        <p className="small"><b>Bước 1.</b> Sao chép prompt ({r.prompt_chars.toLocaleString("vi-VN")} ký tự, bài cần ~{r.target_words} từ) rồi dán vào ô chat Claude.</p>
        <div className="row">
          <button className="primary" onClick={copy}>{copied ? "✅ Đã sao chép" : "📋 Sao chép prompt"}</button>
          <button onClick={() => window.open(r.claude_url, "_blank", "noopener")}>Mở claude.ai ↗</button>
          <button onClick={download}>Tải file .txt</button>
          <button onClick={() => setShow(!show)}>{show ? "Ẩn prompt" : "Xem prompt"}</button>
        </div>
        {show && <textarea readOnly value={r.prompt} style={{ minHeight: 200, marginTop: 8 }} onFocus={e => e.currentTarget.select()} />}
        <p className="small" style={{ marginTop: 12 }}><b>Bước 2.</b> Claude viết xong → bấm nút Copy dưới câu trả lời → dán vào đây → Gửi.
          Bài bị cắt giữa chừng thì nhắn Claude "viết tiếp", rồi dán cả hai phần.</p>
        <textarea value={text} onChange={e => setText(e.target.value)} placeholder="Dán câu trả lời của Claude (khối ```json …``` hoặc bài chữ thường)…" style={{ minHeight: 220 }} />
        <div className="row" style={{ marginTop: 8 }}>
          <button onClick={paste}>Dán từ bộ nhớ tạm</button>
          <span className={short ? "small" : "small muted"} style={short ? { color: "#f1c40f" } : undefined}>{words.toLocaleString("vi-VN")} / ~{r.target_words} từ</span>
          <button className="primary right" disabled={!text.trim() || !!busy} onClick={submit}>{busy ? "Đang gửi…" : "✅ Gửi bài & làm video"}</button>
          <button className="danger" onClick={cancel}>Huỷ</button>
        </div>
        {short && <div className="hint small">⚠️ Bài mới khoảng {words.toLocaleString("vi-VN")} từ, cần ~{r.target_words} từ — video nhiều khả năng dưới 10 phút
          và app sẽ phải xin viết lại. Nên nhắn Claude: <i>“Viết dài thêm cho đủ {r.target_words} từ, giữ nguyên định dạng JSON”</i> rồi dán bản đủ.
          Vẫn muốn gửi thì cứ bấm Gửi.</div>}
        <ErrorBox error={err} />
      </>}
      <p className="small muted">Tạo lúc {fmtDate(r.created_at)}{r.notified ? " · đã gửi prompt qua Telegram" : ""}
        {r.paste_chunks > 0 && ` · Telegram đã nhận ${r.paste_chunks} phần (gửi /xong để chốt)`}{r.error && ` · ${r.error}`}</p>
    </Card>
  );
}

