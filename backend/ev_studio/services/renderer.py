"""FFmpeg renderer: H.264/AAC MP4 1920×1080 30fps yuv420p 48 kHz; phụ đề burn-in (libass); preview 360p.
Mọi file ghi vào *.tmp rồi atomic rename; crash không xoá artifact bước trước."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from ..config import get_settings
from ..errors import PermanentError, RetryableError

log = logging.getLogger(__name__)


def _run(cmd: list[str], timeout: int = 3600) -> subprocess.CompletedProcess:
    log.info("ffmpeg: %s", " ".join(cmd[:6]) + " …")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise RetryableError("FFmpeg quá thời gian") from e
    if r.returncode != 0:
        raise PermanentError(f"FFmpeg lỗi: {r.stderr[-800:]}")
    return r


def render_scene_clip(image: Path, duration: float, out: Path, ken_burns: bool, fps: int) -> Path:
    """Mỗi cảnh → clip trung gian (không âm thanh)."""
    frames = max(1, round(duration * fps))
    if ken_burns:
        vf = (f"scale=2304:1296,zoompan=z='min(zoom+0.0006,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
              f":d={frames}:s=1920x1080:fps={fps},format=yuv420p")
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(image), "-vf", vf, "-frames:v", str(frames)]
    else:
        cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", str(fps), "-i", str(image),
               "-vf", "format=yuv420p", "-frames:v", str(frames), "-tune", "stillimage"]
    tmp = out.with_suffix(".tmp.mp4")
    _run(cmd + ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-r", str(fps), "-an", str(tmp)])
    os.replace(tmp, out)
    return out


MOTIONS = ("zoom_in", "zoom_out", "pan_right", "pan_left")
# Dùng lại một video B-roll: phóng 1,3× rồi cắt một vùng khác (giữa / trái / phải / trên) → trông như cảnh quay khác
REFRAME_CROP = {"center": (288, 162), "left": (0, 162), "right": (576, 162), "top": (288, 0)}
FADE = 0.35  # giây: lớp chữ trượt + hiện dần


def _zoompan(motion: str, frames: int, fps: int, per_frame: bool = False) -> str:
    """Ken Burns có hướng: phóng to / thu nhỏ / lia phải / lia trái (đổi luân phiên giữa các cảnh).
    per_frame=True: đầu vào là video (mỗi khung vào → 1 khung ra), dùng cho tranh vẽ tay đang chuyển nét chì → màu."""
    n = max(1, frames)
    if motion == "zoom_out":
        z, x, y = f"1.14-0.12*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    elif motion == "pan_right":
        z, x, y = "1.12", f"(iw-iw/zoom)*on/{n}", "ih/2-(ih/zoom/2)"
    elif motion == "pan_left":
        z, x, y = "1.12", f"(iw-iw/zoom)*(1-on/{n})", "ih/2-(ih/zoom/2)"
    elif motion == "push":  # đẩy máy chậm (clip B-roll đứng im — director/grammar.py)
        z, x, y = f"1+0.06*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    else:
        z, x, y = f"1.02+0.12*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    return (f"scale=2496:1404:force_original_aspect_ratio=increase,crop=2496:1404,"
            f"zoompan=z='{z}':x='{x}':y='{y}':d={1 if per_frame else n}:s=1920x1080:fps={fps}")


def render_layered_clip(bg: dict, overlay: Path | None, duration: float, out: Path, fps: int, leaks: dict | None = None,
                        look: str | None = None) -> Path:
    """Một cảnh = nền chuyển động (video B-roll / ảnh Ken Burns / đồ họa Ken Burns) + lớp phủ RGBA trượt vào.
    bg = {"kind": "video"|"image"|"graphic", "path": str, "offset": giây, "motion": ..., "dim": 0..1}
    look = chuỗi filter chỉnh màu của Đạo diễn (director/grade.py) cho nền tư liệu; None = chỉnh nhẹ mặc định."""
    frames = max(1, round(duration * fps))
    dim = float(bg.get("dim") or 0)
    dim_eq = f",eq=brightness={-0.25 * dim:.3f}:saturation={1.08 - 0.3 * dim:.3f}" if dim else ""
    grade = ("," + look + dim_eq) if look else (dim_eq or ",eq=saturation=1.06:contrast=1.03")
    if bg["kind"] == "video":
        inp = ["-ss", f"{float(bg.get('offset') or 0):.2f}", "-stream_loop", "-1", "-i", str(bg["path"])]
        rf = REFRAME_CROP.get(bg.get("reframe") or "")
        fit = (f"scale=2496:1404:force_original_aspect_ratio=increase,crop=1920:1080:{rf[0]}:{rf[1]}" if rf
               else "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080")
        push = f",{_zoompan('push', frames, fps, per_frame=True)}" if bg.get("motion") == "push" else ""
        vf = f"[0:v]{fit},setsar=1,fps={fps}{push},setsar=1{grade},format=yuv420p[bg]"
    elif bg["kind"] == "drawn":  # tranh vẽ tay: giấy → nét chì quét dần → màu loang vào → Ken Burns
        t_in = f"{duration + 1.5:.2f}"
        inp = ["-loop", "1", "-t", t_in, "-i", str(bg["paper"]), "-loop", "1", "-t", t_in, "-i", str(bg["sketch"]),
               "-loop", "1", "-t", t_in, "-i", str(bg["path"])]
        draw = max(0.6, min(1.6, duration * 0.3))
        col = max(0.4, min(0.9, duration * 0.18))
        norm = f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,fps={fps},format=yuv420p"
        vf = (f"[0:v]{norm}[pp];[1:v]{norm}[sk];[2:v]{norm}[co];"
              f"[pp][sk]xfade=transition=wiperight:duration={draw:.2f}:offset=0.05[ps];"
              f"[ps][co]xfade=transition=fade:duration={col:.2f}:offset={0.2 + draw:.2f}[pc];"
              f"[pc]{_zoompan(bg.get('motion') or 'zoom_in', frames, fps, per_frame=True)},setsar=1{grade},format=yuv420p[bg]")
    elif bg.get("motion") == "none":  # slide đồ họa (kiểu giải thích): nền đứng yên, chỉ chữ/icon chuyển động
        inp = ["-loop", "1", "-framerate", str(fps), "-i", str(bg["path"])]
        vf = f"[0:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,fps={fps}{grade},format=yuv420p[bg]"
    else:
        inp = ["-i", str(bg["path"])]
        vf = f"[0:v]{_zoompan(bg.get('motion') or 'zoom_in', frames, fps)},setsar=1{grade},format=yuv420p[bg]"
    n_bg = 3 if bg["kind"] == "drawn" else 1
    cmd = ["ffmpeg", "-y", "-v", "error", *inp]
    from .media.motion_text import load_layers

    layers = load_layers(overlay)
    if layers:  # chữ có hiệu ứng: mỗi lớp một input, xếp chồng với chuyển động riêng
        vf, last = vf, "bg"
        for i, ly in enumerate(layers, start=1):
            if ly.get("seq"):
                cmd += ["-framerate", str(fps), "-start_number", "0", "-i", ly["seq"]]
            else:
                cmd += ["-loop", "1", "-framerate", str(fps), "-i", ly["path"]]
            vf += ";" + _layer_filter(i, ly, duration, last, input_idx=n_bg + i - 1)
            last = f"v{i}"
        vf += f";[{last}]format=yuv420p[v]"
        outmap = "[v]"
    elif overlay is not None:
        cmd += ["-loop", "1", "-framerate", str(fps), "-i", str(overlay)]
        vf += (f";[{n_bg}:v]format=rgba,fade=t=in:st=0:d={FADE}:alpha=1[ov];"
               f"[bg][ov]overlay=x='if(lt(t,{FADE}),-70*(1-t/{FADE}),0)':y=0:shortest=0:format=auto,format=yuv420p[v]")
        outmap = "[v]"
    else:
        outmap = "[bg]"
    if bg.get("mascot"):  # linh vật dẫn chuyện góc dưới phải (media/mascot.py)
        from .media import mascot as ms

        n_inputs = sum(1 for a in cmd if a == "-i")
        mf, last, extra = ms.filters(bg["mascot"], duration, outmap.strip("[]"), n_inputs, fps)
        cmd += extra
        vf += ";" + mf + f";[{last}]format=yuv420p[vm]"
        outmap = "[vm]"
    if leaks:  # chuyển cảnh lóe sáng (media/transitions.py): vệt sáng sáng dần cuối cảnh / tắt dần đầu cảnh
        from .media import transitions

        n_inputs = sum(1 for a in cmd if a == "-i")
        lf, last, extra = transitions.filters(leaks, duration, outmap.strip("[]"), n_inputs)
        if lf:
            cmd += extra
            vf += ";" + lf + f";[{last}]format=yuv420p[vl]"
            outmap = "[vl]"
    tmp = out.with_suffix(".tmp.mp4")
    _run(cmd + ["-filter_complex", vf, "-map", outmap, "-frames:v", str(frames), "-r", str(fps), "-an",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", str(tmp)])
    os.replace(tmp, out)
    return out


ANIM_D = 0.45  # giây: thời gian một hiệu ứng chữ chạy xong


def _layer_filter(i: int, ly: dict, duration: float, base: str, input_idx: int | None = None) -> str:
    """Một lớp chữ: hiện dần + chuyển động giảm tốc (ease-out bậc 3) bắt đầu ở `delay`; mờ dần khi hết cảnh."""
    d = float(ly.get("delay") or 0)
    anim = ly.get("anim") or "static"
    x0, y0 = int(ly.get("x") or 0), int(ly.get("y") or 0)
    p = f"min(max((t-{d:.2f})/{ANIM_D},0),1)"
    e = f"(1-pow(1-{p},3))"
    x, y = f"{x0}", f"{y0}"
    if anim == "slide":
        x = f"{x0}-160*(1-{e})"
    elif anim == "rise":
        y = f"{y0}+38*(1-{e})"
    elif anim == "pop":
        y = f"{y0}+22*(1-{e})"
    chain = f"[{i if input_idx is None else input_idx}:v]format=rgba"
    if anim != "static":
        if anim != "count":
            chain += f",fade=t=in:st={d:.2f}:d={ANIM_D * 0.8:.2f}:alpha=1"
        else:
            chain += f",setpts=PTS+{d:.2f}/TB"  # số bắt đầu đếm sau `delay`
        if duration > 2.2:
            chain += f",fade=t=out:st={duration - 0.35:.2f}:d=0.3:alpha=1"
    en = f":enable='gte(t,{d:.2f})'" if anim == "count" else ""
    return f"{chain}[l{i}];[{base}][l{i}]overlay=x='{x}':y='{y}':format=auto:eof_action=repeat{en}[v{i}]"


ASPECT = 16 / 9  # video YouTube luôn 16:9 (1920×1080)
MIN_SOURCE_ASPECT = 1.3  # tư liệu nguồn hẹp hơn ~4:3 (dọc/vuông) cắt sang 16:9 sẽ mất chủ thể → không dùng làm nền


def media_aspect(path: Path, media_type: str) -> float | None:
    """Tỉ lệ rộng/cao của ảnh hoặc video nguồn (None nếu không đọc được)."""
    try:
        if media_type == "video":
            r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=width,height:stream_side_data=rotation", "-of", "json", str(path)],
                               capture_output=True, text=True)
            import json as _json

            st = (_json.loads(r.stdout or "{}").get("streams") or [{}])[0]
            w, h = int(st.get("width") or 0), int(st.get("height") or 0)
            rot = abs(int(next((d.get("rotation", 0) for d in st.get("side_data_list") or [] if "rotation" in d), 0) or 0))
            if rot in (90, 270):
                w, h = h, w
        else:
            from PIL import Image

            with Image.open(path) as im:
                w, h = im.size
        return (w / h) if w and h else None
    except Exception:  # noqa: BLE001
        return None


def is_landscape_enough(path: Path, media_type: str) -> bool:
    a = media_aspect(path, media_type)
    return a is not None and a >= MIN_SOURCE_ASPECT


def video_duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def still_from_video(path: Path, at: float, out: Path) -> Path | None:
    """Khung hình đại diện (cho trang xem cảnh / thumbnail)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1",
                        "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080", str(out)],
                       capture_output=True, text=True)
    return out if r.returncode == 0 and out.exists() else None


