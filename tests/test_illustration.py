"""Video kiểu hoạt hình vẽ tay (chủ kênh 01/12/2026)."""
import io
import json
from datetime import timedelta
from pathlib import Path

from PIL import Image, ImageDraw

from ev_studio.db import SessionLocal
from ev_studio.models import Scene, Story, now
from ev_studio.services.media import ai_images
from ev_studio.services.media import illustration as il

ESSAY = "\n\n".join([f"Đoạn {i}: xe điện cỡ nhỏ chạy trong phố đông, chủ xe sạc ở nhà và đi làm mỗi ngày rất tiện."
                     for i in range(30)])


class FakeGen:
    calls = 0

    def generate(self, prompt: str, seed: int) -> bytes:
        FakeGen.calls += 1
        img = Image.new("RGB", (1344, 768), ((seed * 37) % 255, (seed * 91) % 255, 200))
        ImageDraw.Draw(img).ellipse([300, 200, 900, 600], outline=(20, 20, 20), width=12)
        b = io.BytesIO()
        img.save(b, "JPEG")
        return b.getvalue()


def test_style_helpers(tmp_path):
    assert il.group_scenes(list(range(10)), 3) == {0: 0, 1: 0, 2: 0, 3: 0, 4: 1, 5: 1, 6: 1, 7: 2, 8: 2, 9: 2}
    p = il.scene_prompt("Photorealistic VinFast VF 8 at 2025 Hanoi street, cinematic")
    assert "vinfast" not in p.lower() and "8" not in p and "photorealistic" not in p.lower() and "hand-drawn" in p
    img = tmp_path / "c.jpg"
    Image.new("RGB", (1920, 1080), (90, 160, 220)).save(img)
    sk = il.sketch(img, tmp_path / "s.jpg")
    assert Image.open(sk).size == (1920, 1080) and Image.open(il.paper(tmp_path / "p.jpg")).size == (1920, 1080)
    assert il.framing(img, 0, tmp_path / "f0.jpg") == img and Image.open(il.framing(img, 3, tmp_path / "f3.jpg")).size == (1920, 1080)


def test_hand_drawn_video_uses_ai_illustrations_with_draw_on_effect(seeded, monkeypatch):
    from ev_studio.config import get_settings
    from ev_studio.providers import Providers
    from ev_studio.services import own_essay
    from ev_studio.workers import jobs
    from ev_studio.workers.jobs import run_pipeline

    monkeypatch.setattr(ai_images, "providers_in_order", lambda s: ["fake"])
    monkeypatch.setattr(ai_images, "generator_for", lambda s, p: FakeGen())
    monkeypatch.setattr(jobs, "get_settings", lambda: get_settings().model_copy(update={"illustration_images_per_video": 8}))
    with SessionLocal() as db:
        res = own_essay.create(db, ESSAY, title="Xe điện cỡ nhỏ: hợp phố đông?", style="hoat_hinh", resume=False)
        sid = res["story_id"]
    try:
        out = run_pipeline(sid, Providers(), stop_at="RENDERING")
        assert out["state"] == "RENDERING", out
        with SessionLocal() as db:
            st = db.get(Story, sid)
            assert il.style_for(st) == "hoat_hinh"
            doc = json.loads(next((get_settings().artifacts_dir / sid).glob("shotplan_v*.json")).read_text(encoding="utf-8"))
            assert doc["illustration"]["images"] == 8 and FakeGen.calls >= 8
            scenes = list(db.query(Scene).filter(Scene.story_id == sid).order_by(Scene.idx))
            bgs = [sc.payload["bg"] for sc in scenes if sc.visual_type not in ("formula", "timeline", "pros_cons", "credits")]
            drawn = [b for b in bgs if b["kind"] == "drawn"]
            assert len(drawn) == 8 and all(Path(b["sketch"]).exists() and Path(b["paper"]).exists() for b in drawn)
            assert all(b["kind"] in ("drawn", "image") for b in bgs)  # không dùng video tư liệu
            assert len({b["path"] for b in bgs if b["kind"] == "image"}) >= 8  # cảnh sau cắt cận vùng khác
            first = next(sc for sc in scenes if sc.payload["bg"]["kind"] == "drawn")
        from ev_studio.services import renderer

        clip = renderer.render_layered_clip(first.payload["bg"], Path(first.payload["overlay"]) if first.payload.get("overlay") else None,
                                            min(4.0, first.end_seconds - first.start_seconds), Path(first.payload["bg"]["sketch"]).with_name("t.mp4"), 30)
        assert renderer.video_duration(clip) > 2.5
    finally:
        with SessionLocal() as db:
            db.execute(Story.__table__.update().where(Story.id == sid).values(created_at=now() - timedelta(days=3)))
            db.commit()


def test_no_ai_provider_falls_back_to_stock(seeded, monkeypatch):
    from ev_studio.config import get_settings
    from ev_studio.workers.jobs import _illustrate

    monkeypatch.setattr(ai_images, "providers_in_order", lambda s: [])
    with SessionLocal() as db:
        r = _illustrate(db, type("S", (), {"id": "x"})(), get_settings(), [{"idx": 0, "query_en": "car"}], None, {})
    assert not r.get("scene_group") and "tư liệu" in r["notes"][0]
