"""Phụ đề khớp TỪNG TỪ: căn chữ kịch bản vào giọng đọc thật bằng stable-ts (MIT, github.com/jianfch/stable-ts) chạy trên
faster-whisper (MIT) — "forced alignment": đã biết chữ, chỉ tìm mốc thời gian, nên chính xác hơn nhận giọng thông thường.

Trước đây chữ karaoke sáng dần theo SỐ KÝ TỰ (ước lượng) trong từng câu: câu có chỗ ngừng / đọc nhanh-chậm thì chữ sáng lệch
tiếng. Có căn từ: mỗi từ sáng đúng lúc được đọc, khối phụ đề đổi đúng lúc. Tuỳ chọn (cài bằng --with-director-ai), chạy CPU;
lần đầu tải model ("base" ~150 MB). Kết quả lưu đệm cạnh file giọng đọc. Lỗi / lệch nhiều → dùng cách ước lượng cũ.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
import unicodedata
from pathlib import Path

log = logging.getLogger(__name__)
_MODELS: dict = {}


def available() -> bool:
    from . import _has

    return _has("stable_whisper") and _has("faster_whisper")


def norm(w: str) -> str:
    w = unicodedata.normalize("NFC", w).lower()
    return re.sub(r"[^\w]", "", w)


def _model(name: str):
    if name not in _MODELS:
        import stable_whisper

        try:
            _MODELS[name] = stable_whisper.load_faster_whisper(name, device="cpu", compute_type="int8")
        except Exception:  # noqa: BLE001 — bản stable-ts cũ: model whisper gốc (cần torch)
            _MODELS[name] = stable_whisper.load_model(name, device="cpu")
    return _MODELS[name]


def raw_words(audio: Path, text: str, model_name: str) -> list[tuple[str, float, float]]:
    res = _model(model_name).align(str(audio), text, language="vi")
    words = res.all_words() if hasattr(res, "all_words") else [w for s in res.segments for w in s.words]
    return [(w.word.strip(), float(w.start), float(w.end)) for w in words if w.word.strip()]


def map_words(segments: list[dict], aligned: list[tuple[str, float, float]]) -> list[list[tuple[float, float]]] | None:
    """Gán mốc thời gian từ căn được cho từng TỪ (tách theo dấu cách) của từng đoạn TTS. None nếu lệch quá nhiều."""
    toks = [(i, k, norm(w)) for i, s in enumerate(segments) for k, w in enumerate(s["text"].split())]
    if not toks or not aligned:
        return None
    a_norm = [norm(w) for w, _, _ in aligned]
    sm = difflib.SequenceMatcher(None, [t[2] for t in toks], a_norm, autojunk=False)
    times: list[tuple[float, float] | None] = [None] * len(toks)
    for blk in sm.get_matching_blocks():
        for d in range(blk.size):
            _, s, e = aligned[blk.b + d]
            times[blk.a + d] = (s, e)
    matched = sum(1 for t in times if t)
    if matched < 0.8 * len(toks):
        return None
    out: list[list[tuple[float, float]]] = [[] for _ in segments]
    for j, (i, _, _) in enumerate(toks):
        seg = segments[i]
        t = times[j]
        if t is None or not (seg["start"] - 0.6 <= t[0] <= seg["end"] + 0.6):  # nội suy trong đoạn
            prev = next((times[x][1] for x in range(j - 1, -1, -1) if times[x] and toks[x][0] == i), seg["start"])
            nxt = next((times[x][0] for x in range(j + 1, len(toks)) if times[x] and toks[x][0] == i), seg["end"])
            t = (prev, max(prev + 0.05, nxt))
        s = max(seg["start"], min(t[0], seg["end"]))
        e = max(s + 0.04, min(t[1], seg["end"]))
        if out[i] and s < out[i][-1][0]:
            s = out[i][-1][0]
        out[i].append((round(s, 3), round(e, 3)))
    return out


def word_times(audio: Path, segments: list[dict], model_name: str = "base") -> tuple[list | None, str]:
    """(mốc từng từ theo đoạn | None, ghi chú). Lưu đệm words_<model>.json cạnh file audio."""
    cf = audio.parent / f"words_{model_name}.json"
    sig = [s["text"] for s in segments]
    if cf.exists():
        try:
            d = json.loads(cf.read_text(encoding="utf-8"))
            if d.get("sig") == sig:
                return d["words"], "dùng lại kết quả căn từ đã lưu"
        except ValueError:
            pass
    if not available():
        return None, "Chưa cài stable-ts + faster-whisper (python run.py --with-director-ai)"
    try:
        aligned = raw_words(audio, " ".join(sig), model_name)
    except Exception as e:  # noqa: BLE001
        log.info("Căn phụ đề từng từ lỗi: %s", e)
        return None, f"stable-ts lỗi: {str(e)[:160]}"
    words = map_words(segments, aligned)
    if words is None:
        return None, "Căn từ lệch nhiều so với kịch bản → dùng phụ đề ước lượng"
    cf.write_text(json.dumps({"sig": sig, "words": words}, ensure_ascii=False), encoding="utf-8")
    return words, f"căn {sum(len(w) for w in words)} từ bằng stable-ts ({model_name})"