def compose(scene_clips: list[Path], audio: Path, subtitles_ass: Path | None, out: Path, work: Path,
            music: Path | None = None, music_db: float = -20.0, sfx: Path | None = None, report: dict | None = None) -> Path:
    """Ghép clip cảnh + giọng đọc (làm đẹp giọng) (+ nhạc nền tự nhún khi có giọng) (+ rãnh hiệu ứng âm thanh) + phụ đề gắn
    cứng, rồi chuẩn hoá độ to cả bản mix về chuẩn YouTube (director/audio.py). report (tuỳ chọn) nhận số đo âm lượng."""
    from .director import audio as dau

    s = get_settings()
    work.mkdir(parents=True, exist_ok=True)
    lst = work / "concat.txt"
    lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in scene_clips), encoding="utf-8")
    vf = ["fps=%d" % s.render_fps, "format=yuv420p"]
    if subtitles_ass and s.render_burn_subtitles:
        vf.append(f"subtitles='{_ff_escape(subtitles_ass)}':fontsdir='{_ff_escape(Path(s.font_path).parent)}'")
    tmp = out.with_suffix(".tmp.mp4")
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(audio)]
    vchain = dau.voice_chain(s)
    if music is not None or sfx is not None or vchain:
        fmt = "aformat=sample_rates=48000:channel_layouts=stereo"
        voice = f"[1:a]{fmt}" + (f",{vchain}" if vchain else "")
        parts = [f"[0:v]{','.join(vf)}[v]", voice + (",asplit=2[voice][key]" if music is not None else "[voice]")]
        mix, k = ["[voice]"], 2
        if music is not None:
            # nhạc nền lặp lại, nhỏ hơn giọng music_db dB, tự "nhún" xuống thêm khi có giọng đọc (sidechain)
            gain = 10 ** (music_db / 20)
            cmd += ["-stream_loop", "-1", "-i", str(music)]
            parts += [f"[{k}:a]{fmt},volume={gain:.4f}[m]", "[m][key]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[duck]"]
            mix.append("[duck]")
            k += 1
        if sfx is not None:  # rãnh hiệu ứng âm thanh (media/sfx.py) đã đặt đúng thời điểm, dài bằng video
            cmd += ["-i", str(sfx)]
            parts.append(f"[{k}:a]{fmt}[fx]")
            mix.append("[fx]")
            k += 1
        if len(mix) > 1:
            parts.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,alimiter=limit=0.89[a]")  # chặn đỉnh -1 dB
        else:
            parts[-1] = parts[-1].replace("[voice]", ",alimiter=limit=0.89[a]")
        cmd += ["-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]"]
    else:
        cmd += ["-map", "0:v:0", "-map", "1:a:0", "-vf", ",".join(vf)]
    _run(cmd + ["-c:v", "libx264", "-preset", s.render_preset, "-crf", "21", "-profile:v", "high", "-pix_fmt", "yuv420p",
                "-r", str(s.render_fps), "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-shortest", "-movflags", "+faststart", str(tmp)])
    target = float(getattr(s, "loudness_target", -14.0) or 0)
    if target < 0:  # chuẩn hoá độ to 2 lượt (EBU R128); lỗi thì giữ bản mix
        res = dau.master(tmp, tmp, target=target)
        if report is not None:
            report["loudness"] = res
    os.replace(tmp, out)
    return out


def _ff_escape(p: Path) -> str:
    """Đường dẫn trong filtergraph FFmpeg: dùng '/', escape ':' (ổ đĩa Windows C:) và dấu nháy."""
    return p.resolve().as_posix().replace(":", "\\:").replace("'", "\\'")


def preview_360p(src: Path, out: Path) -> Path:
    tmp = out.with_suffix(".tmp.mp4")
    _run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vf", "scale=-2:360", "-c:v", "libx264", "-preset", "veryfast",
          "-crf", "28", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(tmp)])
    os.replace(tmp, out)
    return out


def ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
