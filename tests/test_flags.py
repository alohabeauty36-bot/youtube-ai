"""Cảnh cờ bay khi lời đọc chuyển sang một quốc gia (kiểu video giải thích)."""
from datetime import timedelta
from pathlib import Path

from ev_studio.db import SessionLocal
from ev_studio.models import Scene, Story, now
from ev_studio.services.media import flags as fl


def test_country_detection_avoids_common_words():
    assert fl.countries_in("Xe Mỹ và xe Trung Quốc cạnh tranh ở châu Âu.") == ["us", "cn", "eu"]
    assert fl.countries_in("Anh ấy có ý tưởng hay, mỹ thuật đẹp, nhật ký dày.") == []
    assert fl.countries_in("Ở nước Anh và nước Ý, xe điện tăng mạnh.") == ["gb", "it"]
    assert "tw" not in fl.COUNTRIES  # tránh chủ đề chính trị
    for c in fl.COUNTRIES:
        assert fl.flag_image(c) is not None, c


def test_plan_flags_first_mention_spacing():
    texts = ["Mở đầu.", "Câu chuyện chung.", "Ở Trung Quốc, xe điện rẻ.", "Tiếp tục.", "Trung Quốc lại nhắc.", "Còn ở Mỹ thì sao?",
             "Ý khác.", "Ở Đức, Volkswagen.", "Nhật Bản chậm hơn.", "Châu Âu siết luật.", "Kết."]
    rows = [{"idx": i, "text": t, "start": 20.0 + 5 * i, "end": 25.0 + 5 * i, "new_par": True} for i, t in enumerate(texts)]
    out = fl.plan_flags(rows, taken={7})
    assert out[2] == "cn" and "cn" not in [out.get(4)]  # mỗi nước một lần
    assert 7 not in out and 8 not in out and 6 not in out  # không trùng / liền cảnh đã dùng
    assert 0 not in out and 10 not in out
    idx = sorted(out)
    assert all(b - a >= 2 for a, b in zip(idx, idx[1:]))


def test_flag_loop_renders(tmp_path):
    from ev_studio.services import renderer

    p = fl.flag_loop("vn", tmp_path, fps=12)
    assert p and abs(renderer.video_duration(p) - fl.LOOP_S) < 0.2
    assert fl.flag_loop("vn", tmp_path, fps=12) == p  # dùng lại bản đệm
    assert fl.flag_loop("zz", tmp_path) is None


def test_explainer_video_has_flags_and_mascot_on_end_screen(seeded, monkeypatch):
    from ev_studio.config import get_settings
    from ev_studio.providers import Providers
    from ev_studio.services import own_essay
    from ev_studio.services.media import mascot as ms
    from ev_studio.workers.jobs import run_pipeline

    monkeypatch.setattr(ms, "get_settings", lambda: get_settings().model_copy(update={"mascot": "pin"}))
    parts = ["Ở Trung Quốc, xe điện cỡ nhỏ bán rất chạy.", "Người mua trong phố thích xe gọn, dễ đỗ.",
             "Còn ở châu Âu, luật khí thải siết chặt hơn.", "Chi phí sạc tại nhà thấp hơn đổ xăng.",
             "Thị trường Mỹ lại chuộng xe lớn.", "Nhật Bản đi chậm nhưng chắc."]
    essay = "\n\n".join(f"{parts[i % len(parts)]} Đây là đoạn {i}, nói thêm về trải nghiệm thực tế." for i in range(30))
    with SessionLocal() as db:
        sid = own_essay.create(db, essay, title="Xe điện cỡ nhỏ trên thế giới", style="giai_thich", resume=False)["story_id"]
    try:
        out = run_pipeline(sid, Providers(), stop_at="RENDERING")
        assert out["state"] == "RENDERING", out
        with SessionLocal() as db:
            scenes = list(db.query(Scene).filter(Scene.story_id == sid).order_by(Scene.idx))
            flags = [sc for sc in scenes if sc.visual_type == "flag"]
            assert flags and len({sc.payload["country"] for sc in flags}) == len(flags)
            assert all(sc.payload["bg"]["kind"] == "video" and Path(sc.payload["bg"]["path"]).exists() for sc in flags)
            assert scenes[-1].visual_type == "end_screen" and scenes[-1].payload["bg"].get("mascot")
            from fastapi.testclient import TestClient

            from ev_studio.api.main import app

            plan = TestClient(app).get(f"/api/stories/{sid}").json()["plan"]  # thẻ "Kế hoạch hình ảnh"
            assert plan["style"] == "giai_thich" and plan["scenes"] == len(scenes)
            assert plan["by_claude"] == 0 and plan["by_rules"] == len(scenes)  # demo: không có Claude → tự dò
            api_sc = TestClient(app).get(f"/api/stories/{sid}").json()["scenes"]
            assert api_sc[-1]["payload"]["bg"]["mascot"] == "point"  # trang Tư liệu đếm được cảnh có linh vật
            comments = [sc for sc in scenes if sc.visual_type == "slide_comment"]  # linh vật bình luận trên nền tối
            assert comments and all(sc.payload["bg"]["mascot"]["y"] < 400 for sc in comments)
            for sc in scenes:  # linh vật cạnh slide danh sách: danh sách dồn sang trái
                if sc.visual_type == "slide_bullets" and sc.payload["bg"].get("mascot"):
                    assert sc.payload["bg"]["mascot"]["pose"] == "point"
    finally:
        with SessionLocal() as db:
            db.execute(Story.__table__.update().where(Story.id == sid).values(created_at=now() - timedelta(days=3)))
            db.commit()
