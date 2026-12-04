"""Giọng riêng: huấn luyện LoRA cho VieNeu-TTS v3 Turbo bằng giọng của chủ kênh.

Quy trình (theo `finetune/README.md` của VieNeu-TTS, tag v3.8.6):
  1. Thu dữ liệu: 100–300 câu (10–30 phút), mỗi clip 3–15 giây, MỘT người nói, kèm đúng lời đọc.
     Ghi ngay trong trình duyệt (trang Giọng riêng) hoặc tải file / zip (metadata.csv + audio).
  2. prepare_dataset.py (CPU)  → dataset/train.parquet
  3. train_lora.py --merge (GPU CUDA, ~6 GB VRAM) → output/<slug>/merged
  4. make_voice.py --default  → voices_v3_turbo.json trong thư mục merged (speaker embedding, không cần audio mẫu)
  5. "Dùng giọng này": cấu hình `vieneu_custom_model` trỏ tới thư mục merged, giọng mặc định = tên giọng riêng.
     VieNeuLocalAdapter nạp `Vieneu(mode="v3turbo", backbone_repo=<merged>, backend="pytorch")`.

Dữ liệu nằm ở `data/voice_lora/<slug>/` (project.json, dataset/, output/, train.log). Các script huấn luyện chạy
bằng tiến trình con (không chặn máy chủ, huỷ được). Mỗi lúc chỉ huấn luyện MỘT giọng (dùng chung GPU).
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np

from ...config import get_settings

log = logging.getLogger(__name__)

TOOLKIT_TAG = "v3.8.6"  # finetune/ ở tag này trùng với nhánh main (kiểm tra 12/2026)
TOOLKIT_URL = f"https://github.com/pnnbao97/VieNeu-TTS/archive/refs/tags/{TOOLKIT_TAG}.zip"
TOOLKIT_KEEP = ("finetune/", "src/", "LICENSE", "pyproject.toml")  # chỉ giải nén phần cần cho huấn luyện
BASE_MODEL = "pnnbao-ump/VieNeu-TTS-v3-Turbo"

CLIP_MIN_SEC, CLIP_MAX_SEC = 3.0, 15.0  # giới hạn của prepare_dataset.py
MIN_TRAIN_CLIPS, MIN_TRAIN_MINUTES = 40, 5.0  # sàn cứng để bấm Huấn luyện (README khuyên 100–300 câu, 10–30 phút)
GOOD_MINUTES = 10.0
MAX_UPLOAD_BYTES = 40 * 1024 * 1024
MAX_ZIP_BYTES = 1024 * 1024 * 1024
AUDIO_EXT = (".wav", ".flac", ".mp3", ".m4a", ".ogg", ".opus", ".webm", ".aac", ".mp4")

RESERVED_SLUGS = {"env", "toolkit", "deactivate", "test-audio"}
RUNNING = ("preparing", "training", "packaging")
PHASE_LABEL = {"idle": "Chưa huấn luyện", "queued": "Đang xếp hàng", "preparing": "Bước 1/3 · Chuẩn bị dữ liệu",
               "training": "Bước 2/3 · Huấn luyện LoRA", "packaging": "Bước 3/3 · Đóng gói giọng", "done": "Xong — giọng đã sẵn sàng",
               "failed": "Lỗi", "cancelled": "Đã huỷ"}
PRESETS = {  # mức huấn luyện hiện cho chủ kênh
    "nhanh": {"epochs": 2.0, "r": 16, "target": "backbone", "label": "Nhanh (2 vòng)"},
    "chuan": {"epochs": 3.0, "r": 16, "target": "backbone", "label": "Chuẩn (3 vòng, khuyên dùng)"},
    "ky": {"epochs": 5.0, "r": 32, "target": "backbone", "label": "Kỹ (5 vòng, rank 32) — data ≥ 20 phút"},
    "sat_giong": {"epochs": 4.0, "r": 32, "target": "all", "label": "Bám sát chất giọng (+decoder) — data ≥ 25 phút"},
}

_lock = threading.RLock()
_jobs: dict[str, dict] = {}  # slug → {"proc": Popen | None, "thread": Thread, "cancel": bool}
_toolkit_job: dict[str, Any] = {"state": "idle", "error": None, "thread": None}
_probe_cache: dict[str, Any] = {"at": 0.0, "data": None}


class VoiceLoraError(ValueError):
    """Lỗi người dùng sửa được (dữ liệu sai, thiếu điều kiện). API trả 400 kèm thông báo tiếng Việt."""


# ------------------------------------------------------------------ đường dẫn & lưu trữ

def root() -> Path:
    return get_settings().data_dir / "voice_lora"


def toolkit_dir() -> Path:
    return get_settings().data_dir / "tools" / f"VieNeu-TTS-{TOOLKIT_TAG.lstrip('v')}"


def toolkit_ready() -> bool:
    d = toolkit_dir()
    return all((d / "finetune" / f).is_file() for f in ("prepare_dataset.py", "train_lora.py", "make_voice.py"))


def slugify(name: str) -> str:
    s = unicodedata.normalize("NFKD", name.replace("đ", "d").replace("Đ", "D"))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40]
    return s or "giong"


def _pdir(slug: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", slug or ""):
        raise VoiceLoraError("Mã giọng không hợp lệ")
    return root() / slug


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _load(slug: str) -> dict:
    p = _pdir(slug) / "project.json"
    if not p.exists():
        raise VoiceLoraError("Không tìm thấy giọng này")
    data = json.loads(p.read_text(encoding="utf-8"))
    tr = data.setdefault("train", {"state": "idle"})
    if tr.get("state") in RUNNING + ("queued",) and slug not in _jobs:  # app tắt giữa chừng
        tr.update(state="failed", error="Bị gián đoạn: ứng dụng đã tắt khi đang huấn luyện. Bấm Huấn luyện để chạy lại.",
                  finished_at=_now())
        _write_json(p, data)
    return data


def _save(data: dict) -> None:
    _write_json(_pdir(data["slug"]) / "project.json", data)


def _update_train(slug: str, **kw) -> dict:
    with _lock:
        data = _load(slug)
        data["train"].update(kw)
        _save(data)
        return data


# ------------------------------------------------------------------ dự án giọng

def list_projects() -> list[dict]:
    r = root()
    if not r.is_dir():
        return []
    out = []
    with _lock:
        for p in sorted(r.iterdir()):
            if (p / "project.json").exists():
                try:
                    out.append(summary(_load(p.name)))
                except (VoiceLoraError, ValueError, OSError):
                    continue
    return out


CONSENT_TEXT = ("Tôi xác nhận giọng dùng để huấn luyện là giọng của chính tôi, hoặc người đọc đã đồng ý cho kênh huấn luyện "
                "và dùng giọng của họ làm giọng đọc AI.")


def create_project(name: str, gender: str = "", description: str = "", consent: bool = False, actor: str = "") -> dict:
    """Theo đặc tả (mục TTS): chỉ mở tính năng tạo giọng khi chủ kênh chứng nhận sở hữu / được phép dùng giọng mẫu."""
    if not consent:
        raise VoiceLoraError("Cần xác nhận đây là giọng của bạn hoặc người đọc đã đồng ý cho huấn luyện")
    name = _clean_text(name)[:60]
    if len(name) < 2:
        raise VoiceLoraError("Đặt tên cho giọng (ít nhất 2 ký tự), ví dụ: Giọng Tuấn")
    if gender not in ("", "male", "female"):
        raise VoiceLoraError("Giới tính phải là male, female hoặc để trống")
    with _lock:
        base = slugify(name)
        if base in RESERVED_SLUGS:  # trùng đường dẫn API cố định
            base = f"{base}-giong"
        slug, i = base, 2
        while (root() / slug).exists():
            slug, i = f"{base}-{i}", i + 1
        data = {"slug": slug, "name": name, "voice_name": name, "gender": gender, "description": _clean_text(description)[:120],
                "created_at": _now(), "clips": [], "extra_sentences": [], "train": {"state": "idle"}, "model_dir": None,
                "consent": {"attested": True, "text": CONSENT_TEXT, "by": actor, "at": _now()}}
        (_pdir(slug) / "dataset" / "raw_audio").mkdir(parents=True, exist_ok=True)
        _save(data)
    return summary(data)


def get_project(slug: str) -> dict:
    with _lock:
        return summary(_load(slug), full=True)


def delete_project(slug: str) -> None:
    with _lock:
        data = _load(slug)
        if data["train"].get("state") in RUNNING:
            raise VoiceLoraError("Giọng đang huấn luyện — bấm Huỷ trước khi xoá")
        if is_active(data):
            raise VoiceLoraError("Giọng này đang được dùng cho video — bấm 'Về giọng có sẵn' trước khi xoá")
        shutil.rmtree(_pdir(slug), ignore_errors=True)


def is_active(data: dict) -> bool:
    cur = (get_settings().vieneu_custom_model or "").strip()
    return bool(cur and data.get("model_dir") and Path(cur).resolve() == Path(data["model_dir"]).resolve())


def summary(data: dict, full: bool = False) -> dict:
    clips = data.get("clips", [])
    good = [c for c in clips if not c.get("blocking")]
    secs = sum(c.get("duration", 0) for c in good)
    tr = dict(data.get("train", {}))
    tr["label"] = PHASE_LABEL.get(tr.get("state", "idle"), tr.get("state"))
    reasons = []
    if len(good) < MIN_TRAIN_CLIPS:
        reasons.append(f"Cần ít nhất {MIN_TRAIN_CLIPS} câu đạt (đang có {len(good)}); nên thu 100–300 câu.")
    if secs / 60 < MIN_TRAIN_MINUTES:
        reasons.append(f"Cần ít nhất {MIN_TRAIN_MINUTES:.0f} phút giọng đọc (đang có {secs / 60:.1f} phút); nên 10–30 phút.")
    out = {
        "slug": data["slug"], "name": data["name"], "voice_name": data.get("voice_name") or data["name"],
        "gender": data.get("gender", ""), "description": data.get("description", ""), "created_at": data.get("created_at"),
        "clips_total": len(clips), "clips_ok": len(good), "minutes": round(secs / 60, 2),
        "warnings": sum(1 for c in good if c.get("issues")),
        "dataset_ready": not reasons, "dataset_reasons": reasons,
        "quality": "tot" if secs / 60 >= GOOD_MINUTES and len(good) >= 100 else "du" if not reasons else "thieu",
        "train": tr, "model_ready": _model_ready(data), "active": is_active(data),
    }
    if full:
        out["clips"] = list(reversed(clips))
        out["extra_sentences"] = data.get("extra_sentences", [])
    return out


def _model_ready(data: dict) -> bool:
    md = data.get("model_dir")
    return bool(md and (Path(md) / "voices_v3_turbo.json").is_file())


# ------------------------------------------------------------------ kịch bản thu âm

def _clean_text(t: str) -> str:
    t = unicodedata.normalize("NFC", t or "").replace("|", " ")
    return re.sub(r"\s+", " ", t).strip()


def base_sentences() -> list[str]:
    p = get_settings().configs_dir / "voice_script_vi.txt"
    if not p.exists():
        return []
    return [_clean_text(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def sentences(slug: str) -> list[dict]:
    """Danh sách câu cần đọc: bộ câu mẫu của app + câu chủ kênh tự thêm; đánh dấu câu đã thu."""
    with _lock:
        data = _load(slug)
    done = {c.get("sentence_key"): c["id"] for c in data["clips"] if c.get("sentence_key") and not c.get("blocking")}
    items = [{"key": f"base:{i}", "text": t} for i, t in enumerate(base_sentences())]
    items += [{"key": f"extra:{i}", "text": t} for i, t in enumerate(data.get("extra_sentences", []))]
    for it in items:
        it["clip_id"] = done.get(it["key"])
    return items


def add_sentences(slug: str, text: str) -> int:
    """Chủ kênh dán một đoạn văn (vd. bài luận cũ) → tách câu, giữ câu đọc vừa 3–15 giây (~12–200 ký tự)."""
    parts = re.split(r"(?<=[.!?…])\s+|\n+", text or "")
    new = [s for s in (_clean_text(p) for p in parts) if 12 <= len(s) <= 200]
    if not new:
        raise VoiceLoraError("Không tách được câu nào dài 12–200 ký tự — mỗi câu cần đọc trong 3–15 giây")
    with _lock:
        data = _load(slug)
        have = set(data["extra_sentences"]) | set(base_sentences())
        add = [s for s in dict.fromkeys(new) if s not in have]
        data["extra_sentences"].extend(add)
        _save(data)
    return len(add)


# ------------------------------------------------------------------ clip giọng

def _ffmpeg_to_wav(src: Path, dst: Path) -> None:
    """Đổi mọi định dạng (webm/opus từ trình duyệt, mp3, m4a…) → WAV 48 kHz mono, cắt khoảng lặng đầu/cuối."""
    trim = ("silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.12,areverse,"
            "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.2,areverse")
    cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "48000", "-af", trim,
           "-c:a", "pcm_s16le", str(dst)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    except FileNotFoundError as e:
        raise VoiceLoraError("Chưa có FFmpeg — cần để đổi định dạng audio (xem README: cài FFmpeg)") from e
    if r.returncode != 0 or not dst.exists():
        raise VoiceLoraError(f"Không đọc được file audio: {(r.stderr or '').strip()[:200]}")


def analyze(audio: np.ndarray, sr: int, text: str) -> dict:
    """Chấm chất lượng một clip huấn luyện. `blocking` = không dùng được để train; `issues` = cảnh báo nên thu lại."""
    dur = len(audio) / sr if sr else 0.0
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    rms = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
    frame = max(1, int(sr * 0.02))
    n = len(audio) // frame
    if n >= 10:
        fr = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1))
        noise_db = float(20 * np.log10(max(np.percentile(fr, 5), 1e-6)))  # khung yên nhất ≈ ồn nền
    else:
        noise_db = -90.0
    cps = len(text) / dur if dur else 0.0
    blocking, issues = [], []
    if dur < CLIP_MIN_SEC:
        blocking.append(f"Quá ngắn ({dur:.1f} giây) — mỗi câu cần 3–15 giây")
    elif dur > CLIP_MAX_SEC:
        blocking.append(f"Quá dài ({dur:.1f} giây) — tối đa 15 giây, hãy tách câu")
    if rms < 0.008:
        blocking.append("Gần như im lặng — kiểm tra micro")
    if peak >= 0.99:
        issues.append("Bị rè (clipping) — để micro xa hơn hoặc giảm âm lượng thu")
    elif rms < 0.025 and not blocking:
        issues.append("Giọng hơi nhỏ — nói gần micro hơn")
    if noise_db > -42 and not blocking:
        issues.append(f"Tiếng ồn nền lớn ({noise_db:.0f} dB) — thu ở phòng yên tĩnh hơn")
    if dur and not blocking and not (6 <= cps <= 26):
        issues.append(f"Tốc độ đọc lạ ({cps:.0f} ký tự/giây) — kiểm tra lời đọc có khớp câu không")
    return {"duration": round(dur, 2), "peak": round(peak, 3), "rms": round(rms, 4), "noise_db": round(noise_db, 1),
            "chars_per_sec": round(cps, 1), "blocking": blocking, "issues": issues}


def add_clip(slug: str, raw: bytes, filename: str, text: str, sentence_key: str | None = None, source: str = "upload",
             replace_id: str | None = None) -> dict:
    from .pipeline import read_wav

    text = _clean_text(text)
    if len(text) < 2:
        raise VoiceLoraError("Thiếu lời đọc của clip (phải khớp đúng từng chữ, kể cả dấu câu)")
    if not raw:
        raise VoiceLoraError("File audio rỗng")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise VoiceLoraError("Clip quá lớn (tối đa 40 MB)")
    with _lock:
        data = _load(slug)
        if data["train"].get("state") in RUNNING:
            raise VoiceLoraError("Đang huấn luyện — đợi xong (hoặc Huỷ) rồi mới sửa dữ liệu")
    cid = uuid.uuid4().hex[:10]
    adir = _pdir(slug) / "dataset" / "raw_audio"
    adir.mkdir(parents=True, exist_ok=True)
    ext = Path(filename or "clip.webm").suffix.lower()[:8] or ".bin"
    tmp_in = adir / f".{cid}.in{ext}"
    out = adir / f"{cid}.wav"
    tmp_in.write_bytes(raw)
    try:
        _ffmpeg_to_wav(tmp_in, out)
    finally:
        tmp_in.unlink(missing_ok=True)
    audio, sr = read_wav(out)
    q = analyze(audio, sr, text)
    clip = {"id": cid, "file": out.name, "text": text, "sentence_key": sentence_key, "source": source, "created_at": _now(), **q}
    with _lock:
        data = _load(slug)
        if replace_id:
            _drop_clip(data, replace_id)
        if sentence_key:  # thu lại một câu → bỏ bản cũ của câu đó
            for old in [c for c in data["clips"] if c.get("sentence_key") == sentence_key]:
                _drop_clip(data, old["id"])
        data["clips"].append(clip)
        _save(data)
    return clip


def _drop_clip(data: dict, clip_id: str) -> bool:
    for c in list(data["clips"]):
        if c["id"] == clip_id:
            data["clips"].remove(c)
            (_pdir(data["slug"]) / "dataset" / "raw_audio" / c["file"]).unlink(missing_ok=True)
            return True
    return False


def delete_clip(slug: str, clip_id: str) -> None:
    with _lock:
        data = _load(slug)
        if data["train"].get("state") in RUNNING:
            raise VoiceLoraError("Đang huấn luyện — đợi xong (hoặc Huỷ) rồi mới sửa dữ liệu")
        if not _drop_clip(data, clip_id):
            raise VoiceLoraError("Không thấy clip")
        _save(data)


def update_clip_text(slug: str, clip_id: str, text: str) -> dict:
    from .pipeline import read_wav

    text = _clean_text(text)
    if len(text) < 2:
        raise VoiceLoraError("Lời đọc không được để trống")
    with _lock:
        data = _load(slug)
        for c in data["clips"]:
            if c["id"] == clip_id:
                audio, sr = read_wav(_pdir(slug) / "dataset" / "raw_audio" / c["file"])
                c.update(text=text, **analyze(audio, sr, text))
                _save(data)
                return c
    raise VoiceLoraError("Không thấy clip")


def clip_path(slug: str, clip_id: str) -> Path:
    with _lock:
        data = _load(slug)
    for c in data["clips"]:
        if c["id"] == clip_id:
            return _pdir(slug) / "dataset" / "raw_audio" / c["file"]
    raise VoiceLoraError("Không thấy clip")


def import_zip(slug: str, raw: bytes) -> dict:
    """Zip gồm `metadata.csv` (mỗi dòng `ten_file|lời đọc`) + các file audio (ở gốc hoặc trong raw_audio/).
    Không giải nén ra đĩa theo đường dẫn trong zip (chống zip-slip): đọc từng file vào bộ nhớ."""
    if len(raw) > MAX_ZIP_BYTES:
        raise VoiceLoraError("File zip quá lớn (tối đa 1 GB)")
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as e:
        raise VoiceLoraError("Không phải file .zip hợp lệ") from e
    names = [n for n in zf.namelist() if not n.endswith("/")]
    meta = next((n for n in names if PurePosixPath(n).name.lower() == "metadata.csv"), None)
    if not meta:
        raise VoiceLoraError("Zip thiếu metadata.csv (mỗi dòng: ten_file.wav|lời đọc đúng từng chữ)")
    by_name = {PurePosixPath(n).name: n for n in names if PurePosixPath(n).suffix.lower() in AUDIO_EXT}
    added, skipped = 0, []
    for ln, line in enumerate(zf.read(meta).decode("utf-8-sig", errors="replace").splitlines(), 1):
        line = line.strip()
        if not line or (ln == 1 and line.lower().startswith("file_name|")):
            continue
        parts = line.split("|")
        if len(parts) < 2:
            skipped.append(f"Dòng {ln}: thiếu dấu | giữa tên file và lời đọc")
            continue
        fname = PurePosixPath(parts[0].strip().replace("\\", "/")).name
        member = by_name.get(fname)
        if not member:
            skipped.append(f"Dòng {ln}: không thấy file {fname} trong zip")
            continue
        info = zf.getinfo(member)
        if info.file_size > MAX_UPLOAD_BYTES:
            skipped.append(f"{fname}: quá lớn")
            continue
        try:
            c = add_clip(slug, zf.read(member), fname, parts[1], source="zip")
        except VoiceLoraError as e:
            skipped.append(f"{fname}: {e}")
            continue
        if c.get("blocking"):
            skipped.append(f"{fname}: {c['blocking'][0]}")
        added += 1
    return {"added": added, "skipped": skipped[:50], "skipped_count": len(skipped)}


# ------------------------------------------------------------------ môi trường huấn luyện

PROBE = r"""
import json, importlib.util as u
out = {"mods": {m: bool(u.find_spec(m)) for m in ("torch", "transformers", "peft", "accelerate", "safetensors", "pyarrow", "vieneu")}}
try:
    import torch
    out["torch"] = torch.__version__
    out["cuda"] = bool(torch.cuda.is_available())
    if out["cuda"]:
        p = torch.cuda.get_device_properties(0)
        out["gpu"] = p.name
        out["vram_gb"] = round(p.total_memory / 1024 ** 3, 1)
        out["bf16"] = bool(torch.cuda.is_bf16_supported())
