"use client";
import Link from "next/link";
import { Suspense, useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, Card, ErrorBox, StateBadge, useLoad } from "@/components/ui";
import { WebReqCard } from "@/components/claudeweb";

/** Chủ kênh nhập chủ đề → app tìm tư liệu, soạn prompt → dán vào claude.ai → dán bài lại → app làm video. */
function TopicForm({ reload }: { reload: () => void }) {
  const [topic, setTopic] = useState(""); const [notes, setNotes] = useState(""); const [pillar, setPillar] = useState("auto");
  const [web, setWeb] = useState(true); const [style, setStyle] = useState("auto"); const [busy, setBusy] = useState(false); const [err, setErr] = useState<any>(null);
  const [ok, setOk] = useState("");
  const go = async () => {
    setBusy(true); setErr(null); setOk("");
    try {
      await api("/api/claude-web/topic", { method: "POST", json: { topic, notes, pillar, web_research: web, visual_style: style } });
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
        <select value={style} onChange={e => setStyle(e.target.value)} style={{ width: "auto" }}>
          <option value="auto">Hình: theo Thiết lập</option><option value="stock">Hình: video tư liệu</option>
          <option value="hoat_hinh">Hình: 🎨 hoạt hình vẽ tay</option>
          <option value="giai_thich">Hình: 📊 giải thích (tư liệu + slide)</option>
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
      {waiting.map((r: any) => <WebReqCard key={r.id} r={r} reload={reload} focus={r.story_id === focus} />)}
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
