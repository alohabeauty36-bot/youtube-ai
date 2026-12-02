"""Phụ đề SRT + ASS từ mốc thời gian segment TTS thật (không ước lượng theo cả bài)."""
from __future__ import annotations

from pathlib import Path

MAX_LINE = 42


def _fmt_srt(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_ass(t: float) -> str:
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def split_lines(text: str, max_line: int = MAX_LINE) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        if len(cur) + len(w) + 1 > max_line and cur:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return lines


def build_cues(segments: list[dict], words: list | None = None) -> list[tuple]:
    """Khối phụ đề (start, end, text[, timing]). words (tuỳ chọn, director/align.py): mốc (start, end) của từng từ trong từng
    đoạn → khối đổi đúng lúc từ đầu khối được đọc và karaoke sáng đúng từng từ (timing = {"lead", "durs"})."""
    cues = []
    for si, s in enumerate(segments):
        lines = split_lines(s["text"])
        blocks = [lines[i:i + 2] for i in range(0, len(lines), 2)]
        if len(blocks) > 1 and len(" ".join(blocks[-1])) < 14:  # vài chữ lẻ cuối câu: ghép vào khối trước, không hiện lẻ loi
            tail = blocks.pop()
            blocks[-1][-1] = blocks[-1][-1] + " " + " ".join(tail)
        wt = words[si] if words and si < len(words) else None
        if wt and len(wt) == len(s["text"].split()):
            k = 0
            for bi, b in enumerate(blocks):
                n = len(" ".join(b).split())
                a = s["start"] if bi == 0 else wt[k][0]
                e = wt[k + n][0] if bi + 1 < len(blocks) else s["end"]
                starts = [w[0] for w in wt[k:k + n]]
                durs = [max(0.01, (starts[j + 1] if j + 1 < n else max(e, wt[k + n - 1][1])) - starts[j]) for j in range(n)]
                cues.append((a, max(e, a + 0.2), "\n".join(b), {"lead": max(0.0, starts[0] - a), "durs": durs}))
                k += n
            continue
        total_chars = sum(len(" ".join(b)) for b in blocks) or 1
        t = s["start"]
        span = s["end"] - s["start"]
        for b in blocks:
            d = span * len(" ".join(b)) / total_chars
            cues.append((t, t + d, "\n".join(b)))
            t += d
    return cues


def write_srt(cues, path: Path) -> Path:
    out = []
    for i, c in enumerate(cues, 1):
        a, b, txt = c[0], c[1], c[2]
        out.append(f"{i}\n{_fmt_srt(a)} --> {_fmt_srt(b)}\n{txt}\n")
    path.write_text("\n".join(out), encoding="utf-8")
    return path


def karaoke_text(txt: str, dur: float, timing: dict | None = None) -> str:
    """Chữ sáng dần theo giọng đọc: mỗi từ một thẻ \\kf. Có timing (căn từng từ) → đúng thời lượng thật của từng từ;
    không có → chia thời lượng khối theo số ký tự."""
    lines = txt.split("\n")
    words = [(li, w) for li, ln in enumerate(lines) for w in ln.split()]
    total = sum(len(w) + 1 for _, w in words) or 1
    cs_total = max(1, int(round(dur * 100)))
    real = timing and len(timing.get("durs") or []) == len(words)
    out, used, cur_line = [], 0, 0
    if real and timing.get("lead", 0) >= 0.05:
        lead = int(round(timing["lead"] * 100))
        out.append(f"{{\\k{lead}}}")
        used += lead
    for k, (li, w) in enumerate(words):
        if real:
            cs = max(1, int(round(timing["durs"][k] * 100)))
            if k == len(words) - 1:
                cs = max(1, min(cs, cs_total - used))
        else:
            cs = cs_total - used if k == len(words) - 1 else max(1, int(round(cs_total * (len(w) + 1) / total)))
        used += cs
        if li != cur_line:
            out.append("\\N")
            cur_line = li
        elif out and k > 0:
            out.append(" ")
        out.append(f"{{\\kf{cs}}}{w}")
    return "".join(out)


def write_ass(cues, path: Path, font_name: str = "DejaVu Sans", style: str = "karaoke",
              right_busy: list[tuple[float, float]] | None = None, margin_r: int = 600) -> Path:
    """karaoke (mặc định): chữ đậm viền đen, từng từ chuyển từ trắng sang vàng theo giọng đọc, hiện/ẩn mờ nhẹ.
    classic: hộp nền tối, chữ trắng (kiểu cũ). right_busy: khoảng thời gian góc phải bị linh vật chiếm → phụ đề dời trái."""
    if style == "classic":
        st = f"Style: Default,{font_name},46,&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,0,0,0,0,100,100,0,0,3,2,0,2,120,120,190,1"
    else:  # Primary = màu khi đã đọc (vàng), Secondary = màu chưa đọc (trắng); viền đen dày + bóng
        st = f"Style: Default,{font_name},54,&H0000D7FF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0.5,0,1,3.6,1.6,2,140,140,150,1"
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{st}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    nl = "\\N"
    ev = []
    for c in cues:
        a, b, txt = c[0], c[1], c[2]
        body = ("{\\fad(120,90)}" + karaoke_text(txt, b - a, c[3] if len(c) > 3 else None)) if style != "classic" else txt.replace("\n", nl)
        busy = any(a < e - 0.05 and b > s + 0.05 for s, e in (right_busy or []))
        ml, mr = (60, margin_r) if busy else (0, 0)
        ev.append("Dialogue: 0,{},{},Default,,{},{},0,,{}".format(_fmt_ass(a), _fmt_ass(b), ml, mr, body))
    path.write_text(head + "\n".join(ev) + "\n", encoding="utf-8")
    return path
