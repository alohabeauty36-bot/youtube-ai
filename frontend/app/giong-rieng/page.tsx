"use client";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { api, fmtDate, fmtTime, mediaUrl } from "@/lib/api";
import { Badge, Card, ErrorBox, useLoad } from "@/components/ui";

/** 🎙️ Giọng riêng: thu giọng chủ kênh → huấn luyện LoRA cho VieNeu-TTS v3 Turbo → dùng làm giọng đọc video. */

const RUNNING = ["queued", "preparing", "training", "packaging"];
const QUALITY: Record<string, [string, "ok" | "warn" | "bad"]> = {
  tot: ["Đủ tốt (≥ 10 phút, ≥ 100 câu)", "ok"], du: ["Đủ tối thiểu — nên thu thêm", "warn"], thieu: ["Chưa đủ để huấn luyện", "bad"],
};

function pct(a: number, b: number) { return Math.max(0, Math.min(100, b ? (a / b) * 100 : 0)); }

function EnvCard({ env, reload }: { env: any; reload: (force?: boolean) => void }) {
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<any>(null);
  const run = async (fn: () => Promise<any>, force = false) => {
    setBusy(true); setErr(null);
    try { await fn(); reload(force); } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  if (!env) return null;
  const tk = env.toolkit || {};
  return (
    <Card title="Máy của bạn có huấn luyện được không?" right={env.ready ? <Badge kind="ok">Sẵn sàng huấn luyện</Badge> : <Badge kind="warn">Chưa sẵn sàng</Badge>}>
      <div className="row small">
        <span>GPU: {env.cuda ? <b>{env.gpu} · {env.vram_gb} GB VRAM</b> : <span style={{ color: "#ffe17a" }}>không thấy GPU NVIDIA (CUDA)</span>}</span>
        <span className="muted">· PyTorch {env.torch || "chưa cài"} · Python {env.python}</span>
        <span className="muted">· Bộ công cụ VieNeu {tk.tag}: {tk.ready ? "đã có" : tk.state === "downloading" ? "đang tải…" : "chưa có"}</span>
      </div>
      {(env.problems || []).length > 0 && <ul className="small" style={{ color: "#ffd0ca" }}>{env.problems.map((p: string, i: number) => <li key={i}>{p}</li>)}</ul>}
      {(env.notes || []).length > 0 && <ul className="small muted">{env.notes.map((p: string, i: number) => <li key={i}>{p}</li>)}</ul>}
      {tk.error && <p className="small" style={{ color: "#ff9c90" }}>{tk.error}</p>}
      <div className="row">
        {!tk.ready && <button className="primary" disabled={busy || tk.state === "downloading"} onClick={() => run(() => api("/api/voice-lora/toolkit", { method: "POST" }))}>
          {tk.state === "downloading" ? "Đang tải bộ công cụ…" : "⬇️ Tải bộ công cụ huấn luyện"}</button>}
        <button disabled={busy} onClick={() => run(async () => { await api("/api/voice-lora/env?force=1"); }, true)}>Kiểm tra lại</button>
        <span className="small muted">Chưa có GPU vẫn thu giọng được ngay; huấn luyện sau trên máy có card NVIDIA (chép thư mục <code>data/voice_lora</code> sang).</span>
      </div>
      <ErrorBox error={err} />
    </Card>
  );
}

function NewVoice({ consentText, onCreated }: { consentText?: string; onCreated: (slug: string) => void }) {
  const [name, setName] = useState(""); const [gender, setGender] = useState(""); const [desc, setDesc] = useState(""); const [consent, setConsent] = useState(false);
  const [err, setErr] = useState<any>(null); const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true); setErr(null);
    try { const p = await api("/api/voice-lora", { method: "POST", json: { name, gender, description: desc, consent } }); setName(""); setDesc(""); setConsent(false); onCreated(p.slug); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <div>
      <div className="row">
        <input style={{ flex: 2 }} value={name} onChange={e => setName(e.target.value)} placeholder="Tên giọng (hiện trong danh sách giọng đọc), vd: Giọng Tuấn" />
        <select style={{ width: "auto" }} value={gender} onChange={e => setGender(e.target.value)}>
          <option value="">Giới tính: không ghi</option><option value="male">Nam</option><option value="female">Nữ</option></select>
        <input style={{ flex: 2 }} value={desc} onChange={e => setDesc(e.target.value)} placeholder="Mô tả ngắn, vd: Nam · Bắc · trầm ấm" />
        <button className="primary" disabled={busy || name.trim().length < 2 || !consent} onClick={go}>＋ Tạo giọng</button>
      </div>
      <label className="small row" style={{ marginTop: 6, alignItems: "flex-start", flexWrap: "nowrap" }}>
        <input type="checkbox" style={{ width: "auto", marginTop: 3 }} checked={consent} onChange={e => setConsent(e.target.checked)} />
        <span>{consentText || "Tôi xác nhận đây là giọng của chính tôi, hoặc người đọc đã đồng ý cho huấn luyện."} Không dùng giọng người khác khi chưa được phép.</span>
      </label>
      <ErrorBox error={err} />
    </div>
  );
}

