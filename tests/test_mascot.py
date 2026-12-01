"""Linh vật dẫn chuyện — phần 4 kiểu video giải thích (chủ kênh 01/12/2026)."""
import io
from datetime import timedelta
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from ev_studio.db import SessionLocal
from ev_studio.models import Scene, Story, now
from ev_studio.services.media import mascot as ms


def _settings(**kw):
    from ev_studio.config import get_settings

    return get_settings().model_copy(update=kw)


def test_designs_draw_every_pose_same_canvas(tmp_path):
    for d in ms.DESIGNS:
        sizes = set()
        for p in ms.POSES:
            im = ms.draw(d, p)
            sizes.add(im.size)
            a = np.asarray(im)[..., 3]
            assert a.max() == 255 and a[0, 0] == 0  # có nhân vật, nền trong suốt
        assert sizes == {(ms.CW, ms.CH)}  # mọi tư thế cùng khung → không đổi cỡ giữa các cảnh
        assert Image.open(ms.preview_sheet(tmp_path / f"{d}.jpg", d)).width > 1000


def test_pose_for_and_plan():
    assert ms.pose_for("question", "Liệu pin có bền?") == "think"
    assert ms.pose_for("broll", "Điều bất ngờ là giá lại tăng.") == "surprised"
    assert ms.pose_for("keypoint", "Chi phí sạc thấp") == "point"
    assert ms.pose_for("broll", "Xe chạy êm trong phố.") == "talk"
    kinds = ["title"] + ["broll", "keypoint", "slide_bullets", "broll", "question", "cartoon"] * 10 + ["end_screen"]
    rows, t = [], 0.0
    for i, k in enumerate(kinds):
        rows.append({"idx": i, "kind": k, "text": "Câu thứ %d?" % i if k == "question" else "Câu %d." % i, "start": t, "end": t + 5})
        t += 5
    plan = ms.plan_scenes(rows)
    assert plan and len(plan) <= round(ms.RATIO * len(rows))
    assert all(rows[i]["kind"] in ("broll", "keypoint", "question") for i in plan)
    idx = sorted(plan)
    assert all(b - a >= 4 for a, b in zip(idx, idx[1:])) and 0 not in plan and len(rows) - 1 not in plan
    assert ms.plan_scenes(rows[:5]) == {}
    poses = [plan[i] for i in idx]
    assert all(not (a == b and a in ("talk", "point")) for a, b in zip(poses, poses[1:]))  # tư thế không lặp liền nhau


def test_choice_off_and_custom(tmp_path):
    assert ms.pose_image("talk", _settings(mascot="tat")) is None
    s = _settings(mascot="rieng", media_library_dir=tmp_path)
    assert ms.pose_image("talk", s) is None  # chưa tải ảnh
    d = ms.custom_dir(s)
    d.mkdir(parents=True)
    Image.new("RGBA", (600, 720), (0, 0, 0, 0)).save(d / "neutral.png")
    assert ms.pose_image("think", s) == d / "neutral.png"  # thiếu tư thế → dùng 'neutral'


def test_layer_and_subtitles_shift(tmp_path):
    from ev_studio.services import subtitles

    s = _settings(mascot="pin", artifacts_dir=tmp_path)
    m = ms.layer_for("talk", s)
    assert m["flap"] and Image.open(m["path"]).height == ms.H_ON_SCREEN
    assert m["x"] + Image.open(m["path"]).width == ms.X_RIGHT and m["y"] > 1080 - ms.H_ON_SCREEN
    assert ms.layer_for("think", s)["flap"] is None
    cues = [(0.0, 2.0, "Một"), (2.0, 4.0, "Hai"), (4.0, 6.0, "Ba")]
    ass = subtitles.write_ass(cues, tmp_path / "a.ass", right_busy=[(2.0, 4.0)], margin_r=600).read_text(encoding="utf-8")
    lines = [ln for ln in ass.splitlines() if ln.startswith("Dialogue")]
    assert ",Default,,0,0,0," in lines[0] and ",Default,,60,600,0," in lines[1] and ",Default,,0,0,0," in lines[2]


def test_mascot_clip_renders(tmp_path):
    import subprocess

    from ev_studio.services import renderer

    s = _settings(mascot="phich", artifacts_dir=tmp_path)
    bg_img = tmp_path / "bg.jpg"
    Image.new("RGB", (1920, 1080), (20, 30, 50)).save(bg_img)
    m = ms.layer_for("talk", s)
    from ev_studio.services.media import mascot as mod

    clip = renderer.render_layered_clip({"kind": "graphic", "path": str(bg_img), "motion": "none", "mascot": m}, None, 3.0,
                                        tmp_path / "c.mp4", 30)
    assert abs(renderer.video_duration(clip) - 3.0) < 0.1
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1.5", "-i", str(clip), "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    fr = np.frombuffer(raw, np.uint8).reshape(1080, 1920, 3)
    assert fr[700:1000, 1550:1850].std(axis=(0, 1)).max() > 20  # góc dưới phải có nhân vật
    assert fr[100:400, 100:400].std(axis=(0, 1)).max() < 3  # chỗ khác vẫn là nền
    assert mod is ms


