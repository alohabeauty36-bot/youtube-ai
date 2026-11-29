"""Thumbnail theo prompt mẫu của chủ kênh: Phòng Đạo diễn viết brief, AI vẽ nền, chữ lớn tô màu, 1280×720 < 2MB."""
from pathlib import Path

import pytest
from PIL import Image

from ev_studio.services import thumbnail as th

TITLE = "Sạc miễn phí đến 2027: người mua xe điện được lợi thật hay có bẫy?"


def test_fill_template_keeps_unknown_placeholders():
    out = th.fill_template("Ảnh về {topic}, phong cách {mood}, cảnh {scene_en}", topic="trạm sạc", scene_en="charging station")
    assert out == "Ảnh về trạm sạc, phong cách {mood}, cảnh charging station"
    assert th.fill_template("ngoặc lạ { không đóng", topic="x") == "ngoặc lạ { không đóng"


def test_validate_brief_rules():
    ok = th.validate_brief({"image_prompt_en": "A dramatic night scene of an electric car at a glowing charging station, "
                                               "subject on the right, dark empty left side, cinematic lighting",
                            "headline": "sạc miễn phí có bẫy?", "highlight": "bẫy"}, TITLE)
    assert ok["headline"] == "SẠC MIỄN PHÍ CÓ BẪY?" and ok["highlight"] == "BẪY"
    with pytest.raises(ValueError):  # prompt ảnh phải tiếng Anh
        th.validate_brief({"image_prompt_en": "Ảnh xe điện " * 10, "headline": "A B", "highlight": "A"}, TITLE)
    with pytest.raises(ValueError):  # không bịa con số không có trong tiêu đề
        th.validate_brief({"image_prompt_en": "word " * 20, "headline": "GIẢM 50%", "highlight": "GIẢM"}, TITLE)
    fixed = th.validate_brief({"image_prompt_en": "word " * 20, "headline": "ĐẾN 2027 CÓ BẪY", "highlight": "không có"}, TITLE)
    assert fixed["highlight"] in fixed["headline"]


def test_make_brief_uses_director_then_falls_back():
    class Brain:
        def ask(self, task):
            assert task.department == "dao_dien" and "prompt_mau_cua_chu_kenh" in task.user and "neon" in task.user
            return task.validate({"image_prompt_en": "Electric car racing on a rainy neon night road, subject on the right, "
                                                     "dark empty left half, cinematic contrast, vivid colors",
                                  "headline": "ĐỪNG VỘI MUA", "highlight": "VỘI"}), {}

    b = th.make_brief(title=TITLE, brain=Brain(), template="Xe điện trên đường đêm mưa, đèn neon, chủ đề: {topic}")
    assert b["source"] == "dao_dien" and b["headline"] == "ĐỪNG VỘI MUA"

    class Broken:
        def ask(self, task):
            raise RuntimeError("hết ngân sách")

    f = th.make_brief(title=TITLE, brain=Broken(), template="Xe điện đêm mưa {topic}", scene_en="ev at night")
    assert f["source"] == "template" and f["image_prompt_en"].isascii()  # prompt tiếng Việt + không có Claude → prompt mặc định
    e = th.make_brief(title=TITLE, template="Neon night shot of {scene_en}, moody", scene_en="an electric SUV")
    assert e["image_prompt_en"] == "Neon night shot of an electric SUV, moody"
    assert "VinFast" not in th.clean_image_prompt("VinFast VF 8 at night") and "No text" in th.clean_image_prompt("x")


@pytest.mark.parametrize("variant,bg", [("A", True), ("B", True), ("A", False)])
def test_thumbnail_size_and_format(tmp_path, variant, bg):
    photo = None
    if bg:
        photo = tmp_path / "bg.jpg"
        Image.new("RGB", (1920, 1080), (40, 90, 160)).save(photo)
    out = th.make_thumbnail(tmp_path / f"t_{variant}.jpg", TITLE, photo, variant, headline="AI THẮNG CUỘC ĐUA TRẠM SẠC?",
                            highlight="THẮNG", brand="Vựa Tin 365", ai_label=bg)
    with Image.open(out) as im:
        assert im.size == (1280, 720) and im.format == "JPEG"
    assert out.stat().st_size < 2 * 1024 * 1024


def test_highlight_word_is_colored(tmp_path):
    out = th.make_thumbnail(tmp_path / "c.jpg", "x", None, "A", headline="HONDA ĐỔI CHIẾN LƯỢC?", highlight="CHIẾN LƯỢC")
    im = Image.open(out).convert("RGB")
    yellow = sum(1 for y in range(380, 520, 2) for x in range(40, 820, 2)
                 if (lambda p: p[0] > 200 and p[1] > 170 and p[2] < 80)(im.getpixel((x, y))))
    assert yellow > 1000


def test_preview_endpoint_demo(seeded):
    from fastapi.testclient import TestClient

    from ev_studio.api.main import app

    with TestClient(app) as c:
        r = c.post("/api/thumbnail/preview", json={"title": TITLE})
        assert r.status_code == 200, r.text
        d = r.json()
        assert len(d["images"]) == 2 and d["brief"]["headline"]
        img = c.get(d["images"][0])
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
        assert c.get("/api/thumbnail/preview-image?v=A&t=sai").status_code == 403
        cfg = c.get("/api/config").json()
        assert "thumbnail" in cfg["groups"] and any(f["key"] == "thumbnail_prompt" and f["kind"] == "textarea" for f in cfg["fields"])


def test_fallback_headline_never_ends_on_connector():
    assert th.thumb_text(TITLE) == "SẠC MIỄN PHÍ ĐẾN 2027"
    assert th.fallback_highlight("SẠC MIỄN PHÍ ĐẾN 2027") == "2027"
    assert th.thumb_text("Người Việt tăng mua xe hai bánh, sản phẩm mới liên tục đến Việt Nam") == "NGƯỜI VIỆT TĂNG MUA XE"
    assert not th.thumb_text("Giá xe điện giảm mạnh vì cuộc đua của các hãng").split()[-1] in ("CỦA", "VÌ")
