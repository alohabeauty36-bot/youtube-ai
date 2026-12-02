"""Bộ công cụ Đạo diễn dựng phim (services/director): khoảnh khắc đẹp nhất, màu, âm thanh, nhịp cắt, ngữ pháp cảnh quay,
phụ đề từng từ, timeline OTIO."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from ev_studio.services import renderer, storyboard, subtitles
from ev_studio.services.director import align, audio, footage, grade, grammar, rhythm, semantic, timeline


def _clip(path: Path, spec: str, dur: float):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"{spec}{':' if '=' in spec else '='}d={dur}:s=640x360:r=30",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)


def _concat(out: Path, parts: list[Path]):
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)], check=True)


# ------------------------------------------------------------------ chọn khoảnh khắc đẹp nhất

def test_best_window_avoids_black_fade_and_inner_cut(tmp_path):
    black, a, b = tmp_path / "k.mp4", tmp_path / "a.mp4", tmp_path / "b.mp4"
    _clip(black, "color=c=black", 2)
    _clip(a, "testsrc2", 4)  # cảnh quay 1 (nét, có chuyển động)
    _clip(b, "smptehdbars", 4)  # cảnh quay 2 — khác hẳn → có vết cắt ở giây 6
    src = tmp_path / "stock.mp4"
    _concat(src, [black, a, b])
    an = footage.analyze(src, tmp_path / "cache")
    assert an and abs(an["duration"] - 10) < 0.3
    assert any(5.6 <= c <= 6.4 for c in an["cuts"]), an["cuts"]  # PySceneDetect thấy vết cắt bên trong clip
    off, _ = footage.best_window(an, 3.0)
    assert off >= 1.9, "không lấy đoạn đen đầu clip"
    assert off + 3.0 <= 6.05 or off >= 5.95, "không cắt ngang vết cắt của clip gốc"
    # dùng lại clip: lấy đoạn khác, không chồng quá 30% lên đoạn đã dùng
    off2, _ = footage.best_window(an, 3.0, used=[(off, off + 3.0)])
    assert max(0.0, min(off + 3, off2 + 3) - max(off, off2)) <= 0.9 + 1e-6
    st = footage.window_stats(an, off, 3.0)
    assert 0 < st["luma"] < 1 and st["sat"] >= 0
    assert footage.analyze(src, tmp_path / "cache") == an  # lần 2 đọc lưu đệm


def test_semantic_scores_shift_the_window():
    a = {"fps": 8.0, "n": 80, "duration": 10.0, "cuts": [], "sharp": [0.5] * 80, "luma": [0.45] * 80,
         "contrast": [0.2] * 80, "sat": [0.3] * 80, "motion": [0.02] * 80}
    plain = footage.best_window(a, 2.0)
    sem = [0.12] * 10
    sem[7] = sem[8] = 0.34  # giây 7–8 khớp lời đọc nhất
    off, _ = footage.best_window(a, 2.0, sem=sem)
    assert plain is not None and 6.0 <= off <= 8.0


# ------------------------------------------------------------------ màu

def test_lut_identity_and_look(tmp_path):
    ident = grade.make_lut("dien_anh", 0.0, tmp_path / "id.cube")
    rows = [ln for ln in ident.read_text().splitlines() if ln and ln[0].isdigit()]
    assert len(rows) == grade.SIZE ** 3
    vals = np.array([[float(x) for x in r.split()] for r in rows]).reshape(grade.SIZE, grade.SIZE, grade.SIZE, 3)
    ax = np.linspace(0, 1, grade.SIZE)
    assert np.allclose(vals[0, 0, :, 0], ax, atol=1e-4)  # R chạy nhanh nhất
    teal = grade.transform(np.array([[0.15, 0.15, 0.15], [0.85, 0.85, 0.85]]), "dien_anh")
    assert teal[0, 2] > teal[0, 0] and teal[1, 0] > teal[1, 2]  # bóng đổ xanh, vùng sáng cam
    assert "brightness=0.070" in grade.unify({"luma": 0.2, "contrast": 0.2, "sat": 0.35})  # clip tối được nâng (có giới hạn)


def test_render_with_look_changes_colour(tmp_path, db_ready):
    src = tmp_path / "s.mp4"
    _clip(src, "color=c=gray", 2)
    lut = grade.make_lut("am_ap", 1.0, tmp_path / "warm.cube")
    look = grade.chain({"luma": 0.5, "contrast": 0.2, "sat": 0.3}, lut, vignette=True, grain=False, esc=renderer._ff_escape)
    out = renderer.render_layered_clip({"kind": "video", "path": str(src), "motion": "push"}, None, 1.5, tmp_path / "o.mp4", 30,
                                       look=look)
    px = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1", "-i", str(out), "-vf", "crop=8:8:956:536,scale=1:1", "-frames:v", "1",
                         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    r, g, b = px[0], px[1], px[2]
    assert r > b + 6, (r, g, b)  # tông ấm
    assert round(renderer.video_duration(out), 1) == 1.5


# ------------------------------------------------------------------ âm thanh

def test_master_hits_youtube_loudness(tmp_path):
    src = tmp_path / "q.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=6:r=30", "-f", "lavfi",
                    "-i", "sine=frequency=330:duration=6:sample_rate=48000", "-af", "volume=0.05", "-shortest",
                    "-c:v", "libx264", "-c:a", "aac", str(src)], check=True)
    before = audio.measure(src)
    res = audio.master(src, tmp_path / "m.mp4")
    assert res["ok"] and before["input_i"] < -25
    assert abs(res["after"]["input_i"] + 14) <= 1.0 and res["after"]["input_tp"] <= -1.0


# ------------------------------------------------------------------ nhịp cắt

def test_numpy_beat_tracker_finds_tempo():
    sr = rhythm.SR
    y = np.zeros(sr * 12, np.float32)
    for k in range(24):  # tiếng gõ mỗi 0,5 giây = 120 BPM
        i = int((0.25 + k * 0.5) * sr)
        y[i:i + 400] += np.hanning(400).astype(np.float32) * np.sin(np.arange(400) * 0.9).astype(np.float32)
    bt = rhythm.numpy_beats(y)
    gaps = np.diff(bt)
    assert len(bt) >= 18 and abs(float(np.median(gaps)) - 0.5) < 0.03


def _scenes(bounds, keys):
    return [storyboard.SceneSpec(i, a, b, k, "x") for i, ((a, b), k) in enumerate(zip(bounds, keys))]


def test_refine_cuts_prelap_and_beat_and_limits():
    o = 60.0  # sau 45 giây mở đầu (vùng mở đầu cảnh ≤ 5 giây)
    segs = [{"segment_key": "s1", "start": o, "end": o + 5.0}, {"segment_key": "s2", "start": o + 5.6, "end": o + 11.0},
            {"segment_key": "s3", "start": o + 11.1, "end": o + 16.0}]
    bounds = [(o, o + 5.6), (o + 5.6, o + 11.1), (o + 11.1, o + 16.0)]
    sc = _scenes(bounds, [["s1"], ["s2"], ["s3"]])
    st = rhythm.refine_cuts(sc, segs, storyboard._limits)
    assert abs(sc[0].end - (o + 5.48)) < 1e-6 and sc[1].start == sc[0].end  # cắt trước câu 0,12 s
    assert sc[1].end == o + 11.1  # khoảng lặng quá ngắn (0,1 s) → giữ nguyên
    assert st["prelap"] == 1
    sc = _scenes(bounds, [["s1"], ["s2"], ["s3"]])
    st = rhythm.refine_cuts(sc, segs, storyboard._limits, beat_times=np.array([o + 5.2, o + 5.7]))
    assert sc[0].end == o + 5.2 and st["on_beat"] == 1  # phách trong khoảng lặng, gần điểm muốn cắt nhất
    sc = _scenes([(o, o + 3.05), (o + 3.05, o + 8.0)], [["a"], ["b"]])
    rhythm.refine_cuts(sc, [{"segment_key": "a", "start": o, "end": o + 2.6}, {"segment_key": "b", "start": o + 3.05, "end": o + 8}],
                       storyboard._limits)
    assert sc[0].end == o + 3.05  # dời sẽ làm cảnh < 3 giây → không dời
    # vùng mở đầu: không kéo dài cảnh sau quá 5 giây
    sc = _scenes([(0, 4.0), (4.0, 8.9)], [["a"], ["b"]])
    rhythm.refine_cuts(sc, [{"segment_key": "a", "start": 0, "end": 3.0}, {"segment_key": "b", "start": 4.0, "end": 8.9}],
                       storyboard._limits)
    assert sc[0].end == 4.0
    assert rhythm.timeline_beats([0.5, 1.0], 1.2, 3.0).tolist()[:4] == [0.5, 1.0, 1.7, 2.2]


# ------------------------------------------------------------------ ngữ pháp cảnh quay

def test_shot_sizes_and_camera_moves():
    assert grammar.shot_of("aerial view of highway") == "aerial"
    assert grammar.shot_of("hand plugging ev charger") == "detail"
    assert grammar.shot_of("car dealership showroom") == "wide"
    assert grammar.shot_of("woman driving car smiling") == "medium"
    assert grammar.shot_of("anything", "close") == "close"
    rows = [{"kind": "image", "shot": s, "section_start": i == 3} for i, s in
            enumerate(["wide", "wide", "close", "wide", "medium", "medium", "aerial"])]
    rows.insert(2, {"kind": "video", "static": True})
    rows.insert(3, {"kind": "video", "static": False})
    moves = grammar.plan_moves(rows)
    assert moves[2] == "push" and moves[3] == "none"
    real = [m for m in moves if m not in ("none", "push")]
    assert all(grammar.OPPOSITE.get(a) != b for a, b in zip(real, real[1:])), moves
    assert moves[0] == moves[1] and moves[0].startswith("pan")  # cùng đoạn: cùng hướng lia
    assert moves[4] == "zoom_in"  # cảnh cận: đẩy máy vào


# ------------------------------------------------------------------ phụ đề từng từ

def test_word_timed_karaoke():
    seg = {"text": "Trạm sạc quá tải vào giờ cao điểm buổi tối", "start": 1.0, "end": 5.0}
    words = [[(1.2, 1.5), (1.5, 1.7), (1.7, 2.6), (2.6, 2.9), (3.0, 3.2), (3.2, 3.4), (3.4, 3.6), (3.6, 4.0), (4.0, 4.3),
              (4.3, 4.8)]]
    cues = subtitles.build_cues([seg], words)
    assert len(cues) == 1 and cues[0][3]["durs"][2] == pytest.approx(0.9)
    k = subtitles.karaoke_text(cues[0][2], cues[0][1] - cues[0][0], cues[0][3])
    assert k.startswith("{\\k20}") and "{\\kf90}quá" in k  # chờ 0,2 s rồi mới sáng; "quá" kéo dài 0,9 s
    assert subtitles.build_cues([seg]) and len(subtitles.build_cues([seg])[0]) == 3  # không có mốc từ: như cũ


def test_map_words_tolerates_mismatch():
    segs = [{"text": "Xe điện, rẻ hơn!", "start": 0.0, "end": 2.0}, {"text": "Đúng không?", "start": 2.2, "end": 3.0}]
    aligned = [("Xe", 0.0, 0.3), ("điện", 0.3, 0.7), ("rẻ", 0.8, 1.1), ("hơn", 1.1, 1.6), ("đúng", 2.2, 2.5), ("không", 2.5, 2.9)]
    w = align.map_words(segs, aligned)
    assert [len(x) for x in w] == [4, 2] and w[0][2] == (0.8, 1.1) and w[1][0][0] == 2.2
    assert align.map_words(segs, [("hoàn", 0, 1), ("toàn", 1, 2)]) is None  # lệch nhiều → dùng cách cũ


def test_word_align_falls_back_without_library(tmp_path, monkeypatch):
    monkeypatch.setattr(align, "available", lambda: False)
    (tmp_path / "n.wav").write_bytes(b"")
    w, note = align.word_times(tmp_path / "n.wav", [{"text": "a", "start": 0, "end": 1}])
    assert w is None and "with-director-ai" in note


# ------------------------------------------------------------------ hình khớp nghĩa

def test_pick_background_prefers_semantic_match():
    assets = [{"id": "a", "media_type": "video", "tags": "car"}, {"id": "b", "media_type": "video", "tags": "car"}]
    by_q = {"car on road": ["a", "b"]}
    pick = storyboard.pick_background(5, "car on road", assets, by_q, {}, {}, score=lambda a: {"a": 0.18, "b": 0.31}[a["id"]])
    assert pick["id"] == "b"
    pick = storyboard.pick_background(5, "car on road", assets, by_q, {}, {})
    assert pick["id"] == "a"  # không có điểm CLIP: như cũ


def test_semantic_matcher_reports_why_not(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(semantic, "available", lambda: False)
    m, why = semantic.matcher(SimpleNamespace(semantic_match="auto"), tmp_path)
    assert m is None and "with-director-ai" in why
    m, why = semantic.matcher(SimpleNamespace(semantic_match="tat"), tmp_path)
    assert m is None and "Tắt" in why


# ------------------------------------------------------------------ timeline cho DaVinci Resolve

def test_otio_timeline_roundtrip(tmp_path):
    otio = pytest.importorskip("opentimelineio")  # bộ ghi JSON của app phải đọc được bằng thư viện OTIO chuẩn

    clip = tmp_path / "broll.mp4"
    _clip(clip, "testsrc2", 6)
    ov = tmp_path / "ov.png"
    ov.write_bytes(b"png")
    out = timeline.export(tmp_path / "t.otio", title="Thử", fps=30, total=7.0,
                          scenes=[{"idx": 0, "start": 0, "end": 3.5, "bg": {"kind": "video", "path": str(clip), "offset": 2.0},
                                   "overlay": str(ov), "clip": None},
                                  {"idx": 1, "start": 3.5, "end": 7.0, "bg": None, "overlay": None, "clip": None}],
                          narration=tmp_path / "n.wav", music=tmp_path / "m.mp3", music_len=3.0, markers=[(0.0, "Mở đầu")])
    tl = otio.adapters.read_from_file(str(out))
    names = [t.name for t in tl.tracks]
    assert names[:3] == ["V1 Tư liệu gốc", "V2 Chữ & đồ họa", "V3 Cảnh app đã dựng"] and "A1 Giọng đọc" in names
    v1 = tl.tracks[0]
    c0 = v1[0]
    assert c0.source_range.start_time.to_seconds() == 2.0 and c0.media_reference.target_url.startswith("file://")
    assert isinstance(v1[1], otio.schema.Gap)
    assert abs(tl.duration().to_seconds() - 7.0) < 0.05
    music = next(t for t in tl.tracks if t.name == "A2 Nhạc nền")
    assert len(music) == 3  # nhạc 3 s lặp lại cho đủ 7 s
    assert v1.markers[0].name == "Mở đầu"


def test_director_connection_test(db_ready):
    from ev_studio.config import get_settings
    from ev_studio.services.connection_tests import TESTS

    res = TESTS["director"](get_settings())
    assert res["ok"], res["message"]
    assert "PySceneDetect" in res["message"] and json.dumps(res["tools"])