def test_storyboard_places_mascot(seeded, monkeypatch):
    from ev_studio.providers import Providers
    from ev_studio.services import own_essay
    from ev_studio.services.media import mascot as mod
    from ev_studio.workers.jobs import run_pipeline

    monkeypatch.setattr(mod, "get_settings", lambda: _settings(mascot="set"))
    essay = "\n\n".join(f"Đoạn {i}: liệu xe điện cỡ nhỏ có hợp phố đông? Chủ xe sạc ở nhà mỗi tối rất tiện." for i in range(30))
    with SessionLocal() as db:
        sid = own_essay.create(db, essay, title="Xe điện cỡ nhỏ: hợp phố đông?", resume=False)["story_id"]
    try:
        out = run_pipeline(sid, Providers(), stop_at="RENDERING")
        assert out["state"] == "RENDERING", out
        with SessionLocal() as db:
            scenes = list(db.query(Scene).filter(Scene.story_id == sid).order_by(Scene.idx))
            with_m = [sc for sc in scenes if (sc.payload.get("bg") or {}).get("mascot")]
            assert with_m and len(with_m) <= round(ms.RATIO * len(scenes))
            assert all(sc.visual_type in ("broll", "keypoint", "question") for sc in with_m)
            assert all(Path(sc.payload["bg"]["mascot"]["path"]).exists() for sc in with_m)
            assert ms.busy_ranges(scenes)
    finally:
        with SessionLocal() as db:
            db.execute(Story.__table__.update().where(Story.id == sid).values(created_at=now() - timedelta(days=3)))
            db.commit()


def test_upload_custom_mascot_api(seeded, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ev_studio.api.main import app
    from ev_studio.services.media import mascot as mod

    monkeypatch.setattr(mod, "get_settings", lambda: _settings(media_library_dir=tmp_path, mascot="rieng"))
    c = TestClient(app)
    img = Image.new("RGBA", (400, 800), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse([50, 50, 350, 750], fill=(200, 60, 90, 255))
    b = io.BytesIO()
    img.save(b, "PNG")
    r = c.post("/api/mascot/upload/neutral", files={"file": ("m.png", b.getvalue(), "image/png")})
    assert r.status_code == 200, r.text
    saved = Image.open(tmp_path / "mascot" / "neutral.png")
    assert saved.size == (ms.CW, ms.CH)
    flat = io.BytesIO()
    Image.new("RGB", (300, 300), (255, 255, 255)).save(flat, "PNG")
    assert c.post("/api/mascot/upload/talk", files={"file": ("x.png", flat.getvalue(), "image/png")}).status_code == 400
    info = c.get("/api/mascot").json()
    assert info["custom_ready"] and "neutral" in info["custom"] and len(info["designs"]) == 3
    assert c.get(info["designs"][0]["preview"]).status_code == 200
    assert c.delete("/api/mascot/custom/neutral").status_code == 200


def test_comment_scene_plan_and_render(tmp_path):
    from ev_studio.services.media import explainer as ex
    from ev_studio.services.media.motion_text import load_layers

    rows = [{"idx": i, "text": f"Câu {i}.", "start": 6.0 * i, "end": 6.0 * i + 6, "new_par": False} for i in range(100)]
    plan = {i: {"kind": "keypoint" if i % 3 == 1 else "broll"} for i in range(100)}
    out = ex.plan_comments(rows, plan, taken={31, 61}, total=600.0)
    assert 1 <= len(out) <= ex.COMMENT_MAX and all(plan[i]["kind"] == "keypoint" for i in out)
    assert all(abs(i - j) >= 3 for i in out for j in (31, 61)) and all(rows[i]["start"] >= 30 for i in out)
    p = ex.slide_comment(tmp_path / "c.png", "Xe điện cỡ nhỏ không dành cho mọi người", "VỰA TIN 365")
    assert len(load_layers(p)) >= 4
    assert Image.open(ex.spotlight_bg(tmp_path / "s.jpg")).size == (1920, 1080)
    s = _settings(mascot="pin", artifacts_dir=tmp_path)
    big = ms.layer_for("talk", s, height=ms.COMMENT_H, x_right=ms.COMMENT_X)
    assert Image.open(big["path"]).height == ms.COMMENT_H and big["x"] < 1300


def test_thumbnail_sticker(tmp_path):
    from ev_studio.services import thumbnail as th

    s = _settings(mascot="pin", artifacts_dir=tmp_path)
    st = ms.sticker("surprised", 560, s)
    a = np.asarray(st)
    assert st.height > 560 and a[..., 3].max() == 255 and a[0, 0, 3] == 0
    assert (a[..., :3][a[..., 3] == 255] == 255).all(axis=-1).mean() > 0.05  # có viền trắng
    assert ms.sticker("surprised", 560, _settings(mascot="tat")) is None
    bg = tmp_path / "bg.jpg"
    Image.new("RGB", (1280, 720), (20, 30, 50)).save(bg)
    plain = np.asarray(Image.open(th.make_thumbnail(tmp_path / "p.jpg", "", bg, "A", headline="XE NHỎ: MUA HAY ĐỢI?",
                                                    highlight="MUA", ai_label=True)))
    with_m = np.asarray(Image.open(th.make_thumbnail(tmp_path / "m.jpg", "", bg, "A", headline="XE NHỎ: MUA HAY ĐỢI?",
                                                     highlight="MUA", ai_label=True, mascot=st)))
    assert with_m[300:700, 1000:1260].std(axis=(0, 1)).max() > plain[300:700, 1000:1260].std(axis=(0, 1)).max() + 20
    assert with_m[675:700, 20:200].std(axis=(0, 1)).max() > 20  # nhãn "Ảnh minh họa AI" chuyển sang góc trái
