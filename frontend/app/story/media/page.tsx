"use client";
import { Suspense, useState } from "react";
import { api, fmtTime, mediaUrl } from "@/lib/api";
import { Badge, Card, ErrorBox } from "@/components/ui";
import { StoryHeader, useStory } from "@/components/story";

const COLORS: Record<string, string> = { title: "#2ecc71", broll: "#5d6d7e", keypoint: "#2980b9", stat: "#16a085", fact: "#3498db",
  question: "#1abc9c", formula: "#9b59b6", timeline: "#f1c40f", pros_cons: "#e67e22", credits: "#95a5a6",
  slide_section: "#c0392b", slide_bullets: "#e74c3c", slide_compare: "#d35400", slide_icons: "#f39c12", slide_stat: "#27ae60", end_screen: "#7f8c8d", cartoon: "#8e44ad", flag: "#c0392b", slide_comment: "#2c3e50" };
const LABEL: Record<string, string> = { title: "mở đầu", broll: "video nền", keypoint: "chữ nhấn", stat: "số liệu", fact: "dữ kiện",
  question: "câu hỏi", formula: "phép tính", timeline: "mốc thời gian", pros_cons: "lợi/rủi ro", credits: "nguồn",
  slide_section: "thẻ chia đoạn", slide_bullets: "slide danh sách", slide_compare: "slide so sánh", slide_icons: "slide icon", slide_stat: "slide số liệu", end_screen: "màn kết", cartoon: "hoạt hình chibi", flag: "cờ bay", slide_comment: "linh vật bình luận" };

function Media() {
  const { data: s, error, reload } = useStory();
  const [err, setErr] = useState<any>(null);
  const total = s?.scenes?.length ? s.scenes[s.scenes.length - 1].end : 0;
  const review = async (a: any, status: string) => {
    setErr(null);
    const body: any = { review_status: status };
    if (status === "approved" && !a.license?.name) {
      body.license_name = prompt("Tên giấy phép (vd: Owner-provided, CC BY 4.0):") || undefined;
      body.permission_proof = prompt("Bằng chứng quyền sử dụng (hợp đồng/email/URL):") || undefined;
      body.attribution_text = prompt("Ghi công (nếu giấy phép yêu cầu):") || undefined;
    } else if (status === "rejected") body.note = prompt("Lý do loại:") || "";
    try { await api(`/api/assets/${a.id}`, { method: "PATCH", json: body }); reload(); } catch (e) { setErr(e); }
  };
  return (
    <>
      <ErrorBox error={error} />
      <StoryHeader s={s} active="media" reload={reload} />
      <ErrorBox error={err} />
      {s && <>
        {s.plan && <PlanCard p={s.plan} scenes={s.scenes || []} />}
        <Card title={`Timeline (${s.scenes?.length || 0} cảnh · ${fmtTime(total)})`} right={<button onClick={async () => { try { await api(`/api/stories/${s.id}/render`, { method: "POST" }); reload(); } catch (e) { setErr(e); } }}>Dựng lại</button>}>
          <div className="timeline">{(s.scenes || []).map((c: any) => <div key={c.idx} title={`${c.visual_type} ${fmtTime(c.start)}–${fmtTime(c.end)}`}
            style={{ left: `${(c.start / total) * 100}%`, width: `${((c.end - c.start) / total) * 100}%`, background: COLORS[c.visual_type] || "#555" }}>{c.visual_type}</div>)}</div>
          <div className="row small" style={{ marginTop: 6 }}>{Object.entries(COLORS).map(([k, v]) => <span key={k}><span style={{ display: "inline-block", width: 10, height: 10, background: v, borderRadius: 2 }} /> {LABEL[k] || k}</span>)}</div>
        </Card>
        <Card title="Cảnh">
          <div className="thumbs">{(s.scenes || []).map((c: any) => <div key={c.idx}><img src={mediaUrl(c.image_url)} alt={c.caption} loading="lazy" />
            <div className="small"><b>#{c.idx}</b> {fmtTime(c.start)}–{fmtTime(c.end)} <Badge>{LABEL[c.visual_type] || c.visual_type}</Badge> {c.asset_ids.length ? <Badge kind="ok">{c.payload?.bg?.kind === "video" ? "video" : "ảnh"}</Badge> : <Badge>đồ họa nội bộ</Badge>}
              {c.payload?.query && <div className="muted">🔎 {c.payload.query}</div>}
              {c.claim_ids.map((x: string) => <Badge key={x} kind="info">{x}</Badge>)}</div></div>)}</div>
        </Card>
        <Card title="Tư liệu & giấy phép" right={<button onClick={async () => { try { await api(`/api/stories/${s.id}/assets/search`, { method: "POST" }); reload(); } catch (e) { setErr(e); } }}>Tìm tư liệu</button>}>
          <table><thead><tr><th>Nguồn</th><th>Mô tả</th><th>Giấy phép</th><th>Trạng thái</th><th></th></tr></thead><tbody>
            {s.assets.map((a: any) => <tr key={a.id}><td>{a.provider} {a.is_demo && <Badge kind="demo">DEMO</Badge>}<div className="small muted">{a.creator}</div></td>
              <td className="small">{a.scene_description} {a.is_illustration && <Badge kind="warn">minh họa</Badge>}</td>
              <td className="small">{a.license?.name || <span style={{ color: "#ff9c90" }}>THIẾU</span>}<div className="muted">{a.license?.attribution}</div></td>
              <td><Badge kind={a.review_status === "approved" ? "ok" : a.review_status === "rejected" ? "bad" : "warn"}>{a.review_status}</Badge><div className="small muted">{a.rejection_reason}</div></td>
              <td className="row"><button onClick={() => review(a, "approved")}>Duyệt</button><button onClick={() => review(a, "rejected")}>Loại</button></td></tr>)}
          </tbody></table>
          <p className="small muted">Ảnh tìm từ web/Google chỉ là tham chiếu, không bao giờ được tải tự động. Asset thiếu bằng chứng quyền sử dụng bị loại và thay bằng đồ họa tự dựng.</p>
        </Card>
      </>}
    </>
  );
}

