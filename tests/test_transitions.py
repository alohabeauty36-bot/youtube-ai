"""Chuyển cảnh lóe sáng (light leak) — phần 2 kiểu video giải thích (chủ kênh 01/12/2026)."""
from pathlib import Path

import numpy as np
from PIL import Image

from ev_studio.services.media import transitions as tr


def test_modes(monkeypatch):
    from ev_studio.config import get_settings

    s = get_settings()
    assert tr.enabled_for("giai_thich", s.model_copy(update={"light_leaks": "auto"}))
    assert not tr.enabled_for("stock", s.model_copy(update={"light_leaks": "auto"}))
    assert tr.enabled_for("stock", s.model_copy(update={"light_leaks": "bat"}))
    assert not tr.enabled_for("giai_thich", s.model_copy(update={"light_leaks": "tat"}))


def test_plan_cuts_rules():
    kinds = ["title"] + ["broll"] * 8 + ["slide_section", "broll", "broll", "slide_bullets", "broll", "broll", "end_screen"]
    durs = [5.0] * len(kinds)
    cuts = tr.plan_cuts(kinds, durs, "story-x")
    assert 1 in cuts and 9 in cuts and 15 in cuts  # sau mở đầu, vào thẻ chia đoạn, vào màn kết
    assert 10 not in cuts  # ra khỏi thẻ chia đoạn liền sau lần lóe trước → bỏ (không 2 cắt liền nhau)
    assert all(i - 1 not in cuts for i in cuts)
    assert all(v in range(tr.VARIANTS) for v in cuts.values())
    assert tr.plan_cuts(kinds, [1.0] * len(kinds), "x") == {}  # cảnh quá ngắn: không lóe
    # cắt thường: khoảng 1/5
    many = tr.plan_cuts(["broll"] * 400, [5.0] * 400, "y")
    assert 0.1 < len(many) / 400 < 0.3


def test_leaks_continue_across_cut(tmp_path):
    cuts = {3: 1}
    durs = [5.0, 5.0, 5.0, 5.0, 5.0]
    a, b = tr.leaks_for(2, cuts, durs, tmp_path), tr.leaks_for(3, cuts, durs, tmp_path)
    assert set(a) == {"out"} and set(b) == {"in"} and tr.leaks_for(0, cuts, durs, tmp_path) == {}
    assert a["out"]["path"] == b["in"]["path"]
    assert b["in"]["x0"] == a["out"]["x0"] + tr.SPEED * a["out"]["d"]  # vệt sáng chạy tiếp từ chỗ cảnh trước dừng
    img = Image.open(a["out"]["path"])
    assert img.size == (tr.LW, tr.LH) and img.mode == "RGBA"
    al = np.asarray(img)[..., 3]
    assert al.max() < 255 and al.min() > 0  # trong suốt một phần, phủ nhẹ cả khung


def test_leak_brightens_the_cut(tmp_path):
    import subprocess

    from ev_studio.services import renderer

    bg = tmp_path / "bg.jpg"
    Image.new("RGB", (1920, 1080), (30, 40, 60)).save(bg)
    b = {"kind": "graphic", "path": str(bg), "motion": "none"}
    cuts, durs = {1: 0}, [3.0, 3.0]
    plain = renderer.render_layered_clip(b, None, 3.0, tmp_path / "p.mp4", 30)
    lit = renderer.render_layered_clip(b, None, 3.0, tmp_path / "l.mp4", 30, leaks=tr.leaks_for(0, cuts, durs, tmp_path))
    assert abs(renderer.video_duration(lit) - 3.0) < 0.1  # không đổi độ dài cảnh

    def lum(p, t):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(p), "-frames:v", "1", "-vf", "scale=64:36",
                              "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
        return np.frombuffer(raw, np.uint8).mean()

    assert lum(lit, 2.95) > lum(plain, 2.95) + 25  # sát điểm cắt: sáng rõ
    assert abs(lum(lit, 1.0) - lum(plain, 1.0)) < 3  # giữa cảnh: không đổi