except Exception as e:
    out["torch_error"] = f"{type(e).__name__}: {e}"
print("EVCS_PROBE" + json.dumps(out))
"""


def probe(force: bool = False) -> dict:
    """Kiểm tra máy có huấn luyện được không. Chạy trong tiến trình con để không nạp PyTorch vào máy chủ."""
    if not force and _probe_cache["data"] and time.time() - _probe_cache["at"] < 300:
        return _probe_cache["data"]
    try:
        r = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=180,
                           encoding="utf-8", errors="replace", check=False)
        line = next((ln for ln in r.stdout.splitlines() if ln.startswith("EVCS_PROBE")), None)
        info = json.loads(line[len("EVCS_PROBE"):]) if line else {"mods": {}, "probe_error": (r.stderr or "")[-300:]}
    except (subprocess.TimeoutExpired, OSError, ValueError) as e:
        info = {"mods": {}, "probe_error": f"{type(e).__name__}: {e}"}
    _probe_cache.update(at=time.time(), data=info)
    return info


def environment(force: bool = False) -> dict:
    info = probe(force)
    mods = info.get("mods", {})
    missing = [m for m in ("vieneu", "torch", "transformers", "peft", "accelerate", "safetensors", "pyarrow") if not mods.get(m)]
    problems, notes = [], []
    if missing:
        problems.append("Thiếu thư viện huấn luyện: " + ", ".join(missing) + ". Đóng ứng dụng rồi bấm đúp "
                        "start-huan-luyen-giong.bat (Windows) hoặc chạy `python run.py --with-voice-train`.")
    if mods.get("torch") and not info.get("cuda"):
        problems.append("Không thấy GPU NVIDIA (CUDA). Huấn luyện LoRA cần card NVIDIA ~6 GB VRAM. Có card mà vẫn báo lỗi: "
                        "PyTorch đang là bản CPU — chạy lại `python run.py --with-voice-train --reinstall`.")
    vram = info.get("vram_gb")
    if vram and vram < 5.5:
        notes.append(f"GPU chỉ có {vram} GB VRAM — app sẽ giảm batch và bật tiết kiệm bộ nhớ; có thể vẫn thiếu.")
    elif vram and vram < 8:
        notes.append(f"GPU {vram} GB VRAM — app bật gradient checkpointing để vừa bộ nhớ.")
    if info.get("cuda") and not info.get("bf16"):
        notes.append("GPU không hỗ trợ bf16 — huấn luyện ở fp32 (chậm hơn, tốn VRAM hơn).")
    if sys.version_info >= (3, 14):
        notes.append("Python 3.14 còn mới, có thể chưa có PyTorch CUDA. Nếu cài lỗi, dùng Python 3.12 hoặc 3.13.")
    if not toolkit_ready():
        problems.append("Chưa có bộ công cụ huấn luyện VieNeu — bấm 'Tải bộ công cụ' (cần Internet, vài MB).")
    if not shutil.which("ffmpeg"):
        problems.append("Chưa có FFmpeg (cần để đổi định dạng audio).")
    return {"ready": not problems, "problems": problems, "notes": notes, "gpu": info.get("gpu"), "vram_gb": vram,
            "cuda": bool(info.get("cuda")), "torch": info.get("torch"), "modules": mods,
            "probe_error": info.get("probe_error") or info.get("torch_error"),
            "toolkit": {"ready": toolkit_ready(), "tag": TOOLKIT_TAG, "path": str(toolkit_dir()),
                        "state": _toolkit_job["state"], "error": _toolkit_job["error"]},
            "python": sys.version.split()[0], "busy": busy_slug()}


def start_toolkit_download() -> str:
    with _lock:
        if _toolkit_job["state"] == "downloading":
            return "already-running"
        _toolkit_job.update(state="downloading", error=None)
        t = threading.Thread(target=_download_toolkit, name="voice-lora-toolkit", daemon=True)
        _toolkit_job["thread"] = t
        t.start()
    return "started"


TOOLKIT_GIT = "https://github.com/pnnbao97/VieNeu-TTS.git"


def _download_toolkit(client=None) -> None:
    """Tải zip của tag từ GitHub; lỗi (mạng chặn tải file nén…) mà máy có git → `git clone --depth 1` cùng tag."""
    import tempfile

    import httpx

    dest = toolkit_dir()
    try:
        try:
            cl = client or httpx.Client(timeout=120, follow_redirects=True)
            r = cl.get(TOOLKIT_URL)
            r.raise_for_status()
            install_toolkit_zip(r.content)
        except Exception as zip_err:
            git = shutil.which("git")
            if not git:
                raise
            log.warning("Tải zip bộ công cụ lỗi (%s) — thử git clone", zip_err)
            with tempfile.TemporaryDirectory(prefix="vieneu-") as td:
                r2 = subprocess.run([git, "clone", "--depth", "1", "--branch", TOOLKIT_TAG, TOOLKIT_GIT, td + "/repo"],
                                    capture_output=True, text=True, timeout=600, check=False)
                if r2.returncode != 0:
                    raise RuntimeError(f"zip: {zip_err}; git clone: {(r2.stderr or '').strip()[-200:]}") from zip_err
                install_toolkit_tree(Path(td) / "repo")
        _toolkit_job.update(state="done", error=None)
        log.info("Đã tải bộ công cụ huấn luyện VieNeu %s vào %s", TOOLKIT_TAG, dest)
    except Exception as e:  # noqa: BLE001 — báo cho chủ kênh
        _toolkit_job.update(state="failed", error=f"Không tải được bộ công cụ VieNeu {TOOLKIT_TAG}: {type(e).__name__}: {e}. "
                                                  "Kiểm tra Internet rồi bấm tải lại.")
        log.error("Tải bộ công cụ huấn luyện VieNeu lỗi: %s", e, extra={"evcs_source": "tts"})


def install_toolkit_tree(src: Path) -> Path:
    """Từ một bản clone của repo: chép finetune/ + src/ (+ LICENSE, pyproject.toml) vào thư mục bộ công cụ."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for p in src.rglob("*"):
            rel = p.relative_to(src).as_posix()
            if p.is_file() and ".git/" not in rel + "/" and any(rel.startswith(k) for k in TOOLKIT_KEEP):
                zf.write(p, f"repo/{rel}")
    return install_toolkit_zip(buf.getvalue())


