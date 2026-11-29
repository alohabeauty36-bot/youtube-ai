"use client";
import Link from "next/link";
import { useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, Card, ErrorBox, useLoad } from "./ui";

const STATUS: Record<string, [string, "ok" | "warn" | "bad" | "info"]> = {
  done: ["Đã đạt", "ok"], on_track: ["Đúng tiến độ", "ok"], behind: ["Chậm tiến độ", "warn"], blocked: ["Đang bị chặn", "bad"],
};
const LEVEL: Record<string, "bad" | "warn" | "info"> = { block: "bad", warn: "warn", info: "info" };
const fmt = (v: any, unit?: string) => (v === null || v === undefined ? "—" : unit === "USD" ? `$${Number(v).toFixed(2)}` : Number(v).toLocaleString("vi-VN"));

/** Mục tiêu & tiến độ: chỉ tiêu ngày/tuần/tháng + KPI kênh + điểm nghẽn kèm nút sửa. compact = chỉ 3 chỉ tiêu video + điểm nghẽn. */
export function GoalsCard({ compact = false }: { compact?: boolean }) {
  const g = useLoad<any>("/api/goals", () => 60000);
  const [err, setErr] = useState<any>(null); const [busy, setBusy] = useState(""); const [msg, setMsg] = useState("");
  const d = g.data;
  const act = async (k: string, fn: () => Promise<any>) => {
    setBusy(k); setErr(null); setMsg("");
    try { const r = await fn(); if (r?.reason || r?.story_id) setMsg(r.story_id ? "Đã mở thêm một video để bù chỉ tiêu." : r.reason); await g.reload(); }
    catch (e) { setErr(e); } finally { setBusy(""); }
  };
  const fix = (a: string) => a === "autopilot_on" ? api("/api/settings", { method: "PATCH", json: { autopilot_enabled: true } })
    : api("/api/settings", { method: "PATCH", json: { scan_schedule_enabled: true } });
  if (!d) return <Card title="🎯 Mục tiêu kênh"><ErrorBox error={g.error} /><p className="muted small">Đang tải…</p></Card>;
  const ov = STATUS[d.overall] || ["", "info"];
  const goals = compact ? d.goals.slice(0, 3) : d.goals;
  const maxWeek = Math.max(d.target_per_day, ...d.week.map((w: any) => w.done), 1);
  return (
    <Card title={<>🎯 Mục tiêu kênh — chỉ tiêu <b>{d.target_per_day} video/ngày</b>{d.growth_raised && <span className="muted small"> (Ban Tăng trưởng nâng từ {d.owner_target})</span>}</>}
      right={<><Badge kind={ov[1]}>{ov[0]}</Badge>{" "}
        <button disabled={!!busy} onClick={() => act("cu", () => api("/api/goals/catch-up", { method: "POST" }))}>{busy === "cu" ? "Đang bù…" : "Bù chỉ tiêu ngay"}</button></>}>
      <ErrorBox error={err || g.error} />
      {msg && <p className="small">{msg}</p>}
      <div className="grid g3">
        {goals.map((x: any) => {
          const st = STATUS[x.status] || ["", "info"];
          const pct = x.target ? Math.min(100, (Number(x.done || 0) / Number(x.target)) * 100) : 0;
          return (
            <div key={x.key}>
              <div className="row small"><b>{x.label}</b><span className="right"><Badge kind={st[1]}>{st[0]}</Badge></span></div>
              <div className="kpi">{fmt(x.done, x.unit)} <span className="muted small">/ {fmt(x.target, x.unit)} {x.unit !== "USD" && x.unit}</span></div>
              <div className="bar"><div className={x.status === "behind" ? "warn" : x.status === "blocked" ? "bad" : ""} style={{ width: `${pct}%` }} /></div>
              {x.key === "today" && <p className="small muted">Đang làm: {x.in_progress} · cần có {x.expected_now} lúc này
                {x.mix && x.mix.ref_target > 0 && <> · tin nóng {x.mix.hot}/{x.mix.hot_target}, <Link href="/channels/">kênh mẫu</Link> {x.mix.ref}/{x.mix.ref_target}</>}</p>}
              {x.projected !== undefined && <p className="small muted">Dự báo: {fmt(x.projected, x.unit)}</p>}
              {x.note && <p className="small muted">{x.note}</p>}
            </div>);
        })}
      </div>
      {!compact && <div style={{ marginTop: 8 }}>
        <div className="small"><b>7 ngày gần nhất</b> <span className="muted">(cột = video tải lên, vạch = chỉ tiêu)</span></div>
        <svg viewBox="0 0 700 110" width="100%" role="img" aria-label="Video tải lên 7 ngày gần nhất">
          {d.week.map((w: any, i: number) => {
            const x = 20 + i * 96, h = (w.done / maxWeek) * 70, ty = 80 - (w.target / maxWeek) * 70;
            return <g key={w.day}>
              <rect x={x} y={80 - h} width={56} height={h} rx={3} fill={w.done >= w.target ? "var(--ok)" : "var(--warn)"} />
              <line x1={x - 6} x2={x + 62} y1={ty} y2={ty} stroke="var(--muted)" strokeDasharray="4 3" />
              <text x={x + 28} y={76 - h} fontSize={12} textAnchor="middle" fill="var(--fg, #fff)">{w.done}</text>
              <text x={x + 28} y={100} fontSize={11} textAnchor="middle" fill="var(--muted)">{w.day.slice(8)}/{w.day.slice(5, 7)}</text>
            </g>;
          })}
        </svg>
      </div>}
      <div style={{ marginTop: 6 }}>
        <div className="small"><b>{d.issues.length ? "Điểm nghẽn cần xử lý" : "Không có điểm nghẽn"}</b></div>
        {d.issues.map((i: any) => (
          <div key={i.key} className="check">
            <span style={{ minWidth: 52 }}><Badge kind={LEVEL[i.level]}>{i.level === "block" ? "chặn" : i.level === "warn" ? "chậm" : "lưu ý"}</Badge></span>
            <span><b className="small">{i.title}</b> <span className="muted small">{i.detail}</span>{" "}
              {i.action && <button disabled={!!busy} onClick={() => act(i.key, () => fix(i.action))}>{i.action === "autopilot_on" ? "Bật Autopilot" : "Bật lịch quét"}</button>}
              {i.href && !i.action && <Link className="small" href={i.href}>Sửa →</Link>}</span>
          </div>))}
      </div>
      {!compact && <p className="small muted">
        Tin chưa làm: {d.supply.ready_autopilot} tin ≥ {d.supply.score_autopilot} điểm, {d.supply.ready_shortlist} tin ≥ {d.supply.score_shortlist} điểm
        · quét gần nhất {d.supply.last_scan_at ? fmtDate(d.supply.last_scan_at) : "—"}
        {d.pipeline_hours && <> · mỗi video ~{d.pipeline_hours} giờ máy → tối đa ~{d.capacity_per_day}/ngày</>}
        {" "}· ngân sách đủ ~{d.budget.afford_per_day} video/ngày. Video hỏng hoặc chờ bạn không chiếm suất: Autopilot tự mở tin khác bù.</p>}
      {compact && <Link className="small" href="/growth/">Xem đủ mục tiêu (lượt xem, doanh thu, YPP) →</Link>}
    </Card>
  );
}
