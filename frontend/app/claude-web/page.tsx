"use client";
import Link from "next/link";
import { Suspense, useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, Card, ErrorBox, StateBadge, useLoad } from "@/components/ui";

/** Viết kịch bản bằng Claude trên web: sao chép prompt → dán vào claude.ai → dán câu trả lời lại → app làm video tiếp. */
function Req({ r, reload, focus }: { r: any; reload: () => void; focus: boolean }) {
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
  return (
    <Card title={<><Link href={`/story/?id=${r.story_id}`}>{r.topic}</Link> <Badge>{r.pillar}</Badge></>}
      right={<>{r.own_topic && <Badge kind="ok">Chủ đề của bạn</Badge>}{r.reason === "duration" ? <Badge kind="warn">Viết lại: audio {Math.round(r.actual_audio_seconds)} giây</Badge> : <Badge>Bản đầu</Badge>}
        {focus && <Badge kind="ok">video bạn vừa mở</Badge>}</>}>
      {done ? <div className="hint">✅ Đã nhận bài ({done.words} từ). Tiêu đề: <b>{done.title}</b>.
        {done.qa_passed ? " App đang làm giọng đọc, hình ảnh và dựng video." : " Script QA chưa đạt — xem trang Biên tập."}
        {" "}<Link href={`/story/?id=${r.story_id}`}>Mở video →</Link></div> : <>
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
          <span className="small muted">{words.toLocaleString("vi-VN")} từ</span>
          <button className="primary right" disabled={!text.trim() || !!busy} onClick={submit}>{busy ? "Đang gửi…" : "✅ Gửi bài & làm video"}</button>
          <button className="danger" onClick={cancel}>Huỷ</button>
        </div>
        <ErrorBox error={err} />
      </>}
      <p className="small muted">Tạo lúc {fmtDate(r.created_at)}{r.notified ? " · đã gửi prompt qua Telegram" : ""}
        {r.paste_chunks > 0 && ` · Telegram đã nhận ${r.paste_chunks} phần (gửi /xong để chốt)`}{r.error && ` · ${r.error}`}</p>
    </Card>
  );
}