def install_toolkit_zip(raw: bytes) -> Path:
    """Giải nén phần finetune/ + src/ của repo VieNeu-TTS (zip từ GitHub, có thư mục gốc VieNeu-TTS-x.y.z/)."""
    dest = toolkit_dir()
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for info in zf.infolist():
            parts = PurePosixPath(info.filename).parts
            if len(parts) < 2 or info.is_dir():
                continue
            rel = PurePosixPath(*parts[1:])
            if ".." in rel.parts or rel.is_absolute() or not any(str(rel).startswith(k) for k in TOOLKIT_KEEP):
                continue
            out = tmp.joinpath(*rel.parts)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(zf.read(info))
    if not all((tmp / "finetune" / f).is_file() for f in ("prepare_dataset.py", "train_lora.py", "make_voice.py")):
        shutil.rmtree(tmp, ignore_errors=True)
        raise VoiceLoraError("Gói tải về không có thư mục finetune/ của VieNeu-TTS")
    (tmp / ".evcs_toolkit").write_text(TOOLKIT_TAG, encoding="utf-8")
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp, dest)
    return dest


# ------------------------------------------------------------------ huấn luyện

def busy_slug() -> str | None:
    with _lock:
        for slug, j in _jobs.items():
            if j["thread"].is_alive():
                return slug
    return None


