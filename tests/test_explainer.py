"""Video kiểu GIẢI THÍCH: tư liệu xen slide đồ họa phẳng (chủ kênh 01/12/2026, theo video mẫu)."""
import json
from datetime import timedelta
from pathlib import Path

from PIL import Image

from ev_studio.db import SessionLocal
from ev_studio.models import Scene, Story, now
from ev_studio.services.media import explainer as ex

PARAS = [
    "Xe điện cỡ nhỏ đang thay đổi cách người thành phố đi lại mỗi ngày.",
    "Người mua thường cân nhắc ba thứ: giá bán, chi phí sạc và độ bền của pin.",
    "Xe điện tốn ít tiền cho mỗi km, trong khi xe xăng lại đổ đầy bình nhanh hơn nhiều.",
    "Thứ nhất, hãy tạo thói quen sạc đúng cách. Thứ hai, kiểm tra kỹ chính sách bảo hành pin.",
    "Trạm sạc công cộng và ngân hàng cho vay mua xe đều đang mở rộng ở các đô thị lớn.",
]
ESSAY = "\n\n".join(f"{PARAS[i % len(PARAS)]} Đây là đoạn {i} của bài, nói tiếp về trải nghiệm thực tế của chủ xe trong phố."
                    for i in range(30))


def test_icons_are_bundled():
    for name in [*ex.ICONS, *ex.EXTRA_ICONS]:
        assert (ex.ICON_DIR / f"{name}.png").exists(), name
    assert ex.icon_for("Giá thay pin") == "battery" and ex.icon_for("trạm sạc công cộng") == "plug"
    assert ex.icon_for("xe xăng") == "fuel" and ex.icon_for("xe điện") == "car" and ex.icon_for("bầu trời") is None


def test_detectors():
    b = ex.detect_bullets("Người mua thường cân nhắc ba thứ: giá bán, chi phí sạc và độ bền của pin.")
    assert b["type"] == "bullets" and b["items"] == ["Giá bán", "Chi phí sạc", "Độ bền của pin"]
    b2 = ex.detect_bullets("Thứ nhất, hãy tạo thói quen sạc đúng cách. Thứ hai, kiểm tra kỹ chính sách bảo hành pin.")
    assert len(b2["items"]) == 2 and b2["items"][0].startswith("Hãy tạo thói quen")
    c = ex.detect_compare("Xe điện tốn ít tiền cho mỗi km, trong khi xe xăng lại đổ đầy bình nhanh hơn nhiều.")
    assert c["type"] == "compare" and c["right_items"] and c["title"] != c["right_title"]
    i = ex.detect_icons("Trạm sạc công cộng và ngân hàng cho vay mua xe đều đang mở rộng.")
    assert i["type"] == "icons" and i["icons"][:2] == ["plug", "bank"] and len(i["items"]) == len(i["icons"])
    assert ex.detect("Hôm nay trời đẹp.") is None


def test_validate_slide_rejects_invented_numbers_and_bad_types():
    narr = "Doanh số tăng mạnh trong năm nay nhờ giá pin giảm."
    assert ex.validate_slide({"type": "bullets", "items": ["Doanh số tăng 40%", "Giá pin giảm"]}, narr) is None
    ok = ex.validate_slide({"type": "icons", "items": ["Doanh số tăng", "Giá pin giảm"], "icons": ["chart_up", "khong_co"]}, narr)
    assert ok and ok["icons"] == ["chart_up", "battery"]
    assert ex.validate_slide({"type": "video", "items": ["a", "b"]}, narr) is None
    assert ex.validate_slide({"type": "compare", "title": "Xe điện", "items": ["Rẻ"]}, narr) is None


def test_plan_slides_spacing_and_ratio():
    scenes = []
    t = 0.0
    for k in range(40):
        scenes.append({"idx": k, "text": PARAS[k % len(PARAS)], "start": t, "end": t + 6, "new_par": k % 4 == 0})
        t += 6
    out = ex.plan_slides(scenes, {}, t)
    idx = sorted(out)
    assert idx and 0 not in idx and 39 not in idx and all(scenes[i]["start"] >= ex.NO_SLIDE_BEFORE_S for i in idx)
    assert all(b - a >= ex.MIN_GAP for a, b in zip(idx, idx[1:]))  # giữa hai slide có ≥ 2 cảnh tư liệu
    sigs = [ex.signature(out[i]) for i in idx]
    assert len(sigs) == len(set(sigs))  # không lặp cùng một slide
    content = [i for i in idx if out[i]["type"] != "section"]
    assert len(content) <= round(ex.SLIDE_RATIO * 40)
    secs = [i for i in idx if out[i]["type"] == "section"]
    assert secs and all(scenes[i]["new_par"] for i in secs)
    assert {out[i]["type"] for i in content} >= {"bullets", "icons"}
    # slide Claude đề xuất được ưu tiên
    plan = {20: {"slide": {"type": "bullets", "items": ["Giá bán", "Chi phí sạc"]}}}
    assert ex.plan_slides(scenes, plan, t)[20]["source"] == "llm"


