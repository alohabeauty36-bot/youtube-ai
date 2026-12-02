"""Âm thanh như phòng mix: làm đẹp giọng đọc rồi chuẩn hoá cả bản mix về chuẩn YouTube (-14 LUFS, đỉnh thật ≤ -1,5 dBTP).

- Giọng đọc (chỉ rãnh giọng, trước khi trộn nhạc): lọc ù dưới 75 Hz, bớt đục 250 Hz, sáng rõ 3,2 kHz, giảm xì "s" (de-esser),
  nén nhẹ để câu to câu nhỏ đều nhau — chuỗi xử lý giọng chuẩn của podcast/YouTube, toàn bộ bằng filter có sẵn của FFmpeg.
- Bản mix cuối: loudnorm EBU R128 HAI LƯỢT (lượt 1 đo, lượt 2 chỉnh tuyến tính theo số đo) — không bóp méo động như một lượt.
  YouTube tự hạ video to hơn -14 LUFS; video nhỏ hơn thì nghe yếu hơn video khác → chuẩn đúng -14 là tối ưu.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

VOICE_CHAIN = ("highpass=f=75,equalizer=f=250:t=q:w=1.0:g=-2,equalizer=f=3200:t=q:w=1.2:g=2.5,deesser=i=0.35,"
               "acompressor=threshold=0.089:ratio=2.6:attack=8:release=160:makeup=1.5")


def voice_chain(settings) -> str | None:
    return VOICE_CHAIN if getattr(settings, "voice_polish", True) else None


def measure(path: Path, target: float = -14.0, tp: float = -1.5) -> dict | None:
    """Lượt 1 loudnorm: độ to tích hợp (LUFS), đỉnh thật, dải động của rãnh âm thanh."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                        f"loudnorm=I={target}:TP={tp}:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=1800)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
        return {k: float(d[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    except (ValueError, KeyError):
        return None


def master(src: Path, out: Path, target: float = -14.0, tp: float = -1.5) -> dict:
    """Lượt 2: chỉnh độ to theo số đo, giữ nguyên hình (copy). Trả số đo trước/sau. Lỗi → giữ nguyên file, báo lý do."""
    m = measure(src, target, tp)
    if not m or m["input_i"] < -70:  # im lặng / không đo được
        return {"ok": False, "reason": "không đo được độ to", "before": m}
    af = (f"loudnorm=I={target}:TP={tp}:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true,"
          "aresample=48000")
    tmp = out.with_suffix(".master.tmp.mp4")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
                        "-af", af, "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
                        str(tmp)], capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not tmp.exists():
        log.info("Chuẩn hoá âm lượng lỗi, giữ bản mix gốc: %s", (r.stderr or "")[-300:])
        tmp.unlink(missing_ok=True)
        return {"ok": False, "reason": "FFmpeg loudnorm lỗi", "before": m}
    os.replace(tmp, out)
    return {"ok": True, "target": target, "before": m, "after": measure(out, target, tp)}