def write_metadata(data: dict) -> Path:
    ds = _pdir(data["slug"]) / "dataset"
    lines = ["file_name|text"] + [f"{c['file']}|{c['text']}" for c in data["clips"] if not c.get("blocking")]
    p = ds / "metadata.csv"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def pick_reference(data: dict) -> Path:
    """Clip 4–8 giây sạch nhất (to, ít ồn, không rè) để make_voice.py lấy speaker embedding."""
    good = [c for c in data["clips"] if not c.get("blocking")]
    if not good:
        raise VoiceLoraError("Không có clip đạt để làm giọng mẫu")

    def score(c):
        in_range = 4.0 <= c["duration"] <= 8.0
        return (in_range, not c.get("issues"), -c.get("noise_db", 0), c.get("rms", 0))

    best = max(good, key=score)
    return _pdir(data["slug"]) / "dataset" / "raw_audio" / best["file"]


def train_args(preset: str, env: dict) -> list[str]:
    p = PRESETS.get(preset)
    if not p:
        raise VoiceLoraError(f"Mức huấn luyện phải là một trong: {', '.join(PRESETS)}")
    args = ["--epochs", str(p["epochs"]), "--r", str(p["r"]), "--alpha", str(p["r"] * 2), "--target", p["target"]]
    vram = env.get("vram_gb") or 0
    if vram and vram < 5.5:
        args += ["--batch-size", "1", "--grad-accum", "16", "--grad-checkpoint"]
    elif vram and vram < 8:
        args += ["--batch-size", "2", "--grad-accum", "8", "--grad-checkpoint"]
    if env.get("cuda") and env.get("bf16") is False:
        args.append("--no-bf16")
    return args


