"use client";
import Link from "next/link";
import { useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, Card, ErrorBox, useLoad } from "@/components/ui";

const gb = (b?: number | null) => b == null ? "—" : b >= 1e9 ? `${(b / 1e9).toFixed(1).replace(".", ",")} GB` : `${Math.round(b / 1e6)} MB`;

/** Bộ nhớ: dữ liệu video trên máy, tự dọn video đã lên kênh sau N giờ, nút Dọn ngay. */
function StorageCard() {
  const st = useLoad<any>("/api/storage");
  const [busy, setBusy] = useState(false); const [res, setRes] = useState<any>(null); const [err, setErr] = useState<any>(null);
  const d = st.data;
  const run = async () => {
    setBusy(true); setErr(null);
    try { setRes(await api("/api/storage/cleanup", { method: "POST" })); st.reload(); } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Card title="💾 Bộ nhớ" right={d && (d.enabled ? <Badge kind="ok">Tự dọn sau {d.after_hours} giờ</Badge> : <Badge kind="warn">Tự dọn đang tắt</Badge>)}>
      {d ? <div className="row small" style={{ flexWrap: "wrap", gap: 14 }}>
        <span>Dữ liệu video trên máy: <b>{gb(d.artifacts_bytes)}</b></span>
        {Object.entries(d.caches || {}).map(([k, v]) => <span key={k}>{k === "_stock_cache" ? "Kho tư liệu" : k === "_ai_cache" ? "Ảnh AI" : "Giọng đọc"}: <b>{gb(v as number)}</b></span>)}
        <span>Ổ đĩa còn trống: <b>{gb(d.disk_free_bytes)}</b></span>
        <span>Đã dọn: <b>{d.cleaned_videos}</b> video ({gb(d.freed_total_bytes)})</span>
        <span>Chờ dọn: <b>{d.due_now}</b> video</span>
      </div> : <p className="muted small">Đang đo…</p>}
      <p className="small muted">Video đã tải lên YouTube quá {d?.after_hours ?? 24} giờ: app xoá MP4, âm thanh, ảnh từng cảnh; giữ thumbnail, phụ đề,
        kịch bản, SEO, lịch sử. Video đã bỏ: dọn sau {d?.rejected_days ?? 3} ngày. Kho đệm tư liệu/ảnh AI không dùng lại {d?.cache_keep_days ?? 14} ngày
        cũng được xoá. Chỉnh ở <Link href="/settings/#render">Thiết lập → Dựng video & job</Link>.</p>
      <div className="row"><button className="primary" disabled={busy} onClick={run}>{busy ? "Đang dọn…" : "🧹 Dọn ngay"}</button>
        {res && <span className="small">Đã dọn {res.stories} video, giải phóng <b>{gb(res.freed_bytes)}</b>.</span>}</div>
      <ErrorBox error={err || st.error} />
    </Card>
  );
}

export default function Analytics() {
  const a = useLoad<any>("/api/analytics");
  const c = useLoad<any>("/api/costs");
  const au = useLoad<any[]>("/api/audit?limit=60");
  return (
    <>
      <h2>Phân tích & chi phí</h2>
      <ErrorBox error={a.error || c.error} />
      <div className="grid g3">
        <Card title="Đã tải RIÊNG TƯ"><div className="kpi">{a.data?.uploaded_private ?? 0}</div></Card>
        <Card title="Chủ kênh đã tự công khai (quan sát)"><div className="kpi">{a.data?.observed_public_by_owner ?? 0}</div></Card>
        <Card title="Cơ cấu trụ cột"><div className="row">{(a.data?.pillar_mix || []).map((p: any) => <Badge key={p.pillar}>{p.pillar}: {p.count}</Badge>)}</div></Card>
      </div>
      <StorageCard />
      <Card title="YouTube Analytics (chỉ đọc)"><p className="small muted">{a.data?.note} Ứng dụng không tự sửa tiêu đề/thumbnail của video đang công khai.</p></Card>
      <div className="grid g2">
        <Card title="Chi phí API theo dịch vụ"><table><thead><tr><th>Dịch vụ</th><th>Đơn vị</th><th>Số lượng</th><th>USD ước tính</th></tr></thead><tbody>
          {(c.data?.by_service || []).map((r: any, i: number) => <tr key={i}><td>{r.service} {r.is_demo && <Badge kind="demo">DEMO</Badge>}</td><td>{r.unit_type}</td><td>{r.units}</td><td>{r.usd}</td></tr>)}</tbody></table>
          {!c.data?.by_service?.length && <p className="small muted">Chưa có chi phí (chế độ DEMO không gọi API trả phí).</p>}</Card>
        <Card title="Thời gian tính toán theo job"><table><thead><tr><th>Job</th><th>Số lần</th><th>Giây</th></tr></thead><tbody>
          {(c.data?.compute || []).map((r: any) => <tr key={r.job_type}><td>{r.job_type}</td><td>{r.runs}</td><td>{r.seconds}</td></tr>)}</tbody></table></Card>
      </div>
      <Card title="Nhật ký kiểm toán (audit log)"><table><tbody>{(au.data || []).map((x, i) => <tr key={i}><td className="small">{fmtDate(x.at)}</td><td className="small">{x.actor}</td><td className="small">{x.action}</td><td className="small muted">{x.entity_type} {x.entity_id?.slice?.(0, 8)} {JSON.stringify(x.details).slice(0, 140)}</td></tr>)}</tbody></table></Card>
    </>
  );
}
