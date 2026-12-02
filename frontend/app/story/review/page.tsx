"use client";
import { Suspense, useState } from "react";
import { api, fmtDate, fmtTime, mediaUrl } from "@/lib/api";
import { Badge, Card, ErrorBox } from "@/components/ui";
import { StoryHeader, useStory } from "@/components/story";

const ACTOR: Record<string, string> = { ctr_agent: "Agent CTR", upload: "Lúc tải lên" };
const STATUS: Record<string, [string, "ok" | "warn" | "bad" | "info"]> = {
  ok: ["Đạt", "ok"], wait: ["Chờ đủ số liệu", "info"], cooldown: ["Vừa đổi, đang đo", "info"], low: ["Dưới ngưỡng", "warn"],
  queued: ["Dưới ngưỡng — lượt sau", "warn"], changed: ["Agent vừa đổi", "ok"], owner: ["Cần bạn xem lại", "bad"], error: ["Lỗi", "bad"],
};

function ThumbCard({ s, busy, call, note, setNote }: { s: any; busy: string; call: (k: string, fn: () => Promise<any>) => Promise<void>; note: any; setNote: (v: any) => void }) {
  const r = s.render; const t = s.thumbnail || {}; const m = t.ctr;
  const run = (k: string, path: string, json: any) => call(k, async () => { setNote(await api(`/api/stories/${s.id}/thumbnail/${path}`, { method: "POST", json })); });
  const st = m ? STATUS[m.status] : null;
  return (
    <Card title="Thumbnail (1280×720)" right={m && m.ctr_pct !== null && m.ctr_pct !== undefined
      ? <Badge kind={m.ctr_pct >= (t.threshold_pct ?? 4) ? "ok" : "warn"}>CTR {m.ctr_pct}% · {Number(m.impressions).toLocaleString("vi-VN")} lượt hiển thị</Badge>
      : <Badge>CTR chưa có số liệu</Badge>}>
      <div className="thumbs">{r.thumbnails.map((u: string, i: number) => (
        <div key={u}>
          <img src={mediaUrl(u)} alt={`thumbnail ${i === 0 ? "A" : "B"}`} />
          <div className="row small" style={{ marginTop: 4 }}>
            <b>{i === 0 ? "A" : "B"}</b>
            {t.on_youtube_index === i && <Badge kind="ok">Đang dùng trên YouTube</Badge>}
            <button className="right" disabled={!!busy || t.on_youtube_index === i} onClick={() => run(`up${i}`, "upload", { index: i })}
              title={t.can_push ? "Đặt ảnh này lên video trên YouTube" : "Video chưa tải lên: chọn ảnh này để dùng khi tải lên"}>
              {busy === `up${i}` ? "Đang đăng…" : t.can_push ? "Đăng lên video" : "Dùng ảnh này"}</button>
          </div>
        </div>))}</div>
      <div className="row" style={{ marginTop: 10 }}>
        <button disabled={!!busy} onClick={() => run("rg", "regenerate", { upload: false })}>{busy === "rg" ? "Đang thiết kế…" : "🔄 Tạo lại thumbnail"}</button>
        <button className="primary" disabled={!!busy || !t.can_push} onClick={() => run("rgu", "regenerate", { upload: true, variant: 0 })}
          title={t.can_push ? "" : "Chỉ bật khi video đã tải lên YouTube"}>{busy === "rgu" ? "Đang tạo & đăng…" : "🔄 Tạo lại & đăng lên video"}</button>
      </div>
      <p className="small muted">Tạo lại: Phòng Đạo diễn chọn góc nhìn khác các bản cũ — gây tò mò, khớp từ khoá tiêu đề, không sai sự thật. Chỉ đổi ảnh, không đổi tiêu đề, mô tả hay quyền riêng tư.
        Mỗi lần đăng tốn 50 đơn vị quota YouTube; kênh cần xác minh số điện thoại để dùng thumbnail tùy chỉnh.</p>
      {note && <p className="small">{note.headline && <>Chữ mới: <b>{note.headline}</b>. </>}
        {note.uploaded ? <Badge kind="ok">Đã đặt lên YouTube</Badge> : note.upload_error ? <Badge kind="bad">{note.upload_error}</Badge> : note.note || "Đã tạo, chưa đăng lên video."}
        {note.ai_note && !note.ai_background && <span className="muted"> · Nền AI: {note.ai_note}</span>}</p>}
      <p className="small">Agent CTR: {t.agent_enabled ? <>tự đổi khi CTR dưới <b>{t.threshold_pct}%</b></> : <Badge kind="warn">đang tắt</Badge>}
        {st && <> · <Badge kind={st[1]}>{st[0]}</Badge> <span className="muted">{m.note}</span></>}
        {m?.at && <span className="muted"> · kiểm tra {fmtDate(m.at)}</span>} · <a href="/growth/">Bảng CTR</a></p>
      {t.history?.length > 0 && <details><summary className="small">Lịch sử thumbnail ({t.history.length})</summary>
        <table><tbody>{t.history.map((h: any, i: number) => <tr key={i}><td className="small">{fmtDate(h.at)}</td>
          <td className="small">{ACTOR[h.actor] || h.actor}</td><td className="small"><b>{h.headline || "—"}</b> {h.reason && <span className="muted">{h.reason}</span>}</td>
          <td>{h.uploaded ? <Badge kind="ok">trên YouTube</Badge> : h.error ? <Badge kind="bad">lỗi</Badge> : <Badge>chỉ tạo</Badge>}</td></tr>)}</tbody></table>
      </details>}
    </Card>
  );
}