def start_training(slug: str, preset: str = "chuan", skip_env_check: bool = False) -> dict:
    with _lock:
        data = _load(slug)
        s = summary(data)
        if data["train"].get("state") in RUNNING:
            raise VoiceLoraError("Giọng này đang huấn luyện")
        other = busy_slug()
        if other:
            raise VoiceLoraError(f"Đang huấn luyện giọng '{other}' — mỗi lần chỉ huấn luyện một giọng (dùng chung GPU)")
        if not s["dataset_ready"]:
            raise VoiceLoraError(" ".join(s["dataset_reasons"]))
        info = probe() if skip_env_check else environment(force=True)
        if not skip_env_check and not info["ready"]:
            raise VoiceLoraError(" ".join(info["problems"]))
        env = {"vram_gb": info.get("vram_gb"), "cuda": info.get("cuda"),
               "bf16": (probe().get("bf16") if info.get("cuda") else None)}
        extra = train_args(preset, env)
        write_metadata(data)
        data["train"] = {"state": "queued", "preset": preset, "args": extra, "started_at": _now(), "phase_started_at": _now(),
                         "step": 0, "total_steps": None, "history": [], "warnings": [], "error": None}
        _save(data)
        job = {"proc": None, "cancel": False}
        job["thread"] = threading.Thread(target=_run_pipeline, args=(slug, extra, job), name=f"voice-lora-{slug}", daemon=True)
        _jobs[slug] = job
        job["thread"].start()
    return get_project(slug)


