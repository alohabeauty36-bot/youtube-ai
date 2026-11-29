"use client";
import Link from "next/link";
import { useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, Card, DemoBanner, ErrorBox, useLoad } from "@/components/ui";

const CH_STATUS: Record<string, [string, "ok" | "warn" | "bad" | "info"]> = {
  new: ["Chờ đọc", "info"], reading: ["Đang đọc kênh…", "warn"], analyzing: ["Đang phân tích…", "warn"], ready: ["Sẵn sàng", "ok"], error: ["Lỗi", "bad"],
};
const T_STATUS: Record<string, [string, "ok" | "warn" | "bad" | "info"]> = {
  new: ["Chờ làm", "info"], ready: ["Đã nghiên cứu", "ok"], used: ["Đã làm video", "ok"], skipped: ["Bỏ qua", "warn"], failed: ["Thiếu tư liệu", "bad"],
};
const num = (v: any) => (v === null || v === undefined ? "—" : Number(v).toLocaleString("vi-VN"));

export default function Channels() {
  const busyPoll = (d: any) => (d?.channels || []).some((c: any) => ["new", "reading", "analyzing"].includes(c.status)) ? 4000 : null;
  const g = useLoad<any>("/api/ref-channels", busyPoll);
  const [url, setUrl] = useState(""); const [note, setNote] = useState("");
  const [err, setErr] = useState<any>(null); const [busy, setBusy] = useState(""); const [open, setOpen] = useState<string | null>(null);
  const [bulk, setBulk] = useState<any>(null);
  const act = async (k: string, fn: () => Promise<any>) => {
    setBusy(k); setErr(null);
    try { await fn(); await g.reload(); } catch (e) { setErr(e); } finally { setBusy(""); }
  };
  const d = g.data;
  return (
    <>
      <h2>Kênh mẫu</h2>
      <DemoBanner show={(d?.channels || []).some((c: any) => c.is_demo)} />
      <ErrorBox error={g.error || err} />
      {(d?.best_topics || []).length > 0 && <Card title="⭐ Nội dung đáng làm nhất (xếp chung mọi kênh mẫu)">
        <p className="small muted">Điểm 0–100: video mẫu vượt mức bình thường của chính kênh đó bao nhiêu lần (kênh nhỏ có video bùng nổ không thua kênh lớn),
          độ mới, câu hỏi người xem còn bỏ ngỏ, độ hợp kênh của bạn, và cùng chủ đề hút view ở nhiều kênh. Autopilot làm theo thứ tự này.</p>
        <table><thead><tr><th>#</th><th>Chủ đề</th><th>Điểm</th><th>Vì sao</th><th></th></tr></thead><tbody>
          {d.best_topics.map((t: any, i: number) => <tr key={t.id}>
            <td className="small">{i + 1}</td>
            <td className="small"><b>{t.title}</b> <Badge>{t.pillar}</Badge><div className="muted">từ {t.channel}{t.angle && <> · {t.angle}</>}</div></td>
            <td><Badge kind={t.score >= 70 ? "ok" : t.score >= 50 ? "info" : "warn"}>{t.score}</Badge></td>
            <td className="small muted">{(t.reasons || []).join(" · ")}</td>
            <td className="small"><button disabled={!!busy} onClick={() => act(`m${t.id}`, () => api(`/api/ref-topics/${t.id}/make`, { method: "POST" }))}>
              {busy === `m${t.id}` ? "Đang nghiên cứu…" : "Làm video ngay"}</button></td>
          </tr>)}</tbody></table>
      </Card>}
      <Card title="Thêm kênh mẫu">
        <p className="small">Dán link một kênh YouTube nhiều lượt xem. App đọc <b>toàn bộ video công khai</b> của kênh (tiêu đề, mô tả, tag, thời lượng,
          lượt xem) và <b>bình luận nổi bật</b>, phân tích vì sao kênh đó hút người xem, rồi lập <b>chủ đề mới</b> cho kênh của bạn: góc nhìn khác,
          đào sâu hơn, trả lời đúng câu hỏi người xem còn bỏ ngỏ. Mỗi chủ đề được <b>tự nghiên cứu từ nguồn gốc</b> rồi làm thành video dài và tải lên RIÊNG TƯ như mọi video khác.</p>
        <textarea rows={4} placeholder={"Mỗi dòng một link kênh, ví dụ:\nhttps://www.youtube.com/@kenh1\nhttps://www.youtube.com/@kenh2"} value={url}
          onChange={e => setUrl(e.target.value)} />
        <div className="row" style={{ marginTop: 6 }}>
          <input placeholder="Muốn học gì từ các kênh này? (không bắt buộc)" value={note} onChange={e => setNote(e.target.value)} style={{ flex: 3 }} />
          <button className="primary" disabled={!url.trim() || !!busy}
            onClick={() => act("add", async () => { const r = await api("/api/ref-channels/bulk", { method: "POST", json: { urls: url, note } }); setUrl(""); setNote("");
              setBulk(r); })}>
            {busy === "add" ? "Đang thêm…" : "Đọc & review các kênh"}</button>
        </div>
        {bulk && <p className="small">Đã thêm {bulk.added.length} kênh, app đang đọc lần lượt từng kênh rồi chấm điểm chung.
          {bulk.invalid.length > 0 && <> Link không hợp lệ: {bulk.invalid.map((x: any) => x.url).join(", ")}.</>}</p>}
        <p className="small muted">Lịch mỗi ngày: <b>{d?.hot_per_day ?? 1} video tin nóng</b>, {Math.max(0, (d?.target_per_day ?? 3) - (d?.hot_per_day ?? 1))} video còn lại theo kênh mẫu
          (chỉ tiêu {d?.target_per_day ?? 3} video/ngày; đổi ở <Link href="/settings/#ref">Thiết lập → Kênh mẫu</Link>).
          Hôm nay: tin nóng {d?.mix?.hot ?? 0}, kênh mẫu {d?.mix?.ref ?? 0} · video kế tiếp: <b>{d?.next === "ref" ? "kênh mẫu" : "tin nóng"}</b>.
          Không chép lời, hình hay thumbnail của kênh mẫu: YouTube coi đó là nội dung dùng lại (không cho kiếm tiền), chủ kênh gốc có thể báo vi phạm bản quyền.
          App không đọc được lời thoại video của kênh khác (YouTube chỉ cho chủ video tải phụ đề), và cũng không cần.</p>
      </Card>

      {(d?.channels || []).map((c: any) => {
        const st = CH_STATUS[c.status] || [c.status, "info"];
        const a = c.analysis || {};
        const topics = c.topics || [];
        const left = topics.filter((t: any) => ["new", "ready"].includes(t.status)).length;
        return (
          <Card key={c.id} title={<>{c.title || c.url} {c.is_demo && <Badge kind="demo">DEMO</Badge>}</>}
            right={<><Badge kind={st[1]}>{st[0]}</Badge>{" "}
              <button disabled={!!busy || ["reading", "analyzing"].includes(c.status)} onClick={() => act(`r${c.id}`, () => api(`/api/ref-channels/${c.id}/refresh`, { method: "POST" }))}>Đọc lại</button>{" "}
              <button disabled={!!busy} onClick={() => act(`e${c.id}`, () => api(`/api/ref-channels/${c.id}`, { method: "PATCH", json: { enabled: !c.enabled } }))}>{c.enabled ? "Tạm dừng" : "Bật lại"}</button>{" "}
              <button className="danger" disabled={!!busy} onClick={() => { if (window.confirm("Xoá kênh mẫu này? Video đã làm vẫn giữ nguyên.")) act(`d${c.id}`, () => api(`/api/ref-channels/${c.id}`, { method: "DELETE" })); }}>Xoá</button></>}>
            {c.error && <p className="small"><Badge kind="bad">{c.error}</Badge></p>}
            <p className="small muted"><a href={c.url} target="_blank" rel="noreferrer">{c.url}</a> · {num(c.subscribers)} người đăng ký ·
              đã đọc {num(c.video_count)}/{num(c.total_videos)} video ({num(c.total_views_read)} lượt xem) · đọc lúc {fmtDate(c.last_read_at)}
              {!c.enabled && <> · <Badge kind="warn">đang tạm dừng</Badge></>}</p>
            {c.note && <p className="small">Bạn muốn học: {c.note}</p>}
            {a.summary && <div className="grid g2">
              <div>
                <b className="small">Vì sao kênh này nhiều view</b>
                <p className="small">{a.summary}</p>
                <ul className="small">{(a.why_it_works || []).map((x: string, i: number) => <li key={i}>{x}</li>)}</ul>
                {(a.title_patterns || []).length > 0 && <p className="small muted">Kiểu tiêu đề: {a.title_patterns.join(" · ")}</p>}
                <p className="small muted">{a.audience && <>Khán giả: {a.audience}. </>}{a.best_length_minutes && <>Độ dài hiệu quả: ~{a.best_length_minutes} phút.</>}
                  {a.dropped_similar > 0 && <> Đã loại {a.dropped_similar} chủ đề giống video mẫu quá.</>}</p>
              </div>
              <div>
                <b className="small">Video nhiều view nhất</b>
                <table><tbody>{(c.top_videos || []).map((v: any) => <tr key={v.id}><td className="small">{v.title}</td><td className="small">{num(v.views)}</td><td className="small">{v.minutes ? `${v.minutes}′` : ""}</td></tr>)}</tbody></table>
              </div>
            </div>}
            {topics.length > 0 && <>
              <div className="row small" style={{ marginTop: 8 }}><b>Chủ đề mới cho kênh của bạn ({left} chưa làm / {topics.length})</b>
                <button className="right" onClick={() => setOpen(open === c.id ? null : c.id)}>{open === c.id ? "Thu gọn" : "Xem tất cả"}</button></div>
              <table><thead><tr><th>Chủ đề</th><th>Điểm</th><th>Video mẫu</th><th>Trạng thái</th><th></th></tr></thead><tbody>
                {(open === c.id ? topics : topics.slice(0, 5)).map((t: any) => {
                  const ts = T_STATUS[t.status] || [t.status, "info"];
                  return <tr key={t.id}>
                    <td className="small"><b>{t.title}</b> <Badge>{t.pillar}</Badge>
                      {t.angle && <div className="muted">Góc nhìn: {t.angle}</div>}
                      {(t.audience_questions || []).length > 0 && <div className="muted">Trả lời: {t.audience_questions.slice(0, 2).join(" · ")}</div>}
                      {t.error && <div><Badge kind="bad">{t.error}</Badge></div>}</td>
                    <td className="small"><b>{t.score}</b></td>
                    <td className="small">{num(t.ref_views)}</td>
                    <td className="small"><Badge kind={ts[1]}>{ts[0]}</Badge>{t.sources > 0 && <span className="muted"> {t.sources} nguồn</span>}</td>
                    <td className="small">{t.story_id ? <Link href={`/story/?id=${t.story_id}`}>Mở video →</Link> : <>
                      <button disabled={!!busy || t.status === "skipped"} onClick={() => act(`m${t.id}`, () => api(`/api/ref-topics/${t.id}/make`, { method: "POST" }))}>{busy === `m${t.id}` ? "Đang nghiên cứu…" : "Làm video ngay"}</button>{" "}
                      <button disabled={!!busy} onClick={() => act(`s${t.id}`, () => api(`/api/ref-topics/${t.id}/skip`, { method: "POST" }))}>{t.status === "skipped" ? "Bỏ bỏ qua" : "Bỏ qua"}</button></>}</td>
                  </tr>;
                })}</tbody></table>
            </>}
          </Card>);
      })}
      {d && !(d.channels || []).length && <p className="muted small">Chưa có kênh mẫu nào. Khi chưa có, mọi video vẫn làm từ tin nóng như trước.</p>}
    </>
  );
}
