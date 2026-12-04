"use client";
import { useEffect, useState } from "react";
import { api, fmtDate, getToken, mediaUrl, setToken } from "@/lib/api";
import { Badge, Card, ErrorBox, useLoad } from "@/components/ui";
import { ConfigPanel } from "@/components/config";

export default function Settings() {
  const [tok, setTok] = useState(""); const [err, setErr] = useState<any>(null);
  const [oauthMsg, setOauthMsg] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => {
    setTok(getToken());
    const q = new URLSearchParams(window.location.search);
    if (q.get("oauth_error")) setOauthMsg({ ok: false, text: q.get("oauth_error")! });
    else if (q.get("connected")) setOauthMsg({ ok: true, text: `Đã kết nối kênh ${q.get("connected")}. Nhớ bấm "Chọn làm kênh đích" nếu kênh chưa được chọn.` });
  }, []);
  const integ = useLoad<any>("/api/system/integrations");
  const st = useLoad<any>("/api/settings");
  const ch = useLoad<any[]>("/api/settings/channels");
  const voices = useLoad<any>("/api/voices");
  const src = useLoad<any[]>("/api/sources");
  const act = async (fn: () => Promise<any>, after?: () => void) => { setErr(null); try { await fn(); after?.(); } catch (e) { setErr(e); } };
  const kind = (v: string) => (v === "CONFIGURED" ? "ok" : v === "DEMO" ? "demo" : "bad") as any;
  const status = (k: string, v?: string) => v && <Badge kind={kind(v)}>{v}</Badge>;
  const changed = () => { integ.reload(); st.reload(); ch.reload(); src.reload(); };

  const integrations = (
    <Card title="Tình trạng kết nối" right={<Badge kind={integ.data?.mode === "demo" ? "demo" : "ok"}>{integ.data?.mode}</Badge>}>
      {integ.data && <table><tbody>
        {([["anthropic", "Claude (Anthropic)"], ["youtube", "YouTube"], ["telegram", "Telegram"], ["tts", "Giọng đọc VieNeu"], ["pixabay", "Pixabay (video/ảnh)"], ["pexels", "Pexels (key cũ)"],
          ["cloudflare", "Cloudflare (ảnh AI miễn phí)"], ["fal", "fal.ai (ảnh AI trả phí)"]] as [string, string][]).map(([k, label]) =>
          <tr key={k}><td>{label}</td><td>{status(k, integ.data[k])}</td></tr>)}
        <tr><td>Model Claude</td><td>{integ.data.anthropic_model}</td></tr><tr><td>TTS</td><td>{integ.data.tts_provider} · giọng {integ.data.voice}</td></tr>
      </tbody></table>}
      <p className="small muted">{integ.data?.privacy_policy}</p>
    </Card>);

  const login = (
    <Card title="Đăng nhập dashboard">
      <p className="small muted">Chỉ cần khi mở dashboard từ máy khác. Nhập mật khẩu chủ kênh hoặc biên tập viên (đặt ở phần trên). Lưu trong trình duyệt này.</p>
      <div className="row"><input type="password" value={tok} onChange={e => setTok(e.target.value)} placeholder="Bearer token" />
        <button onClick={() => { setToken(tok); location.reload(); }}>Lưu</button></div>
    </Card>);

  const channel = (
    <Card title="Kênh YouTube (OAuth)">
      <p className="small muted">Dùng OAuth 2.0 chính thức (không dùng cookie/mật khẩu). Cần dán client_secret.json ở phần trên trước. Khi cấp quyền, chọn đúng kênh; kênh khác ID kênh đích sẽ bị chặn.</p>
      <button onClick={() => act(async () => { const r = await api("/api/oauth/google/start"); location.href = r.authorization_url; })}>Kết nối kênh YouTube</button>
      <table style={{ marginTop: 10 }}><tbody>{(ch.data || []).map(c => <tr key={c.id}><td><b>{c.title}</b> {c.is_demo && <Badge kind="demo">DEMO</Badge>}<div className="small muted">{c.youtube_channel_id} · token {fmtDate(c.token_refreshed_at)}</div></td>
        <td>{c.selected ? <Badge kind="ok">Kênh đích</Badge> : <button onClick={() => act(() => api(`/api/settings/channels/${c.id}/select`, { method: "POST" }), ch.reload)}>Chọn làm kênh đích</button>}</td></tr>)}</tbody></table>
    </Card>);

  const automation = (
    <Card title="Autopilot & lịch quét tin">
      {st.data && <table><tbody>
        <tr><td>Autopilot</td><td><button onClick={() => act(() => api("/api/settings", { method: "PATCH", json: { autopilot_enabled: !st.data.autopilot_enabled } }), st.reload)}>{st.data.autopilot_enabled ? "Đang bật — Tắt" : "Đang tắt — Bật"}</button></td></tr>
        <tr><td>Lịch quét tin</td><td><button onClick={() => act(() => api("/api/settings", { method: "PATCH", json: { scan_schedule_enabled: !st.data.scan_schedule_enabled } }), st.reload)}>{st.data.scan_schedule_enabled ? `Mỗi ${st.data.scan_interval_hours}h — Tắt` : "Đang tắt — Bật"}</button></td></tr>
        <tr><td>Thời lượng mục tiêu</td><td>{st.data.duration_range?.join("–")} giây (đo bằng audio thật, không dưới 10 phút)</td></tr>
        <tr><td>Quyền riêng tư khi tải lên</td><td><Badge kind="ok">{st.data.privacy}</Badge></td></tr>
      </tbody></table>}
    </Card>);

  const voice = (
    <Card title="Chọn giọng đọc" right={voices.data?.is_demo && <Badge kind="demo">DEMO TTS</Badge>}>
      {voices.data?.error && <p className="small" style={{ color: "#ff9c90" }}>{voices.data.error}</p>}
      <select value={st.data?.voice || ""} onChange={e => act(() => api("/api/settings", { method: "PATCH", json: { voice: e.target.value } }), st.reload)}>
        {(voices.data?.voices || []).map((v: any) => <option key={v.voice_id} value={v.voice_id}>{v.label}</option>)}</select>
      <p className="small muted">Gợi ý thử “Quang Sơn” rồi so sánh đoạn mẫu 30 giây ở trang Biên tập. Clone giọng chỉ mở khi bạn xác nhận sở hữu/được phép dùng giọng mẫu.</p>
      <p className="small">Muốn video đọc bằng chính giọng của bạn? Thu giọng và huấn luyện ở trang <a href="/giong-rieng/">🎙️ Giọng riêng</a>.</p>
    </Card>);

  const sources = (
    <Card title="Nguồn tin (cho phép / chặn)">
      <table><tbody>{(src.data || []).map(x => <tr key={x.id}><td>{x.name}<div className="small muted">{x.domain} · cấp {x.trust_tier} {x.feed_url}</div></td>
        <td><button onClick={() => act(() => api(`/api/sources/${x.id}`, { method: "PATCH", json: { blocked: !x.blocked } }), src.reload)}>{x.blocked ? "Bỏ chặn" : "Chặn"}</button></td></tr>)}</tbody></table>
      <button style={{ marginTop: 8 }} onClick={() => { const name = prompt("Tên nguồn:"); const feed = prompt("RSS/Atom feed URL (chính thức):"); const domain = feed ? new URL(feed).hostname : "";
        const tier = Number(prompt("Cấp tin cậy (1 chính thức, 2 báo uy tín, 3 cộng đồng):", "2")); if (name && feed) act(() => api("/api/sources", { method: "POST", json: { name, feed_url: feed, domain, trust_tier: tier } }), src.reload); }}>Thêm nguồn RSS</button>
    </Card>);

  const thumb = <ThumbPreview />;

  return (
    <>
      <h2>Thiết lập & tài khoản</h2>
      {oauthMsg && <div className={oauthMsg.ok ? "hint" : "error"}><b>{oauthMsg.ok ? "Kết nối YouTube thành công." : "Kết nối YouTube chưa thành công."}</b> {oauthMsg.text}</div>}
      <ErrorBox error={err || integ.error} />
      <ConfigPanel onChanged={changed} status={integ.data} initialTab={oauthMsg ? "youtube" : undefined}
        extras={{ mode: integrations, security: login, youtube: channel, auto: automation, tts: voice, thumbnail: thumb, ai_images: <MascotCard /> }}
        extraTabs={[{ key: "sources", label: "Nguồn tin", section: "Sản xuất video", title: "Nguồn tin", node: sources }]} />
    </>
  );
}