def cancel_training(slug: str) -> dict:
    with _lock:
        job = _jobs.get(slug)
        if not job or not job["thread"].is_alive():
            raise VoiceLoraError("Giọng này không có lượt huấn luyện đang chạy")
        job["cancel"] = True
        proc = job.get("proc")
    if proc and proc.poll() is None:
        _kill_tree(proc)
    job["thread"].join(timeout=20)
    return get_project(slug)


def _kill_tree(proc: subprocess.Popen) -> None:
    """Dừng script và cả tiến trình con của nó (DataLoader worker của PyTorch), không để GPU bị giữ."""
    import signal

    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)  # Popen(start_new_session=True) → pid = mã nhóm tiến trình
        except (ProcessLookupError, PermissionError):
            proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        if os.name != "nt":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        proc.kill()


STEP_RE = re.compile(r"step (\d+)/(\d+)\s+loss ([\d.]+).*?acc_cb0 ([\d.]+).*?(\d+)s\s*$")
EVAL_RE = re.compile(r"\[eval\] (?:step (\d+)|final)\s+loss ([\d.]+)\s+acc_cb0 ([\d.]+)")
PREP_RE = re.compile(r"^\s*(\d+)/(\d+)\s+\(\d+s\)")
WROTE_RE = re.compile(r"wrote .*?: (\d+) rows, ([\d.]+) min of audio, skipped=(\d+)")