function VisualCard({ v }: { v: any }) {
  if (!v) return null;
  const kind = v.score >= 70 ? "ok" : v.score >= 50 ? "warn" : "bad";
  return (
    <Card title="Độ đa dạng hình ảnh" right={<Badge kind={kind}>{v.score}/100 điểm</Badge>}>
      <div className="row small" style={{ flexWrap: "wrap", gap: 12 }}>
        <span><b>{v.unique_visuals}</b> hình khác nhau / {v.body_scenes} cảnh</span>
        <span>Tư liệu thật: <b>{Math.round((v.footage_ratio || 0) * 100)}%</b></span>
        <span>Dùng lại từ video cũ: <b>{v.reused_from_recent_videos}</b></span>
        <span>Cặp cảnh liền nhau giống nhau: <b>{v.adjacent_similar}</b></span>
        <span>Bỏ ảnh trùng hình: <b>{v.near_duplicates_dropped}</b></span>
        {v.hook_cuts > 0 && <span>Cắt cảnh 45 giây đầu: <b>{v.hook_cuts}</b></span>}
        {v.source_badges > 0 && <span>Cảnh hiện nguồn báo: <b>{v.source_badges}</b></span>}
      </div>
      {v.notes?.length > 0 && <ul className="small">{v.notes.map((n: string, i: number) => <li key={i}>{n}</li>)}</ul>}
      {v.contact_sheet_url && <a href={mediaUrl(v.contact_sheet_url)} target="_blank" rel="noreferrer">
        <img src={mediaUrl(v.contact_sheet_url)} alt="Dải ảnh mọi cảnh" style={{ width: "100%", borderRadius: 6, marginTop: 6 }} /></a>}
      <p className="small muted">Dải ảnh mọi cảnh theo thứ tự (số = cảnh). Viền đỏ: cảnh trùng hình với cảnh gần đó.
        App tự đổi góc máy cho từ khoá lặp, tránh tư liệu đã lên hình ở video khác trong 21 ngày và bỏ ảnh gần giống nhau.
        Điểm thấp thường do thiếu Pixabay key hoặc ảnh AI hết lượt — <a href="/settings/#media">Kho tư liệu</a> · <a href="/settings/#ai_images">Ảnh AI</a>.</p>
    </Card>
  );
}