/** Chủ kênh nhập chủ đề → app tìm tư liệu, soạn prompt → dán vào claude.ai → dán bài lại → app làm video. */
function TopicForm({ reload }: { reload: () => void }) {
  const [topic, setTopic] = useState(""); const [notes, setNotes] = useState(""); const [pillar, setPillar] = useState("auto");
  const [web, setWeb] = useState(true); const [busy, setBusy] = useState(false); const [err, setErr] = useState<any>(null);
  const [ok, setOk] = useState("");
  const go = async () => {
    setBusy(true); setErr(null); setOk("");
    try {
      await api("/api/claude-web/topic", { method: "POST", json: { topic, notes, pillar, web_research: web } });
      setOk(`Đang soạn prompt cho "${topic}" — khoảng 1–3 phút, prompt sẽ hiện ngay bên dưới.`); setTopic(""); setNotes(""); reload();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Card title="🎯 Làm video từ chủ đề của bạn">
      <p className="small muted">Nhập chủ đề → app tìm tư liệu và soạn prompt → bạn dán vào claude.ai → dán bài lại → app làm giọng đọc,
        hình ảnh, dựng và tải lên RIÊNG TƯ. Trên Telegram: gửi <code>/chude chủ đề | ghi chú</code> cho bot.</p>
      <input value={topic} onChange={e => setTopic(e.target.value)} placeholder="Chủ đề, ví dụ: Có nên mua xe điện cũ năm 2027?" />
      <textarea value={notes} onChange={e => setNotes(e.target.value)} style={{ minHeight: 90, marginTop: 8 }}
        placeholder="Ghi chú (tuỳ chọn): góc nhìn của bạn, dữ kiện / số liệu muốn đưa vào, link bài tham khảo… Số liệu trong video chỉ lấy từ đây và tư liệu app tìm được." />
      <div className="row" style={{ marginTop: 8 }}>
        <select value={pillar} onChange={e => setPillar(e.target.value)} style={{ width: "auto" }}>
          <option value="auto">Nhóm: tự chọn</option><option value="P1">P1 — người sắp mua xe</option>
          <option value="P2">P2 — chủ xe, mẹo dùng</option><option value="P3">P3 — thị trường, chính sách, chiến lược</option>
        </select>
        <label className="row small"><input type="checkbox" style={{ width: "auto" }} checked={web} onChange={e => setWeb(e.target.checked)} /> Tự tìm tư liệu trên web</label>
        <button className="primary right" disabled={busy || topic.trim().length < 4} onClick={go}>{busy ? "Đang tạo…" : "✍️ Tạo prompt"}</button>
      </div>
      {ok && <div className="hint" style={{ marginTop: 8 }}>{ok}</div>}
      <ErrorBox error={err} />
    </Card>
  );
}

function Preparing({ r, reload }: { r: any; reload: () => void }) {
  const [err, setErr] = useState<any>(null);
  const retry = async () => { try { await api(`/api/claude-web/${r.id}/retry`, { method: "POST" }); reload(); } catch (e) { setErr(e); } };
  const cancel = async () => { try { await api(`/api/claude-web/${r.id}/cancel`, { method: "POST" }); reload(); } catch (e) { setErr(e); } };
  return (
    <Card title={<>{r.topic} <Badge>{r.pillar}</Badge></>} right={r.status === "failed" ? <Badge kind="bad">Lỗi</Badge> : <Badge kind="info">Đang soạn prompt…</Badge>}>
      {r.status === "failed" ? <><div className="error">{r.error}</div>
        <div className="row"><button className="primary" onClick={retry}>Thử lại</button><button className="danger" onClick={cancel}>Huỷ chủ đề</button></div></>
        : <p className="small muted">App đang tìm tư liệu và soạn prompt (khoảng 1–3 phút). Trang tự cập nhật.</p>}
      <ErrorBox error={err} />
    </Card>
  );
}

function ClaudeWeb() {
  const { data, error, reload } = useLoad<any>("/api/claude-web", d => (d?.preparing?.some((r: any) => r.status === "preparing") ? 5000 : d?.waiting?.length ? 15000 : 30000));
  const focus = typeof window !== "undefined" ? new URLSearchParams(location.search).get("story") : null;
  const waiting = [...(data?.waiting || [])].sort((a: any, b: any) => (a.story_id === focus ? -1 : b.story_id === focus ? 1 : 0));
  return (
    <>
      <h2>✍️ Claude web — dán bài để làm video</h2>
      <ErrorBox error={error} />
      {data && <div className="hint">
        {data.enabled ? <>Đang bật: kịch bản viết bằng <b>Claude trên web</b> (claude.ai). Đến bước viết, app soạn sẵn prompt ở đây
          {data.telegram ? " và gửi file prompt qua Telegram (trả lời bằng cách dán câu trả lời cho bot)" : ""}. Bạn dán vào claude.ai rồi dán
          câu trả lời lại — app tự làm giọng đọc, hình ảnh, dựng và tải lên RIÊNG TƯ. App không tự điều khiển claude.ai (điều khoản Anthropic
          cấm dùng bot/script trên claude.ai, tài khoản có thể bị khoá).</>
          : data.is_demo ? <>Chế độ DEMO dùng bộ viết DEMO. Chuyển sang production để dùng Claude web.</>
          : <>Đang dùng <b>Claude API</b> để viết. Muốn dùng Claude trên web: <Link href="/settings/#anthropic">Thiết lập → Claude → Ai viết kịch bản = claude_web</Link>.</>}
      </div>}
      {data && <TopicForm reload={reload} />}
      {(data?.preparing || []).map((r: any) => <Preparing key={r.id} r={r} reload={reload} />)}
      {data && !waiting.length && !data.preparing?.length && <Card><p className="muted">Không có video nào đang chờ bài. Nhập chủ đề ở trên, hoặc chờ Autopilot chọn tin — video tới bước viết kịch bản sẽ hiện ở đây.</p></Card>}
      {waiting.map((r: any) => <Req key={r.id} r={r} reload={reload} focus={r.story_id === focus} />)}
      {data?.recent?.length > 0 && <Card title="Đã xong gần đây">
        <table><tbody>{data.recent.map((r: any) => <tr key={r.id}>
          <td className="small">{fmtDate(r.done_at || r.created_at)}</td><td className="small"><Link href={`/story/?id=${r.story_id}`}>{r.topic}</Link></td>
          <td>{r.status === "done" ? <Badge kind="ok">đã dán · {r.via === "telegram" ? "Telegram" : "web"}</Badge> : <Badge>đã huỷ</Badge>}</td>
          <td>{r.state && <StateBadge state={r.state} />}</td></tr>)}</tbody></table>
      </Card>}
    </>
  );
}

export default function Page() {
  return <Suspense fallback={<p className="muted">Đang tải…</p>}><ClaudeWeb /></Suspense>;
}