def _parse(slug: str, line: str, st: dict) -> None:
    """Đọc log của script VieNeu → tiến độ cho giao diện."""
    upd: dict[str, Any] = {}
    if m := STEP_RE.search(line):
        step, total = int(m[1]), int(m[2])
        el = int(m[5])
        upd.update(step=step, total_steps=total, loss=float(m[3]), acc_cb0=float(m[4]),
                   eta_seconds=int(el / step * (total - step)) if step else None)
        st["history"].append({"step": step, "loss": float(m[3]), "acc": float(m[4])})
        if step >= 20 and float(m[4]) < 0.05 and not st.get("warned_acc"):
            st["warned_acc"] = True
            st["warnings"].append("acc_cb0 gần 0 sau 20 bước: lời đọc có thể không khớp audio (kiểm tra lại các clip có cảnh báo).")
    elif m := EVAL_RE.search(line):
        upd.update(eval_loss=float(m[2]), eval_acc_cb0=float(m[3]))
        if m[1]:
            st["history"].append({"step": int(m[1]), "eval_loss": float(m[2]), "eval_acc": float(m[3])})
    elif m := PREP_RE.search(line):
        upd.update(prep_done=int(m[1]), prep_total=int(m[2]))
    elif m := WROTE_RE.search(line):
        upd.update(prep_rows=int(m[1]), prep_minutes=float(m[2]), prep_skipped=int(m[3]))
    if upd:
        st["history"] = st["history"][-300:]
        st.update(upd)
        now = time.time()
        if now - st.get("_flushed", 0) > 2 or "eval_loss" in upd:
            st["_flushed"] = now
            _update_train(slug, **{k: v for k, v in st.items() if not k.startswith("_")})