function DirectorCard({ r }: { r: any }) {
  const d = r?.director;
  if (!d) return null;
  const sb = d.storyboard || {}; const cuts = sb.cuts || {}; const loud = d.audio?.loudness; const col = d.color;
  const tools = (d.toolkit?.tools || []) as any[];
  const LOOK: Record<string, string> = { dien_anh: "Điện ảnh", am_ap: "Tài liệu ấm", lanh_cong_nghe: "Công nghệ lạnh", tin_tuc: "Tin tức", tu_nhien: "Tự nhiên" };
  const SHOT: Record<string, string> = { wide: "toàn", medium: "trung", close: "cận", detail: "chi tiết", aerial: "flycam" };
  return (
    <Card title="🎬 Đạo diễn dựng phim" right={r.timeline_url && <a href={mediaUrl(r.timeline_url)} download="timeline.otio"><button>⬇️ Timeline DaVinci Resolve</button></a>}>
      <div className="row small" style={{ flexWrap: "wrap", gap: 12 }}>
        {sb.clips_analysed > 0 && <span>Khoảnh khắc đẹp nhất: <b>{sb.best_moment}</b> cảnh / {sb.clips_analysed} lần xem clip</span>}
        {(cuts.prelap > 0 || cuts.on_beat > 0) && <span>Cắt trước câu: <b>{cuts.prelap || 0}</b> · theo nhịp nhạc: <b>{cuts.on_beat || 0}</b></span>}
        {sb.static_pushed > 0 && <span>Clip đứng im được đẩy máy: <b>{sb.static_pushed}</b></span>}
        {col && <span>Màu: <b>{LOOK[col.look] || col.look}</b> ({col.graded_scenes} cảnh{col.lut ? ` · LUT ${col.lut}` : ""})</span>}
        {loud?.after && <span>Âm lượng: <b>{loud.after.input_i.toFixed(1)} LUFS</b> (trước {loud.before?.input_i?.toFixed(1)})</span>}
        {d.subtitles && <span>Phụ đề: <b>{d.subtitles.word_aligned ? "khớp từng từ" : "ước lượng"}</b></span>}
      </div>
      {sb.shots && <div className="small muted">Cỡ cảnh: {Object.entries(sb.shots).filter(([, n]) => (n as number) > 0).map(([k, n]) => `${SHOT[k] || k} ${n}`).join(" · ")}</div>}
      {sb.semantic && <div className="small muted">Chấm hình khớp nghĩa: {sb.semantic}</div>}
      {d.subtitles?.note && <div className="small muted">Căn phụ đề: {d.subtitles.note}</div>}
      <div className="small" style={{ marginTop: 6 }}>{tools.map(t => <span key={t.key} style={{ marginRight: 10 }}>{t.installed ? "✅" : "⬜"} {t.label.split(" — ")[0]}</span>)}</div>
      <p className="small muted">Mở file timeline trong DaVinci Resolve (miễn phí): File → Import → Timeline… — có tư liệu gốc đúng đoạn app chọn, lớp chữ,
        cảnh đã dựng, giọng, nhạc, hiệu ứng và marker từng đoạn để sửa tay. Cấu hình ở <a href="/settings/#director">Thiết lập → Đạo diễn dựng phim</a>.</p>
    </Card>
  );
}

function SeoCard({ s, seo, busy, call }: { s: any; seo: any; busy: string; call: (k: string, fn: () => Promise<any>) => Promise<void> }) {
  const [msg, setMsg] = useState("");
  if (!seo) return <Card title="SEO"><p className="muted">Chưa có.</p></Card>;
  const sc = seo.title_scores || [];
  return (
    <Card title="SEO" right={<Badge kind="info">{seo.title_style === "can_bang" ? "Tiêu đề cân bằng" : "Tiêu đề giật tít"}</Badge>}>
      {seo.title_options.map((t: any, i: number) => {
        const x = sc[i];
        return <div key={i} style={{ marginBottom: 6 }}>
          <div className="row small"><span>{i === seo.selected_index ? "✅" : "▫️"}</span><b>{t.title}</b><Badge>{t.strategy}</Badge>
            {x && <Badge kind={x.score >= 70 ? "ok" : x.score >= 50 ? "warn" : "bad"}>{x.score} điểm</Badge>}
            {i !== seo.selected_index && <button className="right" disabled={!!busy}
              onClick={() => call(`t${i}`, async () => { const r = await api(`/api/stories/${s.id}/seo/title`, { method: "POST", json: { index: i } }); setMsg(r.note); })}>
              {busy === `t${i}` ? "Đang lưu…" : "Dùng tiêu đề này"}</button>}
          </div>
          {x?.reasons?.length > 0 && <div className="small muted" style={{ marginLeft: 22 }}>{x.reasons.join(" · ")}</div>}
        </div>;
      })}
      {msg && <p className="small"><Badge kind="ok">{msg}</Badge></p>}
      <pre className="small">{seo.description}</pre>
      <div className="small">Tags: {seo.tags.join(", ")}</div>
    </Card>
  );
}