def test_slides_render_above_subtitles(tmp_path):
    from ev_studio.services.media.motion_text import load_layers

    made = [
        ex.slide_icons(tmp_path / "i.png", [("plug", "Trạm sạc công cộng"), ("money", "Chi phí"), ("battery", "Giá pin")], "", "VỰA TIN 365"),
        ex.slide_bullets(tmp_path / "b.png", "Ba điều cần biết", ["Giữ giá khi bán lại", "Sạc đúng cách", "Bảo hành pin"], "VỰA TIN 365"),
        ex.slide_compare(tmp_path / "c.png", "Xe điện", ["Chi phí mỗi km thấp"], "Xe xăng", ["Đổ đầy bình nhanh"], "VỰA TIN 365"),
        ex.overlay_section(tmp_path / "s.png", 2, "Vì sao người Việt vẫn ngại mua xe điện", "VỰA TIN 365"),
        ex.slide_stat(tmp_path / "t.png", "38", "%", "Doanh số xe điện", "VnExpress", "up", "VỰA TIN 365"),
    ]
    for p in made:
        items = load_layers(p)
        moving = [ly for ly in items if ly["anim"] != "static"]
        assert max(ly["y"] + Image.open(ly.get("path") or ly["seq"] % 0).height for ly in moving) <= ex.SAFE_BOTTOM, p.name
        layers = load_layers(p)
        assert layers and len(layers) >= 3 and any(ly["anim"] != "static" for ly in layers)
    end = ex.slide_end(tmp_path / "e.png", "Vựa Tin 365", "Ghi công hình ảnh: Pixabay")
    assert len(load_layers(end)) >= 4
    assert Image.open(ex.paper_bg(tmp_path / "p.jpg")).size == (1920, 1080)
    assert Image.open(ex.grid_bg(tmp_path / "g.jpg")).size == (1920, 1080)


def test_shotplan_keeps_valid_llm_slide():
    from ev_studio.services import shotplan

    scenes = [{"idx": 0, "text": "Người mua cân nhắc giá bán và chi phí sạc.", "start": 0, "end": 5}]
    raw = {"shots": [{"idx": 0, "kind": "broll", "query_en": "electric car charging", "overlay_vi": "Giá và chi phí sạc",
                      "slide": {"type": "icons", "items": ["Giá bán", "Chi phí sạc"], "icons": ["money", "plug"]}}]}
    out = shotplan.validate_llm_plan(raw, scenes, {})
    assert out[0]["slide"]["icons"] == ["money", "plug"]
    raw["shots"][0]["slide"] = {"type": "icons", "items": ["Giá bán 500 triệu", "Chi phí"]}
    assert "slide" not in shotplan.validate_llm_plan(raw, scenes, {})[0]


def test_explainer_video_mixes_footage_and_slides(seeded):
    from ev_studio.config import get_settings
    from ev_studio.providers import Providers
    from ev_studio.services import own_essay, renderer
    from ev_studio.services.media import illustration as il
    from ev_studio.workers.jobs import run_pipeline

    with SessionLocal() as db:
        sid = own_essay.create(db, ESSAY, title="Xe điện cỡ nhỏ: hợp phố đông?", style="giai_thich", resume=False)["story_id"]
    try:
        out = run_pipeline(sid, Providers(), stop_at="RENDERING")
        assert out["state"] == "RENDERING", out
        with SessionLocal() as db:
            assert il.style_for(db.get(Story, sid)) == "giai_thich"
            scenes = list(db.query(Scene).filter(Scene.story_id == sid).order_by(Scene.idx))
            types = [sc.visual_type for sc in scenes]
            assert "slide_section" in types and types[-1] == "end_screen", types
            content = [t for t in types if t in ("slide_bullets", "slide_compare", "slide_icons")]
            assert content and len(content) <= round(0.25 * len(scenes)) + 1
            slide_idx = [sc.idx for sc in scenes if sc.visual_type.startswith("slide_")]
            assert all(b - a >= ex.MIN_GAP for a, b in zip(slide_idx, slide_idx[1:]))
            sec = next(sc for sc in scenes if sc.visual_type == "slide_section")
            assert sec.payload["bg"]["dim"] > 0.5 and sec.payload["bg"]["kind"] != "graphic" or sec.payload["bg"].get("motion") != "none"
            sl = next(sc for sc in scenes if sc.visual_type in ("slide_bullets", "slide_compare", "slide_icons"))
            assert sl.payload["bg"]["motion"] == "none" and Path(sl.payload["bg"]["path"]).exists()
            rep = json.loads(next((get_settings().artifacts_dir / sid).glob("scenes_v*/visual_report.json")).read_text("utf-8"))
            assert rep["score"] > 0
        clip = renderer.render_layered_clip(sl.payload["bg"], Path(sl.payload["overlay"]), 3.0,
                                            Path(sl.payload["overlay"]).with_name("slide_test.mp4"), 30)
        assert renderer.video_duration(clip) > 2.5
    finally:
        with SessionLocal() as db:
            db.execute(Story.__table__.update().where(Story.id == sid).values(created_at=now() - timedelta(days=3)))
            db.commit()