function pickMime(): string {
  const MR: any = typeof window !== "undefined" ? (window as any).MediaRecorder : null;
  if (!MR) return "";
  for (const m of ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"]) if (MR.isTypeSupported?.(m)) return m;
  return "";
}

/** Phòng thu: đọc từng câu, bấm Ghi/Dừng (hoặc phím cách). Dừng là tự gửi lên và chấm chất lượng. */
function Studio({ slug, disabled, onSaved }: { slug: string; disabled: boolean; onSaved: () => void }) {
  const sents = useLoad<any>(`/api/voice-lora/${slug}/sentences`);
  const list: any[] = sents.data?.sentences || [];
  const [idx, setIdx] = useState<number | null>(null);
  const [rec, setRec] = useState(false); const [secs, setSecs] = useState(0); const [level, setLevel] = useState(0); const [peakHit, setPeakHit] = useState(false);
  const [last, setLast] = useState<any>(null); const [err, setErr] = useState<any>(null); const [saving, setSaving] = useState(false);
  const [own, setOwn] = useState(""); const [ownMsg, setOwnMsg] = useState("");
  const streamRef = useRef<MediaStream | null>(null); const mrRef = useRef<any>(null); const chunks = useRef<Blob[]>([]);
  const raf = useRef<number>(0); const t0 = useRef(0); const ctxRef = useRef<AudioContext | null>(null); const anRef = useRef<AnalyserNode | null>(null);

  useEffect(() => { // vị trí đầu: câu đầu tiên chưa thu
    if (idx === null && list.length) { const i = list.findIndex(s => !s.clip_id); setIdx(i < 0 ? 0 : i); }
  }, [list, idx]);
  useEffect(() => () => { cancelAnimationFrame(raf.current); streamRef.current?.getTracks().forEach(t => t.stop()); ctxRef.current?.close(); }, []);

  const cur = idx !== null ? list[idx] : null;
  const done = list.filter(s => s.clip_id).length;

  const upload = useCallback(async (blob: Blob, mime: string, sentence: any) => {
    setSaving(true); setErr(null);
    try {
      const ext = mime.includes("mp4") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
      const fd = new FormData();
      fd.append("file", blob, `rec.${ext}`); fd.append("text", sentence.text); fd.append("sentence_key", sentence.key); fd.append("source", "record");
      const r = await api(`/api/voice-lora/${slug}/clips`, { method: "POST", body: fd });
      setLast(r.clip);
      const fresh = await api(`/api/voice-lora/${slug}/sentences`); sents.setData(fresh);
      if (!r.clip.blocking?.length) { // sang câu chưa thu kế tiếp
        const arr: any[] = fresh.sentences; const pos = arr.findIndex((s: any) => s.key === sentence.key);
        const nxt = arr.findIndex((s: any, i: number) => i > pos && !s.clip_id);
        setIdx(nxt >= 0 ? nxt : Math.min(pos + 1, arr.length - 1));
      }
      onSaved();
    } catch (e) { setErr(e); } finally { setSaving(false); }
  }, [slug, onSaved, sents]);

  const start = useCallback(async () => {
    if (!cur || rec || saving) return;
    setErr(null); setLast(null); setPeakHit(false);
    try {
      if (!streamRef.current) // tắt xử lý tự động của trình duyệt: dữ liệu huấn luyện cần giọng tự nhiên
        streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 } });
      const stream = streamRef.current;
      const mime = pickMime();
      const mr = new (window as any).MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      chunks.current = [];
      const sentence = cur;
      mr.ondataavailable = (e: any) => { if (e.data?.size) chunks.current.push(e.data); };
      mr.onstop = () => { cancelAnimationFrame(raf.current); setLevel(0); upload(new Blob(chunks.current, { type: mr.mimeType || mime }), mr.mimeType || mime, sentence); };
      if (!ctxRef.current || !anRef.current) { // đo mức micro: dựng một lần cho cả phiên
        ctxRef.current = new AudioContext();
        anRef.current = ctxRef.current.createAnalyser(); anRef.current.fftSize = 1024;
        ctxRef.current.createMediaStreamSource(stream).connect(anRef.current);
      }
      if (ctxRef.current.state === "suspended") await ctxRef.current.resume();
      const an = anRef.current;
      const buf = new Float32Array(an.fftSize);
      const tick = () => {
        an.getFloatTimeDomainData(buf);
        let pk = 0; for (const v of buf) pk = Math.max(pk, Math.abs(v));
        setLevel(pk); if (pk > 0.98) setPeakHit(true);
        const s = (performance.now() - t0.current) / 1000; setSecs(s);
        if (s > 15.2 && mrRef.current?.state === "recording") { mrRef.current.stop(); setRec(false); return; } // quá 15 giây: tự dừng
        raf.current = requestAnimationFrame(tick);
      };
      t0.current = performance.now(); mr.start(); mrRef.current = mr; setRec(true); tick();
    } catch (e: any) {
      setErr(e?.name === "NotAllowedError" ? new Error("Trình duyệt chưa cho dùng micro — bấm biểu tượng ổ khoá cạnh địa chỉ trang và cho phép Micro.") : e);
    }
  }, [cur, rec, saving, upload]);

  const stop = useCallback(() => { if (mrRef.current?.state === "recording") mrRef.current.stop(); setRec(false); }, []);

  useEffect(() => { // phím cách: ghi / dừng
    const h = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (e.code !== "Space" || ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(tag) || disabled) return;
      e.preventDefault(); rec ? stop() : start();
    };
    window.addEventListener("keydown", h); return () => window.removeEventListener("keydown", h);
  }, [rec, start, stop, disabled]);

  const addOwn = async () => {
    setOwnMsg("");
    try { const r = await api(`/api/voice-lora/${slug}/sentences`, { method: "POST", json: { text: own } }); sents.setData(r); setOwn(""); setOwnMsg(`Đã thêm ${r.added} câu vào cuối danh sách.`); }
    catch (e: any) { setOwnMsg(String(e.message || e)); }
  };

  if (!list.length) return <Card title="Phòng thu"><p className="muted">Đang tải danh sách câu…</p></Card>;
  return (
    <Card title={<>🎙️ Phòng thu — câu {(idx ?? 0) + 1}/{list.length}</>} right={<span className="small muted">Đã thu {done}/{list.length} câu</span>}>
      <div className="bar"><div style={{ width: `${pct(done, list.length)}%` }} /></div>
      <div style={{ fontSize: 22, lineHeight: 1.5, padding: "18px 14px", margin: "10px 0", background: "#0d1626", border: `1px solid ${rec ? "#2a8c53" : "var(--line)"}`, borderRadius: 10 }}>
        {cur?.text} {cur?.clip_id && <Badge kind="ok">đã thu</Badge>}
      </div>
      <div className="row">
        <button onClick={() => setIdx(Math.max(0, (idx ?? 0) - 1))} disabled={rec || !idx}>◀ Câu trước</button>
        {!rec ? <button className="primary" style={{ minWidth: 170 }} disabled={disabled || saving} onClick={start}>{saving ? "Đang chấm…" : cur?.clip_id ? "⏺ Thu lại (phím cách)" : "⏺ Ghi (phím cách)"}</button>
          : <button className="danger" style={{ minWidth: 170 }} onClick={stop}>⏹ Dừng · {secs.toFixed(1)}s</button>}
        <button onClick={() => setIdx(Math.min(list.length - 1, (idx ?? 0) + 1))} disabled={rec}>Câu sau ▶</button>
        <div style={{ flex: 1, minWidth: 160 }}>
          <div className="bar" title="Mức tín hiệu micro"><div className={level > 0.95 ? "bad" : level < 0.05 && rec ? "warn" : ""} style={{ width: `${Math.min(100, level * 100)}%` }} /></div>
        </div>
      </div>
      {rec && secs > 12 && <p className="small" style={{ color: "#ffe17a" }}>Sắp chạm giới hạn 15 giây của mỗi câu.</p>}
      {peakHit && <p className="small" style={{ color: "#ff9c90" }}>Tín hiệu chạm đỉnh (rè) — lùi xa micro hoặc giảm độ nhạy micro rồi thu lại.</p>}
      {disabled && <p className="small muted">Đang huấn luyện — tạm khoá phòng thu.</p>}
      {last && <div className={last.blocking?.length ? "error" : "hint"} style={{ marginTop: 10 }}>
        <div className="row"><b>{last.blocking?.length ? "❌ Chưa dùng được" : last.issues?.length ? "⚠️ Dùng được, nên thu lại" : "✅ Tốt"}</b>
          <span className="small">{last.duration}s · ồn nền {last.noise_db} dB · {last.chars_per_sec} ký tự/giây</span>
          <audio src={mediaUrl(last.url)} controls style={{ height: 30 }} /></div>
        {[...(last.blocking || []), ...(last.issues || [])].map((m: string, i: number) => <div key={i} className="small">• {m}</div>)}
      </div>}
      <ErrorBox error={err} />
      <details style={{ marginTop: 10 }}>
        <summary>Thêm câu của riêng bạn (vd. dán một bài luận cũ — câu đúng văn phong kênh giúp giọng hợp video hơn)</summary>
        <textarea style={{ minHeight: 120 }} value={own} onChange={e => setOwn(e.target.value)} placeholder="Dán đoạn văn — app tự tách câu, giữ câu đọc được trong 3–15 giây." />
        <div className="row" style={{ marginTop: 6 }}><button disabled={own.trim().length < 12} onClick={addOwn}>Thêm vào danh sách câu</button><span className="small muted">{ownMsg}</span></div>
      </details>
    </Card>
  );
}