function Review() {
  const { data: s, error, reload } = useStory();
  const [err, setErr] = useState<any>(null); const [busy, setBusy] = useState(""); const [confirm, setConfirm] = useState(false);
  const [note, setNote] = useState<any>(null);
  const r = s?.render; const seo = s?.seo; const up = s?.uploads?.[0];
  const call = async (k: string, fn: () => Promise<any>) => { setBusy(k); setErr(null); try { await fn(); await reload(); } catch (e) { setErr(e); } finally { setBusy(""); } };
  const canUpload = s?.state === "READY_TO_UPLOAD";
  const reviewable = ["UPLOADED_PRIVATE", "TELEGRAM_NOTIFIED", "EDITOR_REVIEW", "APPROVED_PRIVATE"].includes(s?.state);
  return (
    <>
      <ErrorBox error={error} />
      <StoryHeader s={s} active="review" reload={reload} />
      <ErrorBox error={err} />
      {s && <div className="grid g2">
        <div>
          <Card title="Xem trước" right={r && <Badge kind={r.qa_passed ? "ok" : "bad"}>QA {r.qa?.summary}</Badge>}>
            {r && s.files_cleaned ? <div className="hint small">🧹 Đã xoá file video, âm thanh trên máy lúc {fmtDate(s.files_cleaned.at)} ({s.files_cleaned.reason}) để tiết kiệm bộ nhớ.
              Video vẫn trên YouTube; thumbnail, kịch bản, SEO giữ nguyên.</div>
              : r ? <video controls src={mediaUrl(r.preview_url)} style={{ width: "100%", borderRadius: 8 }} /> : <p className="muted">Chưa dựng.</p>}
            {r && !s.files_cleaned && <p className="small muted">{r.width}×{r.height} · {fmtTime(r.duration)} · SHA-256 {r.sha256?.slice(0, 16)}… · <a href={mediaUrl(r.video_url)}>tải MP4 1080p</a> · <a href={mediaUrl(r.srt_url)}>phụ đề .srt</a></p>}
          </Card>
          <VisualCard v={s.visual} />
          {r && !s.files_cleaned && <DirectorCard r={r} />}
          {r && <Card title="Media QA">{r.qa?.checks?.map((c: any, i: number) => <div key={i} className="check"><span className="i">{c.ok ? "✅" : c.blocking === false ? "⚠️" : "⛔"}</span><span>{c.name} <span className="muted small">{c.detail}</span></span></div>)}</Card>}
          {r && <ThumbCard s={s} busy={busy} call={call} note={note} setNote={setNote} />}
        </div>
        <div>
          <SeoCard s={s} seo={seo} busy={busy} call={call} />
          <Card title="YouTube — RIÊNG TƯ" right={<Badge kind="ok">privacyStatus = private (cố định)</Badge>}>
            <p className="small">Kênh đích: <b>{s.channel?.title || "chưa chọn"}</b> {s.channel?.is_demo && <Badge kind="demo">DEMO</Badge>}</p>
            {!up && <>
              <label className="row small"><input type="checkbox" style={{ width: "auto" }} checked={confirm} onChange={e => setConfirm(e.target.checked)} />
                Tôi xác nhận tải lên ở trạng thái <b>RIÊNG TƯ</b> vào kênh trên. Việc công khai tôi sẽ tự làm trên YouTube Studio.</label>
              <button className="primary" style={{ marginTop: 8 }} disabled={!canUpload || !confirm || !!busy}
                onClick={() => call("up", () => api(`/api/stories/${s.id}/upload-private`, { method: "POST", json: { confirm_private: true } }))}>
                {busy === "up" ? "Đang gửi…" : "Tải lên RIÊNG TƯ"}</button>
              {!canUpload && <p className="small muted">Chỉ bật khi trạng thái là “Sẵn sàng tải RIÊNG TƯ” (QA đạt, claim đã xác minh, asset có giấy phép).</p>}
            </>}
            {up && <table><tbody>
              <tr><td>Video ID</td><td>{up.youtube_video_id || "—"} {up.is_demo && <Badge kind="demo">DEMO</Badge>}</td></tr>
              <tr><td>Yêu cầu</td><td>{up.privacy_requested}</td></tr>
              <tr><td>Đọc lại từ YouTube</td><td><Badge kind={up.privacy_observed === "private" ? "ok" : "warn"}>{up.privacy_observed || "—"}</Badge> {fmtDate(up.verified_at)}</td></tr>
              <tr><td>Lần thử</td><td>{up.attempts} {up.error && <span className="small muted">{up.error}</span>}</td></tr>
              <tr><td>Studio</td><td>{up.studio_url && <a href={up.studio_url} target="_blank" rel="noreferrer">Mở YouTube Studio ↗</a>}</td></tr>
            </tbody></table>}
            <button style={{ marginTop: 8 }} disabled={!up} onClick={() => call("rf", () => api(`/api/stories/${s.id}/refresh-status`, { method: "POST" }))}>Kiểm tra lại trạng thái trên YouTube</button>
          </Card>
          <Card title="Kiểm duyệt của chủ kênh">
            <p className="small muted">“Đã kiểm duyệt” chỉ ghi nhận trong hệ thống — video VẪN RIÊNG TƯ. “Yêu cầu sửa” tạo phiên bản mới; bản cũ không bị xoá hay công khai.</p>
            <div className="row">
              <button className="primary" disabled={!reviewable || s.state === "APPROVED_PRIVATE" || !!busy} onClick={() => call("ap", () => api(`/api/stories/${s.id}/review`, { method: "POST", json: { action: "approve" } }))}>Đã kiểm duyệt</button>
              <button disabled={!reviewable || !!busy} onClick={() => { const note = prompt("Cần sửa gì?"); if (note) call("rv", () => api(`/api/stories/${s.id}/review`, { method: "POST", json: { action: "request_revision", note } })); }}>Yêu cầu sửa</button>
              <button className="danger" disabled={!reviewable || !!busy} onClick={() => { if (window.confirm("Loại video này khỏi hàng đợi? (Không xoá trên YouTube)")) call("rj", () => api(`/api/stories/${s.id}/review`, { method: "POST", json: { action: "reject" } })); }}>Loại</button>
            </div>
            <ul className="small">{s.reviews.map((e: any, i: number) => <li key={i}>{fmtDate(e.created_at)} · {e.actor} ({e.via}) · {e.action} {e.note} {e.new_story_id && <a href={`/story/?id=${e.new_story_id}`}>→ bản mới</a>}</li>)}</ul>
          </Card>
          <Card title="Telegram">
            {s.telegram.length ? s.telegram.map((m: any, i: number) => <div key={i} className="small">{m.chat_id}: <Badge kind={m.status === "sent" ? "ok" : "bad"}>{m.status}</Badge> {m.is_demo && <Badge kind="demo">DEMO</Badge>} lần {m.attempts} {m.error}</div>) : <p className="small muted">Chưa gửi.</p>}
          </Card>
          <Card title="Lịch sử job & retry">
            <table><tbody>{s.jobs.map((j: any) => <tr key={j.id}><td className="small">{j.job_type}</td><td><Badge kind={j.status === "succeeded" ? "ok" : j.status === "blocked" ? "warn" : "bad"}>{j.status}</Badge></td>
              <td className="small">{j.attempts} lần · {j.duration_seconds ?? "—"}s</td><td className="small muted">{j.error}</td></tr>)}</tbody></table>
          </Card>
        </div>
      </div>}
    </>
  );
}

export default function Page() {
  return <Suspense fallback={<p className="muted">Đang tải…</p>}><Review /></Suspense>;
}
