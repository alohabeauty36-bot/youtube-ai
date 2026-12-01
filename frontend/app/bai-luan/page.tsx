"use client";
import Link from "next/link";
import { Suspense, useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, Card, ErrorBox, StateBadge, useLoad } from "@/components/ui";

/** Dán bài luận có sẵn → app làm video luôn (giọng đọc, hình ảnh, dựng, tải RIÊNG TƯ). Không gọi AI để viết. */
function EssayToVideo() {
  const { data, reload } = useLoad<any>("/api/own-essay", d => (d?.recent?.some((r: any) => !["EDITOR_REVIEW", "APPROVED_PRIVATE",
    "REJECTED", "PUBLISHED_AUTO", "PUBLISHED_MANUALLY_OBSERVED", "FAILED_PERMANENT"].includes(r.state)) ? 10000 : null));
  const [essay, setEssay] = useState(""); const [title, setTitle] = useState(""); const [topic, setTopic] = useState("");
  const [pillar, setPillar] = useState("auto"); const [style, setStyle] = useState("auto"); const [busy, setBusy] = useState(false); const [err, setErr] = useState<any>(null);
  const [done, setDone] = useState<any>(null);
  const wps = data?.words_per_second || 2.42;
  const words = essay.trim() ? essay.trim().split(/\s+/).length : 0;
  const mins = words / wps / 60;
  const short = words > 0 && words < (data?.min_words || 1452);
  const go = async () => {
    setBusy(true); setErr(null); setDone(null);
    try { setDone(await api("/api/own-essay", { method: "POST", json: { essay, title, topic, pillar, visual_style: style } })); setEssay(""); setTitle(""); setTopic(""); reload(); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const paste = async () => { try { setEssay(await navigator.clipboard.readText()); } catch { /* trình duyệt chặn: dán tay */ } };
  return (
    <>
      <h2>📝 Dán bài luận → làm video</h2>
      <div className="hint">Dán bài luận bạn đã có (viết tay, từ Claude, ChatGPT…). App dùng nguyên bài làm lời đọc — không viết lại — rồi tự làm
        giọng đọc, hình ảnh, phụ đề, thumbnail, tiêu đề/mô tả và tải lên YouTube ở chế độ <b>RIÊNG TƯ</b>. Video cần dài ít nhất 10 phút
        (~{(data?.min_words || 1452).toLocaleString("vi-VN")} từ); bài dài hơn giữ nguyên độ dài.</div>
      {done && <div className="hint">✅ Đã nhận bài ({done.words.toLocaleString("vi-VN")} từ ≈ {Math.round(done.estimated_seconds / 60)} phút).
        Tiêu đề: <b>{done.title}</b>. App đang làm video. {done.removed_sentences > 0 && <>Luật kênh đã bỏ {done.removed_sentences} câu (chính trị / xúc phạm / nói quá) — xem ở trang Biên tập. </>}
        {done.too_short && <>⚠️ Bài ngắn hơn 10 phút: sau khi đọc thử, app sẽ soạn prompt "viết thêm" ở trang Claude web để bạn dán bản dài hơn. </>}
        <Link href={`/story/?id=${done.story_id}`}>Mở video →</Link></div>}
      <Card title="Bài luận">
        <div className="row">
          <input value={title} onChange={e => setTitle(e.target.value)} placeholder="Tiêu đề video (tuỳ chọn, 10–100 ký tự — để trống app tự đặt tít)" />
        </div>
        <div className="row" style={{ marginTop: 8 }}>
          <input value={topic} onChange={e => setTopic(e.target.value)} placeholder="Chủ đề / từ khoá chính (tuỳ chọn — giúp tìm hình ảnh và SEO)" />
          <select value={pillar} onChange={e => setPillar(e.target.value)} style={{ width: "auto" }}>
            <option value="auto">Nhóm: tự chọn</option><option value="P1">P1 — người sắp mua xe</option>
            <option value="P2">P2 — chủ xe, mẹo dùng</option><option value="P3">P3 — thị trường, chính sách</option>
          </select>
          <select value={style} onChange={e => setStyle(e.target.value)} style={{ width: "auto" }}>
            <option value="auto">Hình: theo Thiết lập ({data?.visual_style === "hoat_hinh" ? "vẽ tay" : data?.visual_style === "giai_thich" ? "giải thích" : "tư liệu"})</option>
            <option value="stock">Hình: video tư liệu</option><option value="hoat_hinh">Hình: 🎨 hoạt hình vẽ tay</option>
            <option value="giai_thich">Hình: 📊 giải thích (tư liệu + slide)</option>
          </select>
        </div>
        <textarea value={essay} onChange={e => setEssay(e.target.value)} style={{ minHeight: 420, marginTop: 8 }}
          placeholder="Dán toàn bộ bài luận ở đây. Có dòng “Tiêu đề: …” ở đầu thì app tự lấy làm tiêu đề. Đề mục, gạch đầu dòng, link sẽ được làm sạch trước khi đọc." />
        <div className="row" style={{ marginTop: 8 }}>
          <button onClick={paste}>Dán từ bộ nhớ tạm</button>
          <span className="small" style={short ? { color: "#f1c40f" } : undefined}>{words.toLocaleString("vi-VN")} từ ≈ {mins.toFixed(1).replace(".", ",")} phút đọc</span>
          <button className="primary right" disabled={busy || words < 300} onClick={go}>{busy ? "Đang nhận bài…" : "🎬 Làm video"}</button>
        </div>
        {short && <p className="small" style={{ color: "#f1c40f" }}>⚠️ Bài ngắn hơn 10 phút — vẫn làm được, nhưng app sẽ xin bạn bản dài hơn sau khi đọc thử.</p>}
        <ErrorBox error={err} />
      </Card>
      {data?.recent?.length > 0 && <Card title="Video làm từ bài luận của bạn">
        <table><tbody>{data.recent.map((r: any) => <tr key={r.story_id}>
          <td className="small">{fmtDate(r.created_at)}</td><td className="small"><Link href={`/story/?id=${r.story_id}`}>{r.topic}</Link> <Badge>{r.pillar}</Badge></td>
          <td><StateBadge state={r.state} /></td><td className="small muted">{(r.blockers || [])[0]?.slice(0, 90)}</td></tr>)}</tbody></table>
      </Card>}
    </>
  );
}

export default function Page() {
  return <Suspense fallback={<p className="muted">Đang tải…</p>}><EssayToVideo /></Suspense>;
}
