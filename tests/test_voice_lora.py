"""Giọng riêng (LoRA VieNeu): thu dữ liệu, chấm clip, zip, bộ công cụ, chạy pipeline prepare → train → make_voice
bằng script giả lập (máy test không có GPU), huỷ, báo lỗi dễ hiểu, kích hoạt giọng cho adapter TTS."""
import io
import json
import os
import sys
import textwrap
import time
import types
import wave
import zipfile
from pathlib import Path

import numpy as np
import pytest


def voice_wav(seconds: float, amp: float = 0.3, sr: int = 48000, noise: float = 0.0005) -> bytes:
    t = np.arange(int(seconds * sr)) / sr
    syll = ((t % 0.33) < 0.25).astype(float)  # âm tiết 0,25 s, nghỉ 0,08 s như tiếng nói
    sig = amp * np.sin(2 * np.pi * 170 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t)) * syll
    sig = sig + noise * np.random.default_rng(1).standard_normal(len(t))
    pcm = (np.clip(sig, -1, 1) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


TEXT = "Một chiếc xe điện cỡ nhỏ thường tiêu thụ khoảng mười lăm kilowatt giờ cho mỗi một trăm ki lô mét."  # ~97 ký tự ≈ 7 giây

SAFE = """
import os
def _inside(p):  # như vieneu_lora.utils.safe_path: script gốc từ chối đường dẫn ngoài thư mục đang chạy
    root = os.path.realpath(os.getcwd()); full = os.path.realpath(os.path.join(root, os.path.normpath(str(p))))
    assert os.path.commonpath([root, full]) == root, f"Path {p!r} is outside the working directory {root!r}"
"""

FAKE_PREPARE = SAFE + """
import argparse, pathlib
ap = argparse.ArgumentParser(); ap.add_argument("--dataset-dir"); ap.add_argument("--out")
ap.add_argument("--min-sec"); ap.add_argument("--max-sec"); a = ap.parse_args()
_inside(a.dataset_dir); _inside(a.out)
rows = [l for l in (pathlib.Path(a.dataset_dir) / "metadata.csv").read_text(encoding="utf-8").splitlines()[1:] if l]
print(f"{len(rows)} clips listed")
for i in range(1, len(rows) + 1):
    print(f"  {i}/{len(rows)}  (0s)")
pathlib.Path(a.out).write_text("parquet", encoding="utf-8")
print(f"\\nwrote {a.out}: {len(rows)} rows, 0.5 min of audio, skipped=0")
"""

FAKE_TRAIN = SAFE + """
import argparse, pathlib, sys, time
ap = argparse.ArgumentParser(allow_abbrev=False); ap.add_argument("--data"); ap.add_argument("--run"); ap.add_argument("--output-dir")
ap.add_argument("--merge", action="store_true"); a, rest = ap.parse_known_args()
_inside(a.data); _inside(pathlib.Path(a.output_dir) / a.run)
print("ARGS " + " ".join(rest))
mode = pathlib.Path(a.output_dir).parent.joinpath("MODE").read_text().strip() if pathlib.Path(a.output_dir).parent.joinpath("MODE").exists() else "ok"
if mode == "oom":
    print("torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB"); sys.exit(1)
for s in (1, 10, 20):
    print(f"step {s}/20  loss 3.{s:04d}  text 1.000  audio 2.000  acc_cb0 0.3{s:02d}  lr 2.00e-04  {s}s")
    if mode == "slow":
        import subprocess
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # như DataLoader worker
        (pathlib.Path(a.output_dir).parent / "CHILD").write_text(str(child.pid))
        time.sleep(30)
print("[eval] step 20  loss 2.5000  acc_cb0 0.420")
m = pathlib.Path(a.output_dir) / a.run / "merged"; m.mkdir(parents=True, exist_ok=True)
(m / "config.json").write_text("{}")
print(f"merged model written to {m}")
"""

FAKE_MAKE_VOICE = SAFE + """
import argparse, json, pathlib
ap = argparse.ArgumentParser(); ap.add_argument("--audio"); ap.add_argument("--name"); ap.add_argument("--description")
ap.add_argument("--gender"); ap.add_argument("--out"); ap.add_argument("--default", action="store_true"); a = ap.parse_args()
_inside(a.audio); _inside(a.out)
assert pathlib.Path(a.audio).exists()
p = pathlib.Path(a.out) / "voices_v3_turbo.json"
p.write_text(json.dumps({"presets": {a.name: {"speaker_emb": [0.0] * 192, "codes": None}}, "default_voice": a.name},
             ensure_ascii=False), encoding="utf-8")
print(f"voice '{a.name}' written to {p}")
"""


@pytest.fixture()
def vl(tmp_path, monkeypatch, db_ready):
    from ev_studio.services.tts import voice_lora as m

    monkeypatch.setattr(m, "root", lambda: tmp_path / "voice_lora")
    monkeypatch.setattr(m, "toolkit_dir", lambda: tmp_path / "tools" / "VieNeu-TTS")
    monkeypatch.setattr(m, "probe", lambda force=False: {"mods": {}, "cuda": True, "vram_gb": 6.0, "bf16": True})
    monkeypatch.setattr(m, "MIN_TRAIN_CLIPS", 3)
    monkeypatch.setattr(m, "MIN_TRAIN_MINUTES", 0.2)
    return m


def make_toolkit(m):
    d = m.toolkit_dir() / "finetune"
    d.mkdir(parents=True, exist_ok=True)
    for name, src in (("prepare_dataset.py", FAKE_PREPARE), ("train_lora.py", FAKE_TRAIN), ("make_voice.py", FAKE_MAKE_VOICE)):
        (d / name).write_text(textwrap.dedent(src), encoding="utf-8")


def fill(m, slug, n=4):
    for i in range(n):
        c = m.add_clip(slug, voice_wav(7.0), f"c{i}.wav", TEXT, sentence_key=f"base:{i}")
        assert not c["blocking"], c


def wait_done(m, slug, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = m.get_project(slug)["train"]["state"]
        if st not in ("queued", "preparing", "training", "packaging"):
            return m.get_project(slug)
        time.sleep(0.2)
    raise AssertionError("pipeline không kết thúc")


def test_project_and_clip_quality(vl):
    with pytest.raises(vl.VoiceLoraError, match="xác nhận"):
        vl.create_project("Giọng Tuấn", "male")  # chưa chứng nhận sở hữu / được phép dùng giọng
    p = vl.create_project("Giọng Tuấn", "male", "Nam · Bắc", consent=True)
    assert p["slug"] == "giong-tuan" and not p["dataset_ready"]
    assert vl.create_project("Giọng Tuấn", consent=True)["slug"] == "giong-tuan-2"
    assert vl.create_project("Env", consent=True)["slug"] == "env-giong"  # không đè lên route /api/voice-lora/env

    ok = vl.add_clip("giong-tuan", voice_wav(7.0), "a.wav", TEXT, sentence_key="base:0")
    assert ok["duration"] == pytest.approx(7.0, abs=0.3) and not ok["blocking"] and not ok["issues"]
    short = vl.add_clip("giong-tuan", voice_wav(1.5), "b.wav", "Xin chào các bạn.")
    assert short["blocking"] and "Quá ngắn" in short["blocking"][0]
    loud = vl.add_clip("giong-tuan", voice_wav(7.0, amp=1.4), "c.wav", TEXT)
    assert any("rè" in i for i in loud["issues"])
    noisy = vl.add_clip("giong-tuan", voice_wav(7.0, noise=0.05), "d.wav", TEXT)
    assert any("ồn" in i for i in noisy["issues"])
    with pytest.raises(vl.VoiceLoraError):
        vl.add_clip("giong-tuan", voice_wav(5), "e.wav", " ")  # thiếu lời đọc

    # thu lại câu base:0 → thay bản cũ, câu được đánh dấu đã thu
    again = vl.add_clip("giong-tuan", voice_wav(6.0), "a2.webm", TEXT, sentence_key="base:0")
    proj = vl.get_project("giong-tuan")
    assert [c["id"] for c in proj["clips"] if c["sentence_key"] == "base:0"] == [again["id"]]
    sents = vl.sentences("giong-tuan")
    assert len(sents) > 100 and sents[0]["clip_id"] == again["id"] and sents[1]["clip_id"] is None
    assert proj["clips_ok"] == 3 and proj["clips_total"] == 4  # clip quá ngắn không tính

    n = vl.add_sentences("giong-tuan", "Câu một đủ dài để đọc thử nhé. Ngắn. Câu thứ hai cũng đủ dài để đọc thử.\nXin chào các bạn, chào mừng các bạn quay trở lại với kênh.")
    assert n == 2  # bỏ câu quá ngắn và câu đã có trong bộ mẫu
    assert vl.sentences("giong-tuan")[-1]["key"].startswith("extra:")


def test_import_zip_is_safe(vl):
    vl.create_project("Zip", consent=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("data/metadata.csv", "file_name|text\nraw_audio/a.wav|" + TEXT + "\n../evil.wav|" + TEXT + "\nmissing.wav|abc\nkhong-co-dau-gach\n")
        z.writestr("data/raw_audio/a.wav", voice_wav(6.0))
        z.writestr("../evil.wav", voice_wav(6.0))  # tên trỏ ra ngoài: chỉ được đọc vào bộ nhớ, không ghi theo đường dẫn
    r = vl.import_zip("zip", buf.getvalue())
    assert r["added"] == 2 and r["skipped_count"] == 2
    files = sorted(p.name for p in (vl.root() / "zip" / "dataset" / "raw_audio").iterdir())
    assert all(len(f) == len("0123456789.wav") for f in files)
    assert not (vl.root() / "zip" / "evil.wav").exists()
    with pytest.raises(vl.VoiceLoraError):
        vl.import_zip("zip", b"not a zip")


def test_toolkit_zip_install_keeps_only_training_parts(vl):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for f in ("prepare_dataset.py", "train_lora.py", "make_voice.py", "vieneu_lora/data.py"):
            z.writestr(f"VieNeu-TTS-3.8.6/finetune/{f}", "print('x')")
        z.writestr("VieNeu-TTS-3.8.6/src/vieneu/__init__.py", "")
        z.writestr("VieNeu-TTS-3.8.6/docs/big.bin", "x" * 10)
        z.writestr("VieNeu-TTS-3.8.6/../../escape.py", "boom")
    d = vl.install_toolkit_zip(buf.getvalue())
    assert vl.toolkit_ready() and (d / "src" / "vieneu" / "__init__.py").exists()
    assert not (d / "docs").exists() and not (d.parent / "escape.py").exists() and not (d.parent.parent / "escape.py").exists()


def test_environment_explains_missing_gpu(monkeypatch, vl):
    monkeypatch.setattr(vl, "probe", lambda force=False: {"mods": {"vieneu": True, "torch": True}, "cuda": False, "torch": "2.8.0+cpu"})
    env = vl.environment()
    assert not env["ready"]
    text = " ".join(env["problems"])
    assert "peft" in text and "--with-voice-train" in text and "GPU NVIDIA" in text and "bộ công cụ" in text


def test_train_args_follow_vram(vl):
    assert vl.train_args("chuan", {"vram_gb": 12, "cuda": True, "bf16": True}) == ["--epochs", "3.0", "--r", "16", "--alpha", "32",
                                                                                    "--target", "backbone"]
    small = vl.train_args("ky", {"vram_gb": 6.0, "cuda": True, "bf16": False})
    assert "--grad-checkpoint" in small and "--no-bf16" in small and small[small.index("--r") + 1] == "32"
    with pytest.raises(vl.VoiceLoraError):
        vl.train_args("sieu-toc", {})


def test_training_pipeline_end_to_end_and_activation(vl, db, monkeypatch):
    from ev_studio.config import get_settings, reset_settings_cache
    from ev_studio.workers.jobs import get_setting

    make_toolkit(vl)
    vl.create_project("Giọng Lan", "female", "Nữ · Nam", consent=True)
    with pytest.raises(vl.VoiceLoraError, match="ít nhất"):
        vl.start_training("giong-lan", skip_env_check=True)
    fill(vl, "giong-lan")
    vl.start_training("giong-lan", "chuan", skip_env_check=True)
    with pytest.raises(vl.VoiceLoraError, match="đang huấn luyện|Đang huấn luyện"):
        vl.start_training("giong-lan", skip_env_check=True)
    p = wait_done(vl, "giong-lan")
    tr = p["train"]
    assert tr["state"] == "done", (tr, vl.read_log("giong-lan"))
    assert tr["step"] == 20 and tr["total_steps"] == 20 and tr["eval_acc_cb0"] == pytest.approx(0.42)
    assert tr["prep_rows"] == 4 and any("eval_loss" in h for h in tr["history"])
    assert "--grad-checkpoint" in vl.read_log("giong-lan")  # GPU 6 GB → tiết kiệm VRAM
    assert p["model_ready"] and not p["active"]
    meta = (vl.root() / "giong-lan" / "dataset" / "metadata.csv").read_text(encoding="utf-8").splitlines()
    assert meta[0] == "file_name|text" and len(meta) == 5 and meta[1].endswith(TEXT)

    # kích hoạt → cấu hình trỏ model merged, giọng mặc định = giọng riêng
    out = vl.activate(db, "giong-lan", "test")
    reset_settings_cache()
    s = get_settings()
    assert out["active"]["active"] and s.vieneu_custom_model.endswith("merged")
    assert get_setting(db, "voice") == "Giọng Lan"
    with pytest.raises(vl.VoiceLoraError, match="đang được dùng"):
        vl.delete_project("giong-lan")

    # adapter VieNeu nạp model riêng bằng PyTorch, đổi model_version (khoá cache TTS), liệt kê giọng riêng trước
    from ev_studio.services.tts.adapters import VieNeuLocalAdapter

    calls = []

    class Eng:
        sample_rate = 48000

        def __init__(self, **kw):
            calls.append(kw)

        def list_preset_voices(self):
            return [("Quang Sơn", "Quang Sơn"), ("Giọng Lan", "Giọng Lan")]

        def infer(self, text, voice=None):
            return np.zeros(4800, dtype=np.float32)

    mod = types.ModuleType("vieneu")
    mod.Vieneu = lambda **kw: Eng(**kw)
    monkeypatch.setitem(sys.modules, "vieneu", mod)
    monkeypatch.setattr(VieNeuLocalAdapter, "_engine", None)
    monkeypatch.setattr(VieNeuLocalAdapter, "_engine_key", None)
    a = VieNeuLocalAdapter(s)
    assert "+lora-giong-lan-" in a.model_version
    voices = a.list_voices()
    assert voices[0] == {"label": "🎙️ Giọng Lan (giọng riêng)", "voice_id": "Giọng Lan"} and len(voices) == 2
    assert calls[-1]["backbone_repo"].endswith("merged") and calls[-1]["backend"] == "pytorch"

    # về giọng có sẵn → adapter dựng lại engine model gốc, giọng mặc định quay về cấu hình
    vl.deactivate(db, "test")
    reset_settings_cache()
    s2 = get_settings()
    assert not s2.vieneu_custom_model and get_setting(db, "voice") == s2.vieneu_voice
    b = VieNeuLocalAdapter(s2)
    b.list_voices()
    assert "backbone_repo" not in calls[-1] and len(calls) == 2
    vl.delete_project("giong-lan")
    assert not (vl.root() / "giong-lan").exists()


def test_training_failure_is_explained(vl):
    make_toolkit(vl)
    vl.create_project("OOM", consent=True)
    fill(vl, "oom", 3)
    (vl.root() / "oom" / "MODE").write_text("oom")
    vl.start_training("oom", skip_env_check=True)
    tr = wait_done(vl, "oom")["train"]
    assert tr["state"] == "failed" and "hết bộ nhớ" in tr["error"] and "Bước 2/3" in tr["error"]


def test_cancel_and_interrupted_recovery(vl):
    make_toolkit(vl)
    vl.create_project("Huy", consent=True)
    fill(vl, "huy", 3)
    (vl.root() / "huy" / "MODE").write_text("slow")
    vl.start_training("huy", skip_env_check=True)
    t0 = time.time()
    while vl.get_project("huy")["train"].get("state") != "training" and time.time() - t0 < 30:
        time.sleep(0.1)
    with pytest.raises(vl.VoiceLoraError, match="Đang huấn luyện"):
        vl.add_clip("huy", voice_wav(5), "x.wav", TEXT)
    t0 = time.time()
    while not (vl.root() / "huy" / "CHILD").exists() and time.time() - t0 < 30:
        time.sleep(0.1)
    p = vl.cancel_training("huy")
    assert p["train"]["state"] == "cancelled" and vl.busy_slug() is None
    if os.name != "nt":  # tiến trình con của script cũng bị dừng (không giữ GPU)
        child = int((vl.root() / "huy" / "CHILD").read_text())
        time.sleep(0.5)
        status = f"/proc/{child}/status"
        alive = os.path.exists(status) and "zombie" not in Path(status).read_text().lower()
        assert not alive

    # app tắt giữa chừng: project.json còn "training" nhưng không có tiến trình → báo bị gián đoạn
    pj = vl.root() / "huy" / "project.json"
    data = json.loads(pj.read_text(encoding="utf-8"))
    data["train"]["state"] = "training"
    pj.write_text(json.dumps(data), encoding="utf-8")
    tr = vl.get_project("huy")["train"]
    assert tr["state"] == "failed" and "gián đoạn" in tr["error"]


def test_api_flow(vl, monkeypatch):
    from ev_studio.api.main import app
    from fastapi.testclient import TestClient

    c = TestClient(app)
    home = c.get("/api/voice-lora").json()
    assert {p["key"] for p in home["presets"]} >= {"nhanh", "chuan", "ky"} and "environment" in home
    assert c.post("/api/voice-lora", json={"name": "Giọng Minh"}).status_code == 400  # thiếu xác nhận
    p = c.post("/api/voice-lora", json={"name": "Giọng Minh", "gender": "male", "consent": True}).json()
    slug = p["slug"]
    r = c.post(f"/api/voice-lora/{slug}/clips", files={"file": ("rec.webm", voice_wav(6.5), "audio/webm")},
               data={"text": TEXT, "sentence_key": "base:3", "source": "record"})
    assert r.status_code == 200, r.text
    clip = r.json()["clip"]
    assert clip["url"].startswith(f"/api/voice-lora/{slug}/clips/")
    assert c.get(clip["url"]).status_code == 200
    assert c.get(clip["url"].split("?")[0] + "?t=sai").status_code == 403
    assert c.get(f"/api/voice-lora/{slug}/sentences").json()["sentences"][3]["clip_id"] == clip["id"]
    r = c.patch(f"/api/voice-lora/{slug}/clips/{clip['id']}", json={"text": "Lời đọc đã sửa cho khớp với audio thật."})
    assert r.json()["text"].startswith("Lời đọc đã sửa")
    r = c.post(f"/api/voice-lora/{slug}/train", json={"preset": "chuan"})
    assert r.status_code == 400 and "ít nhất" in r.json()["detail"]
    assert c.post(f"/api/voice-lora/{slug}/activate").status_code == 400  # chưa huấn luyện
    assert c.post(f"/api/voice-lora/{slug}/test").status_code == 409
    assert c.delete(f"/api/voice-lora/{slug}/clips/{clip['id']}").json() == {"deleted": clip["id"]}
    assert c.get("/api/voice-lora/khong-co").status_code == 400
    assert c.delete(f"/api/voice-lora/{slug}").status_code == 200