def _run_step(slug: str, job: dict, phase: str, cmd: list[str], st: dict, logf) -> None:
    st["state"] = phase
    st["phase_started_at"] = _now()
    _update_train(slug, **{k: v for k, v in st.items() if not k.startswith("_")})
    logf.write(f"\n===== {PHASE_LABEL[phase]} — {_now()}\n$ {' '.join(cmd)}\n")
    logf.flush()
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "HF_HUB_DISABLE_PROGRESS_BARS": "1"}
    # tiến trình riêng một nhóm → Huỷ dừng được cả tiến trình con (_kill_tree)
    group = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
             else {"start_new_session": True})
    # cwd = thư mục của giọng: script VieNeu (safe_path) từ chối mọi đường dẫn nằm ngoài thư mục đang chạy
    proc = subprocess.Popen(cmd, cwd=str(_pdir(slug)), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", bufsize=1, env=env, **group)
    job["proc"] = proc
    tail: list[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        logf.write(line)
        logf.flush()
        tail = (tail + [line.rstrip()])[-15:]
        _parse(slug, line, st)
    rc = proc.wait()
    job["proc"] = None
    if job["cancel"]:
        raise InterruptedError
    if rc != 0:
        raise RuntimeError(_explain(phase, rc, tail))


def _explain(phase: str, rc: int, tail: list[str]) -> str:
    txt = "\n".join(tail)
    low = txt.lower()
    hint = ""
    if "out of memory" in low or "cuda oom" in low:
        hint = "GPU hết bộ nhớ (VRAM). Đóng game/ứng dụng dùng GPU, hoặc chọn mức 'Nhanh'."
    elif "needs a cuda gpu" in low:
        hint = "Không thấy GPU CUDA. Cài lại bằng `python run.py --with-voice-train --reinstall`."
    elif "no module named" in low:
        hint = "Thiếu thư viện. Chạy `python run.py --with-voice-train`."
    elif any(k in low for k in ("connection", "resolve", "huggingface", "hf_hub", "timed out")):
        hint = "Không tải được model gốc từ Hugging Face — kiểm tra Internet (lần đầu tải vài trăm MB)."
    elif "0 rows" in low or "no rows" in low:
        hint = "Không clip nào qua được bước chuẩn bị — kiểm tra độ dài clip (3–15 giây) và lời đọc."
    last = tail[-1] if tail else ""
    return f"{PHASE_LABEL[phase]} thất bại (mã {rc}). {hint} Dòng cuối: {last[:300]}".strip()


def _run_pipeline(slug: str, extra: list[str], job: dict) -> None:
    pdir = _pdir(slug)
    out_dir = pdir / "output"
    merged = out_dir / slug / "merged"
    py = sys.executable
    tk = toolkit_dir()
    st: dict[str, Any] = dict(_load(slug)["train"])
    st.setdefault("history", [])
    st.setdefault("warnings", [])
    with open(pdir / "train.log", "a", encoding="utf-8") as logf:
        try:
            parquet = pdir / "dataset" / "train.parquet"
            _run_step(slug, job, "preparing", [py, str(tk / "finetune" / "prepare_dataset.py"), "--dataset-dir", str(pdir / "dataset"),
                                               "--out", str(parquet), "--min-sec", str(CLIP_MIN_SEC), "--max-sec", str(CLIP_MAX_SEC)],
                      st, logf)
            if not parquet.exists():
                raise RuntimeError("Bước chuẩn bị không tạo ra train.parquet — xem nhật ký huấn luyện.")
            shutil.rmtree(out_dir / slug, ignore_errors=True)  # lần huấn luyện mới thay hẳn bản cũ
            _run_step(slug, job, "training", [py, str(tk / "finetune" / "train_lora.py"), "--data", str(parquet), "--run", slug,
                                              "--output-dir", str(out_dir), "--merge", *extra], st, logf)
            if not merged.is_dir():
                raise RuntimeError("Huấn luyện xong nhưng không thấy model đã merge — xem nhật ký huấn luyện.")
            data = _load(slug)
            ref = pick_reference(data)
            cmd = [py, str(tk / "finetune" / "make_voice.py"), "--audio", str(ref), "--name", data.get("voice_name") or data["name"],
                   "--description", data.get("description") or "Giọng riêng của kênh", "--out", str(merged), "--default"]
            if data.get("gender"):
                cmd += ["--gender", data["gender"]]
            _run_step(slug, job, "packaging", cmd, st, logf)
            if not (merged / "voices_v3_turbo.json").is_file():
                raise RuntimeError("Không tạo được voices_v3_turbo.json cho giọng riêng.")
            with _lock:
                data = _load(slug)
                data["model_dir"] = str(merged)
                st.update(state="done", finished_at=_now(), eta_seconds=0, reference_clip=ref.name)
                data["train"].update({k: v for k, v in st.items() if not k.startswith("_")})
                _save(data)
            logf.write(f"\n===== Xong: {merged}\n")
        except InterruptedError:
            _update_train(slug, state="cancelled", finished_at=_now(), error=None)
            logf.write("\n===== Đã huỷ theo yêu cầu\n")
        except Exception as e:  # noqa: BLE001 — mọi lỗi phải hiện cho chủ kênh
            msg = str(e) if isinstance(e, (RuntimeError, VoiceLoraError)) else f"{type(e).__name__}: {e}"
            st.update(state="failed", finished_at=_now(), error=msg)
            _update_train(slug, **{k: v for k, v in st.items() if not k.startswith("_")})
            logf.write(f"\n===== Lỗi: {msg}\n")
            log.error("Huấn luyện giọng riêng '%s' lỗi: %s", slug, msg, extra={"evcs_source": "tts"})
        finally:
            with _lock:
                if _jobs.get(slug) is job:
                    _jobs.pop(slug, None)


def read_log(slug: str, lines: int = 200) -> str:
    p = _pdir(slug) / "train.log"
    if not p.exists():
        return ""
    with open(p, encoding="utf-8", errors="replace") as f:
        return "".join(f.readlines()[-max(1, min(lines, 2000)):])


# ------------------------------------------------------------------ dùng giọng cho video

def activate(session, slug: str, actor: str) -> dict:
    """Trỏ VieNeu sang model đã fine-tune và đặt giọng mặc định = giọng riêng."""
    from ...runtime_config import save
    from ...workers.jobs import set_setting

    with _lock:
        data = _load(slug)
    if not _model_ready(data):
        raise VoiceLoraError("Giọng chưa huấn luyện xong")
    save(session, {"vieneu_custom_model": data["model_dir"]}, [], actor)
    set_setting(session, "voice", data.get("voice_name") or data["name"])
    session.commit()
    s = get_settings()
    warnings = []
    if s.tts_provider in ("demo", "vieneu_http"):
        warnings.append(f"Cách chạy VieNeu đang là '{s.tts_provider}' — giọng riêng chỉ dùng được khi chọn 'auto' hoặc "
                        "'vieneu_local' (Thiết lập → Giọng đọc VieNeu).")
    if not probe().get("cuda"):
        warnings.append("Máy không có GPU CUDA: model giọng riêng chạy bằng PyTorch trên CPU, đọc sẽ chậm hơn nhiều so với giọng có sẵn.")
    return {"active": summary(_load(slug)), "warnings": warnings}


def deactivate(session, actor: str) -> dict:
    from ...models import AppSetting
    from ...runtime_config import save
    from ...workers.jobs import set_setting

    names = {p["voice_name"] for p in list_projects()}
    save(session, {}, ["vieneu_custom_model"], actor)
    row = session.get(AppSetting, "voice")
    if row and row.value in names:
        set_setting(session, "voice", get_settings().vieneu_voice)
    session.commit()
    return {"ok": True, "voice": get_settings().vieneu_voice}