function ThumbPreview() {
  const [title, setTitle] = useState("Sạc miễn phí đến 2027: người mua xe điện được lợi thật hay có bẫy?");
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<any>(null); const [r, setR] = useState<any>(null);
  const run = async () => {
    setBusy(true); setErr(null);
    try { setR(await api("/api/thumbnail/preview", { method: "POST", json: { title } })); } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Card title="Tạo thử thumbnail">
      <p className="small muted">Dùng prompt mẫu <b>đã lưu</b> ở trên (sửa prompt → bấm Lưu → Tạo thử). Ảnh nền AI tốn 1 lượt Cloudflare (miễn phí)
        hoặc ~0,003 USD nếu dùng fal.ai; chưa có Claude thì chữ lấy từ tiêu đề.</p>
      <div className="row"><input value={title} onChange={e => setTitle(e.target.value)} placeholder="Tiêu đề video mẫu" style={{ flex: 1 }} />
        <button className="primary" disabled={busy || !title.trim()} onClick={run}>{busy ? "Đang tạo… (~10–30 giây)" : "Tạo thử thumbnail"}</button></div>
      <ErrorBox error={err} />
      {r && <>
        {!r.ai_background && <div className="hint small" style={{ marginTop: 8 }}>Chưa vẽ được ảnh nền AI ({r.note}) — đang dùng nền dự phòng.
          Nhập Cloudflare ở tab Ảnh AI để có ảnh nền đẹp.</div>}
        <div className="grid g2" style={{ marginTop: 10 }}>
          {r.images.map((u: string, i: number) => <div key={u}><div className="small muted">Phương án {i ? "B" : "A"}</div>
            <img src={mediaUrl(u)} alt={`Thumbnail ${i ? "B" : "A"}`} style={{ width: "100%", borderRadius: 8, border: "1px solid var(--line)" }} /></div>)}
        </div>
        <details style={{ marginTop: 8 }}><summary>Prompt ảnh Phòng Đạo diễn đã viết ({r.brief.source === "dao_dien" ? "Claude" : "từ prompt mẫu"})</summary>
          <pre className="small">{r.brief.image_prompt_en}</pre>
          <div className="small">Chữ trên ảnh: <b>{r.brief.headline}</b> · tô màu: <b>{r.brief.highlight}</b></div></details>
      </>}
    </Card>
  );
}