function UploadCard({ slug, disabled, onDone }: { slug: string; disabled: boolean; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null); const [text, setText] = useState(""); const [zip, setZip] = useState<File | null>(null);
  const [msg, setMsg] = useState<any>(null); const [err, setErr] = useState<any>(null); const [busy, setBusy] = useState(false);
  const send = async (path: string, f: File, extra: Record<string, string> = {}) => {
    setBusy(true); setErr(null); setMsg(null);
    try {
      const fd = new FormData(); fd.append("file", f, f.name); Object.entries(extra).forEach(([k, v]) => fd.append(k, v));
      setMsg(await api(path, { method: "POST", body: fd })); onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Card title="Đã có sẵn file ghi âm?">
      <div className="grid g2">
        <div>
          <b className="small">Một clip + lời đọc</b>
          <div className="row" style={{ marginTop: 6 }}>
            <input type="file" accept="audio/*,.wav,.mp3,.m4a,.flac,.ogg,.webm" onChange={e => setFile(e.target.files?.[0] || null)} />
            <input value={text} onChange={e => setText(e.target.value)} placeholder="Lời đọc ĐÚNG từng chữ trong clip (kể cả dấu câu)" />
            <button disabled={disabled || busy || !file || text.trim().length < 2} onClick={() => file && send(`/api/voice-lora/${slug}/clips`, file, { text, source: "upload" })}>Tải lên</button>
          </div>
        </div>
        <div>
          <b className="small">Cả bộ dữ liệu (.zip)</b>
          <div className="row" style={{ marginTop: 6 }}>
            <input type="file" accept=".zip" onChange={e => setZip(e.target.files?.[0] || null)} />
            <button disabled={disabled || busy || !zip} onClick={() => zip && send(`/api/voice-lora/${slug}/import-zip`, zip)}>{busy ? "Đang nhập…" : "Nhập zip"}</button>
          </div>
          <p className="small muted">Zip gồm <code>metadata.csv</code> (mỗi dòng <code>ten_file.wav|lời đọc</code>) và các file audio 3–15 giây, cùng một người đọc.</p>
        </div>
      </div>
      {msg?.added !== undefined && <div className="hint">Đã nhập {msg.added} clip{msg.skipped_count ? `, bỏ qua/cảnh báo ${msg.skipped_count}` : ""}.
        {msg.skipped?.length > 0 && <ul className="small">{msg.skipped.map((s: string, i: number) => <li key={i}>{s}</li>)}</ul>}</div>}
      {msg?.clip && <div className="hint">Đã thêm clip {msg.clip.duration}s. {[...(msg.clip.blocking || []), ...(msg.clip.issues || [])].join(" · ")}</div>}
      <ErrorBox error={err} />
    </Card>
  );
}

function Clips({ p, disabled, reload }: { p: any; disabled: boolean; reload: () => void }) {
  const [only, setOnly] = useState(false); const [err, setErr] = useState<any>(null);
  const clips: any[] = (p.clips || []).filter((c: any) => !only || c.blocking?.length || c.issues?.length);
  const edit = async (c: any) => {
    const t = window.prompt("Sửa lời đọc cho khớp ĐÚNG từng chữ trong clip:", c.text);
    if (t == null || t.trim() === c.text) return;
    try { await api(`/api/voice-lora/${p.slug}/clips/${c.id}`, { method: "PATCH", json: { text: t } }); reload(); } catch (e) { setErr(e); }
  };
  const del = async (c: any) => {
    if (!window.confirm("Xoá clip này?")) return;
    try { await api(`/api/voice-lora/${p.slug}/clips/${c.id}`, { method: "DELETE" }); reload(); } catch (e) { setErr(e); }
  };
  return (
    <Card title={`Dữ liệu đã thu (${p.clips_ok} đạt / ${p.clips_total})`} right={<label className="small"><input type="checkbox" style={{ width: "auto" }} checked={only} onChange={e => setOnly(e.target.checked)} /> Chỉ clip có cảnh báo</label>}>
      <ErrorBox error={err} />
      {!clips.length ? <p className="muted small">{only ? "Không có clip nào bị cảnh báo." : "Chưa có clip nào — bắt đầu ở Phòng thu."}</p> :
        <div style={{ maxHeight: 460, overflow: "auto" }}><table><tbody>{clips.map((c: any) => (
          <tr key={c.id} style={c.blocking?.length ? { opacity: .65 } : undefined}>
            <td style={{ width: 230 }}><audio src={mediaUrl(c.url)} controls preload="none" style={{ height: 30, width: 220 }} /></td>
            <td className="small">{c.text}
              {[...(c.blocking || []), ...(c.issues || [])].map((m: string, i: number) => <div key={i} style={{ color: c.blocking?.length ? "#ff9c90" : "#ffe17a" }}>• {m}</div>)}</td>
            <td className="small muted" style={{ whiteSpace: "nowrap" }}>{c.duration}s</td>
            <td style={{ whiteSpace: "nowrap" }}><button className="small" disabled={disabled} onClick={() => edit(c)}>Sửa lời</button> <button className="small" disabled={disabled} onClick={() => del(c)}>Xoá</button></td>
          </tr>))}</tbody></table></div>}
    </Card>
  );
}

function Train({ p, presets, envReady, reload }: { p: any; presets: any[]; envReady: boolean; reload: () => void }) {
  const [preset, setPreset] = useState("chuan"); const [err, setErr] = useState<any>(null); const [busy, setBusy] = useState(false);
  const [showLog, setShowLog] = useState(false);
  const tr = p.train || {}; const running = RUNNING.includes(tr.state);
  const logq = useLoad<any>(showLog ? `/api/voice-lora/${p.slug}/log?lines=300` : null, () => (showLog && running ? 3000 : null));
  const act = async (fn: () => Promise<any>) => { setBusy(true); setErr(null); try { await fn(); reload(); } catch (e) { setErr(e); } finally { setBusy(false); } };
  const kind = tr.state === "done" ? "ok" : tr.state === "failed" ? "bad" : running ? "info" : "warn";
  const evals = (tr.history || []).filter((h: any) => h.eval_loss != null);
  return (
    <Card title="Huấn luyện LoRA" right={<Badge kind={kind as any}>{tr.label}</Badge>}>
      {!running && <>
        {!p.dataset_ready && <ul className="small" style={{ color: "#ffe17a" }}>{p.dataset_reasons.map((r: string, i: number) => <li key={i}>{r}</li>)}</ul>}
        <div className="row">
          <select style={{ width: "auto" }} value={preset} onChange={e => setPreset(e.target.value)}>
            {presets.map((x: any) => <option key={x.key} value={x.key}>{x.label}</option>)}</select>
          <button className="primary" disabled={busy || !p.dataset_ready || !envReady} onClick={() => act(() => api(`/api/voice-lora/${p.slug}/train`, { method: "POST", json: { preset } }))}>
            {tr.state === "done" ? "🔁 Huấn luyện lại" : "🚀 Bắt đầu huấn luyện"}</button>
          {!envReady && <span className="small muted">Máy chưa sẵn sàng (xem mục trên).</span>}
        </div>
        <p className="small muted">Thường mất 15–60 phút trên GPU phổ thông (tuỳ số câu và mức chọn). Lần đầu tải thêm model gốc từ Hugging Face. Trong lúc huấn luyện app vẫn làm video bình thường, nhưng GPU sẽ bận.</p>
      </>}
      {running && <>
        <div className="row small"><b>{tr.label}</b>
          {tr.state === "preparing" && tr.prep_total && <span>{tr.prep_done}/{tr.prep_total} clip</span>}
          {tr.state === "training" && tr.total_steps && <span>bước {tr.step}/{tr.total_steps} · loss {tr.loss} · acc_cb0 {tr.acc_cb0}{tr.eta_seconds != null && <> · còn ~{fmtTime(tr.eta_seconds)}</>}</span>}
          <button className="danger right" disabled={busy} onClick={() => window.confirm("Huỷ lượt huấn luyện đang chạy?") && act(() => api(`/api/voice-lora/${p.slug}/cancel`, { method: "POST" }))}>Huỷ</button>
        </div>
        <div className="bar"><div style={{ width: `${tr.state === "preparing" ? pct(tr.prep_done || 0, tr.prep_total || 1) * 0.1 : tr.state === "training" ? 10 + pct(tr.step || 0, tr.total_steps || 1) * 0.85 : tr.state === "packaging" ? 97 : 2}%` }} /></div>
      </>}
      {tr.prep_rows != null && <p className="small muted">Bước chuẩn bị: {tr.prep_rows} clip · {tr.prep_minutes} phút audio{tr.prep_skipped ? ` · bỏ qua ${tr.prep_skipped}` : ""}.</p>}
      {evals.length > 0 && <p className="small muted">Đánh giá: {evals.slice(-6).map((h: any) => `bước ${h.step}: loss ${h.eval_loss}`).join(" · ")}{tr.eval_acc_cb0 != null && ` · acc_cb0 ${tr.eval_acc_cb0}`}</p>}
      {(tr.warnings || []).map((w: string, i: number) => <p key={i} className="small" style={{ color: "#ffe17a" }}>⚠️ {w}</p>)}
      {tr.state === "failed" && tr.error && <div className="error">{tr.error}</div>}
      {tr.started_at && <p className="small muted">Bắt đầu {fmtDate(tr.started_at)}{tr.finished_at && ` · kết thúc ${fmtDate(tr.finished_at)}`}{tr.preset && ` · mức ${tr.preset}`}</p>}
      <ErrorBox error={err} />
      <button className="small" onClick={() => setShowLog(!showLog)}>{showLog ? "Ẩn nhật ký huấn luyện" : "Xem nhật ký huấn luyện"}</button>
      {showLog && <pre className="trace" style={{ marginTop: 8 }}>{logq.data?.log || "(trống)"}</pre>}
    </Card>
  );
}

function UseVoice({ p, reload }: { p: any; reload: () => void }) {
  const [text, setText] = useState("Xin chào các bạn, đây là giọng đọc riêng của kênh. Hôm nay chúng ta cùng tìm hiểu chi phí sạc một chiếc xe điện trong một tháng.");
  const [res, setRes] = useState<any>(null); const [warn, setWarn] = useState<string[]>([]); const [err, setErr] = useState<any>(null); const [busy, setBusy] = useState("");
  const act = async (k: string, fn: () => Promise<any>) => { setBusy(k); setErr(null); try { await fn(); } catch (e) { setErr(e); } finally { setBusy(""); } };
  if (!p.model_ready) return null;
  return (
    <Card title="Dùng giọng riêng cho video" right={p.active ? <Badge kind="ok">Đang dùng cho video</Badge> : <Badge>Chưa dùng</Badge>}>
      {!p.active ? <div className="row">
        <button className="primary" disabled={!!busy} onClick={() => act("on", async () => { const r = await api(`/api/voice-lora/${p.slug}/activate`, { method: "POST" }); setWarn(r.warnings || []); reload(); })}>
          ✅ Dùng giọng “{p.voice_name}” cho video</button>
        <span className="small muted">Video làm sau đó đọc bằng giọng này. Video đã có giọng đọc cũ sẽ đọc lại khi bạn bấm làm lại giọng.</span>
      </div> : <>
        <div className="row">
          <input value={text} onChange={e => setText(e.target.value)} />
          <button disabled={!!busy} onClick={() => act("test", async () => setRes(await api(`/api/voice-lora/${p.slug}/test`, { method: "POST", json: { text } })))}>{busy === "test" ? "Đang đọc (lần đầu nạp model ~1 phút)…" : "▶ Đọc thử"}</button>
          <button disabled={!!busy} onClick={() => act("off", async () => { await api("/api/voice-lora/deactivate", { method: "POST" }); setRes(null); reload(); })}>↩ Về giọng có sẵn</button>
        </div>
        {res && <div className="row" style={{ marginTop: 8 }}><audio src={mediaUrl(res.url)} controls autoPlay />
          <span className="small muted">tạo trong {res.seconds_to_generate}s{res.qc?.issues?.length ? ` · ⚠️ ${res.qc.issues.join(", ")}` : ""}</span></div>}
      </>}
      {warn.map((w, i) => <p key={i} className="small" style={{ color: "#ffe17a" }}>⚠️ {w}</p>)}
      <ErrorBox error={err} />
    </Card>
  );
}

function VoiceStudio() {
  const params = useSearchParams(); const router = useRouter();
  const slug = params.get("slug") || "";
  const home = useLoad<any>("/api/voice-lora", d => (d?.environment?.toolkit?.state === "downloading" || d?.environment?.busy ? 4000 : null));
  const proj = useLoad<any>(slug ? `/api/voice-lora/${slug}` : null, d => (RUNNING.includes(d?.train?.state) ? 2500 : null));
  const [delErr, setDelErr] = useState<any>(null);
  const select = (s: string) => router.replace(s ? `/giong-rieng/?slug=${s}` : "/giong-rieng/");
  const reloadAll = useCallback(() => { proj.reload(); home.reload(); }, [proj, home]);
  const reloadEnv = async (force?: boolean) => {
    if (force) { const env = await api("/api/voice-lora/env?force=1"); home.setData({ ...(home.data || {}), environment: env }); } else home.reload();
  };
  const projects: any[] = home.data?.projects || [];
  const p = proj.data; const running = RUNNING.includes(p?.train?.state);
  // chưa đủ dữ liệu → Phòng thu lên trước (việc cần làm ngay); đủ rồi → khối Huấn luyện lên trước
  const train = p && <Train p={p} presets={home.data?.presets || []} envReady={!!home.data?.environment?.ready} reload={reloadAll} />;
  const only = projects.length === 1 ? projects[0].slug : "";
  useEffect(() => { if (!slug && only) router.replace(`/giong-rieng/?slug=${only}`); }, [slug, only, router]); // một giọng → mở luôn

  return (
    <>
      <h2>🎙️ Giọng riêng — huấn luyện VieNeu-TTS bằng giọng của bạn</h2>
      <div className="hint">Khác với clone nhanh từ vài giây audio, huấn luyện <b>LoRA</b> dạy VieNeu đọc bám sát giọng và cách đọc của bạn.
        Cần <b>10–30 phút</b> giọng sạch (100–300 câu, mỗi câu 3–15 giây, chỉ một người đọc) và máy có <b>card NVIDIA ~6 GB VRAM</b> để huấn luyện.
        Xong, bấm <b>Dùng giọng này</b> → mọi video sau đọc bằng giọng của bạn. Video dùng giọng AI tổng hợp vẫn được khai báo “nội dung tổng hợp” khi tải lên YouTube theo Thiết lập.</div>
      <EnvCard env={home.data?.environment} reload={reloadEnv} />
      <Card title="Giọng của bạn">
        {projects.length > 0 && <div className="row" style={{ marginBottom: 10 }}>
          {projects.map(x => <button key={x.slug} className={x.slug === slug ? "primary" : ""} onClick={() => select(x.slug)}>
            {x.name} · {x.minutes.toLocaleString("vi-VN")} phút {x.active ? "· ✅ đang dùng" : x.model_ready ? "· đã huấn luyện" : RUNNING.includes(x.train.state) ? "· đang huấn luyện" : ""}</button>)}
        </div>}
        <NewVoice consentText={home.data?.consent_text} onCreated={s => { home.reload(); select(s); }} />
        {home.data?.custom_model && !projects.some(x => x.active) && <p className="small" style={{ color: "#ffe17a" }}>Cấu hình đang trỏ tới model giọng riêng không thuộc danh sách: {home.data.custom_model}</p>}
      </Card>
      {proj.error && <ErrorBox error={proj.error} />}
      {p && <>
        <Card title={<>{p.name} {p.gender && <span className="muted small">· {p.gender === "male" ? "Nam" : "Nữ"}</span>} {p.description && <span className="muted small">· {p.description}</span>}</>}
          right={<Badge kind={QUALITY[p.quality][1]}>{QUALITY[p.quality][0]}</Badge>}>
          <div className="row small"><span><b>{p.minutes.toLocaleString("vi-VN")}</b> phút · <b>{p.clips_ok}</b> câu đạt{p.warnings ? ` · ${p.warnings} câu có cảnh báo` : ""}</span>
            <span className="muted">mục tiêu 10–30 phút</span>
            <button className="small danger right" disabled={running || p.active} onClick={async () => {
              if (!window.confirm(`Xoá giọng “${p.name}” cùng toàn bộ clip và model đã huấn luyện?`)) return;
              try { await api(`/api/voice-lora/${p.slug}`, { method: "DELETE" }); select(""); home.reload(); } catch (e) { setDelErr(e); }
            }}>Xoá giọng</button></div>
          <div className="bar"><div className={p.minutes < (home.data?.limits?.min_minutes || 5) ? "bad" : p.minutes < 10 ? "warn" : ""} style={{ width: `${pct(p.minutes, 30)}%` }} /></div>
          <ErrorBox error={delErr} />
        </Card>
        <UseVoice p={p} reload={reloadAll} />
        {(p.dataset_ready || running || p.model_ready) && train}
        <Studio key={p.slug} slug={p.slug} disabled={running} onSaved={proj.reload} />
        {!(p.dataset_ready || running || p.model_ready) && train}
        <UploadCard slug={p.slug} disabled={running} onDone={proj.reload} />
        <Clips p={p} disabled={running} reload={proj.reload} />
      </>}
    </>
  );
}

export default function Page() {
  return <Suspense fallback={<p className="muted">Đang tải…</p>}><VoiceStudio /></Suspense>;
}