const STYLE: Record<string, string> = { stock: "video tư liệu", hoat_hinh: "hoạt hình vẽ tay", giai_thich: "giải thích (tư liệu + slide)" };

function PlanCard({ p, scenes }: { p: any; scenes: any[] }) {
  const count = (f: (c: any) => boolean) => scenes.filter(f).length;
  const allClaude = p.scenes > 0 && p.by_claude === p.scenes;
  const none = p.by_claude === 0;
  return (
    <Card title="Kế hoạch hình ảnh" right={<Badge kind={allClaude ? "ok" : none ? "warn" : "info"}>
      {allClaude ? "Claude lập toàn bộ" : none ? "Tự dò (không có Claude)" : `Claude ${p.by_claude}/${p.scenes} cảnh`}</Badge>}>
      <div className="row small" style={{ flexWrap: "wrap", gap: 14 }}>
        <span>Kiểu hình: <b>{STYLE[p.style] || p.style}</b></span>
        <span>Cảnh do Claude chọn hình: <b>{p.by_claude}</b> / {p.scenes}{p.by_rules ? ` (tự dò ${p.by_rules})` : ""}</span>
        <span>Từ khoá tìm tư liệu: <b>{p.queries}</b></span>
        {p.main_subject && <span>Chủ đề hình chính: <b>{p.main_subject}</b></span>}
      </div>
      <div className="row small" style={{ flexWrap: "wrap", gap: 14, marginTop: 6 }}>
        <span>Slide: <b>{count(c => c.visual_type?.startsWith("slide_"))}</b>{p.claude_slides ? ` (Claude đề xuất ${p.claude_slides})` : ""}</span>
        <span>Tranh chibi: <b>{count(c => c.visual_type === "cartoon")}</b>{p.cartoons_planned ? ` / định vẽ ${p.cartoons_planned}` : ""}</span>
        <span>Cờ bay: <b>{count(c => c.visual_type === "flag")}</b></span>
        <span>Linh vật: <b>{count(c => c.payload?.bg?.mascot)}</b> cảnh</span>
        <span>Ảnh AI đã tạo: <b>{p.ai_images_made}</b></span>
      </div>
      {none && <div className="hint small" style={{ marginTop: 8 }}>Video này chọn hình bằng cách tự dò từ khoá (chưa nhập Claude API key, hết ngân sách Phòng Đạo diễn,
        hoặc Claude lỗi). Có Claude thì hình, chữ nhấn, slide và tranh chibi sát nội dung hơn.</div>}
      {[...(p.notes || []), ...(p.errors || [])].length > 0 && <ul className="small muted" style={{ marginTop: 6 }}>
        {[...(p.notes || []), ...(p.errors || [])].map((n: string, i: number) => <li key={i}>{n}</li>)}</ul>}
    </Card>
  );
}

export default function Page() {
  return <Suspense fallback={<p className="muted">Đang tải…</p>}><Media /></Suspense>;
}