function MascotCard() {
  const m = useLoad<any>("/api/mascot");
  const [busy, setBusy] = useState<string | null>(null); const [err, setErr] = useState<any>(null);
  const upload = async (pose: string, f?: File | null) => {
    if (!f) return;
    setBusy(pose); setErr(null);
    try { const fd = new FormData(); fd.append("file", f); await api(`/api/mascot/upload/${pose}`, { method: "POST", body: fd }); m.reload(); }
    catch (e) { setErr(e); } finally { setBusy(null); }
  };
  const del = async (pose: string) => { setErr(null); try { await api(`/api/mascot/custom/${pose}`, { method: "DELETE" }); m.reload(); } catch (e) { setErr(e); } };
  const d = m.data;
  return (
    <Card title="Linh vật dẫn chuyện" right={d && <Badge kind={d.choice === "tat" ? undefined : "ok"}>{d.choice === "tat" ? "đang tắt" : d.choice}</Badge>}>
      <p className="small muted">Chọn nhân vật ở ô <b>"Linh vật dẫn chuyện"</b> phía trên rồi bấm Lưu. Nhân vật đứng góc dưới bên phải ở ~10% số cảnh,
        trồi lên, nhún nhẹ, miệng mấp máy theo lời đọc; phụ đề các cảnh đó tự dời sang trái.</p>
      <ErrorBox error={err || m.error} />
      {d && <>
        {d.designs.map((x: any) => <div key={x.key} style={{ marginTop: 10 }}>
          <div className="small"><b>{x.key}</b> — {x.name}</div>
          <img src={mediaUrl(x.preview)} alt={x.name} style={{ width: "100%", maxWidth: 760, borderRadius: 8, border: "1px solid var(--line)" }} />
        </div>)}
        <h4 style={{ marginTop: 16 }}>Nhân vật riêng của kênh (chọn "rieng")</h4>
        <p className="small muted">Tải ảnh <b>PNG nền trong suốt</b>, mỗi tư thế một ảnh, nhân vật đứng thẳng, nhìn về bên trái. Bắt buộc có
          "Bình thường"; tư thế nào thiếu sẽ dùng ảnh "Bình thường". Có cả "Bình thường" và "Đang nói" thì miệng sẽ mấp máy.</p>
        <div className="grid g2">
          {Object.entries(d.poses).map(([pose, label]: any) => <div key={pose} className="row" style={{ alignItems: "center", gap: 8 }}>
            {d.custom[pose] ? <img src={mediaUrl(d.custom[pose])} alt={label} style={{ height: 90, background: "#eef0f4", borderRadius: 6 }} />
              : <div className="small muted" style={{ width: 75, height: 90, display: "flex", alignItems: "center" }}>chưa có</div>}
            <div><div className="small"><b>{label}</b></div>
              <input type="file" accept="image/png" disabled={busy !== null} onChange={e => upload(pose, e.target.files?.[0])} style={{ width: "auto" }} />
              {d.custom[pose] && <button className="small" onClick={() => del(pose)}>Xoá</button>}
              {busy === pose && <span className="small muted"> đang tải…</span>}</div>
          </div>)}
        </div>
        {d.choice === "rieng" && !d.custom_ready && <div className="error small" style={{ marginTop: 8 }}>Đang chọn "rieng" nhưng chưa có ảnh "Bình thường" — video sẽ chưa có linh vật.</div>}
      </>}
    </Card>
  );
}
