"""Chống lặp hình ảnh, nhịp cắt mở đầu, nhãn nguồn báo, tiêu đề giật tít (chủ kênh 29/11/2026)."""
from pathlib import Path

from PIL import Image, ImageDraw

from ev_studio.services import hooks, shotplan, storyboard
from ev_studio.services import visual_variety as vv
from ev_studio.services.media.finders import FoundAsset


def _fa(url):
    return FoundAsset(provider="pixabay", source_url=url, creator="u", license_name="Pixabay Content License", license_url="",
                      allowed_commercial=True, attribution_required=False, attribution_text="", permission_proof="{}",
                      scene_description="q", media_type="video")


def test_query_used_by_at_most_three_scenes_then_new_angle():
    plan = [{"idx": i, "query_en": "electric car charging station"} for i in range(10)]
    out = vv.diversify_queries(plan)
    counts = {}
    for p in out:
        counts[p["query_en"]] = counts.get(p["query_en"], 0) + 1
        assert p["query_en"].isascii() and len(p["query_en"].split()) <= 6
    assert max(counts.values()) <= 3 and len(counts) >= 4
    assert out[0]["query_en"] == "electric car charging station" and out[3].get("query_base") == "electric car charging station"


def test_heuristic_planner_rotates_variants_for_same_topic():
    scenes = [{"idx": i, "text": "Trạm sạc nhanh luôn quá tải.", "start": i * 5, "end": i * 5 + 5} for i in range(12)]
    plan = shotplan.plan_shots(scenes, claims=[], claim_map=[], title="t", pillar="P3")
    qs = [p["query_en"] for p in plan]
    assert len(set(qs)) >= 6  # cùng chủ đề trạm sạc nhưng nhiều cảnh quay khác nhau
    assert all(qs[i] != qs[i + 1] for i in range(len(qs) - 1))


def test_prefer_fresh_skips_assets_used_by_recent_videos():
    found = [_fa("https://pixabay.com/videos/a-1/"), _fa("https://pixabay.com/videos/b-2/"), _fa("https://pixabay.com/videos/c-3/")]
    recent = {vv.asset_key("https://pixabay.com/videos/a-1/", None): 2}
    got = vv.prefer_fresh(found, recent, want=2, have=0)
    assert [g.source_url for g in got] == ["https://pixabay.com/videos/b-2/", "https://pixabay.com/videos/c-3/"]
    # hết tư liệu mới và từ khoá chưa có gì → vẫn lấy 1 tư liệu cũ ít dùng nhất
    assert len(vv.prefer_fresh(found[:1], recent, want=2, have=0)) == 1
    assert vv.prefer_fresh(found[:1], recent, want=2, have=1) == []


def _img(path: Path, seed: int, shift: int = 0) -> Path:
    im = Image.new("RGB", (640, 360), (20, 20, 20))
    d = ImageDraw.Draw(im)
    import random

    rng = random.Random(seed)
    for _ in range(12):
        x, y = rng.randint(0, 600), rng.randint(0, 320)
        d.rectangle([x + shift, y, x + shift + rng.randint(30, 200), y + rng.randint(30, 150)], fill=tuple(rng.randint(0, 255) for _ in range(3)))
    im.save(path)
    return path


def test_dhash_drops_near_identical_images(tmp_path):
    a = _img(tmp_path / "a.jpg", 1)
    a2 = tmp_path / "a2.jpg"
    Image.open(a).resize((1280, 720)).save(a2, quality=60)  # cùng hình, khác cỡ/nén
    b = _img(tmp_path / "b.jpg", 2)
    hc = vv.HashCache(tmp_path / "h.json")
    assets = [{"id": i, "media_type": "image", "dhash": hc.get(p, "image", tmp_path)} for i, p in (("a", a), ("a2", a2), ("b", b))]
    hc.save()
    assert vv.hamming(assets[0]["dhash"], assets[1]["dhash"]) <= vv.NEAR_BITS < vv.hamming(assets[0]["dhash"], assets[2]["dhash"])
    kept, dropped = vv.drop_near_duplicates(assets)
    assert {k["id"] for k in kept} == {"a", "b"} and dropped == ["a2"]
    assert vv.HashCache(tmp_path / "h.json").data  # lưu đệm


def test_background_prefers_fresh_and_not_similar_to_previous():
    assets = [{"id": "old", "media_type": "video", "recent": True}, {"id": "new", "media_type": "video", "recent": False},
              {"id": "twin", "media_type": "video", "recent": False}]
    uses, seen = {}, {}
    first = storyboard.pick_background(0, "q", assets, {}, uses, seen)
    assert first["id"] == "new"  # tư liệu chưa lên hình ở video khác được ưu tiên
    nxt = storyboard.pick_background(1, "q", assets, {}, uses, seen, prev_id="new", near={"new": {"twin"}, "twin": {"new"}})
    assert nxt["id"] == "old"  # "twin" trông giống cảnh trước → tránh
    assert storyboard.reframe_for(1) is None and storyboard.reframe_for(2) == "center"


def test_hook_zone_cuts_faster():
    segs = [{"segment_key": f"s{i}", "paragraph_idx": i // 3, "text": f"Câu số {i}.", "start": i * 4.0, "end": i * 4.0 + 4.0}
            for i in range(40)]
    scenes = storyboard.group_segments(segs, 160.0)
    early = [s for s in scenes if s.start < storyboard.HOOK_S]
    late = [s for s in scenes if s.start >= 60]
    assert max(s.end - s.start for s in early) <= storyboard.HOOK_MAX_S + 0.01
    assert sum(s.end - s.start for s in early) / len(early) < sum(s.end - s.start for s in late) / len(late)
    assert scenes[-1].end == 160.0 and all(a.end == b.start for a, b in zip(scenes, scenes[1:]))
    assert all(3 - 1e-6 <= s.end - s.start <= 9 + 1e-6 for s in scenes[:-1])
    odd = [{"segment_key": f"o{i}", "paragraph_idx": i, "text": "x.", "start": t0, "end": t1}
           for i, (t0, t1) in enumerate([(0, 2.1), (2.1, 7.6), (7.6, 9.4), (9.4, 15.0), (15.0, 17.2), (17.2, 30.0)])]
    sc2 = storyboard.group_segments(odd, 30.0)
    assert all(3 - 1e-6 <= s.end - s.start <= 9 + 1e-6 for s in sc2[:-1])


def test_report_scores_repetition_and_contact_sheet(tmp_path):
    rows_bad = [{"idx": i, "kind": "broll", "bg_id": f"v{i % 2}", "bg_key": f"k{i % 2}", "start": i * 5, "end": i * 5 + 5}
                for i in range(20)]
    rows_good = [{"idx": i, "kind": "broll", "bg_id": f"v{i}", "bg_key": f"k{i}", "start": i * 5, "end": i * 5 + 5} for i in range(20)]
    bad = vv.report(rows_bad, recent={"k0": 1})
    good = vv.report(rows_good)
    assert good["score"] > bad["score"] and good["good"] and not bad["good"]
    assert bad["unique_visuals"] == 2 and bad["reused_from_recent_videos"] == 10 and bad["notes"]
    flags = vv.flags_for(rows_bad)
    assert flags[0] is False and all(flags[2:])
    previews = [_img(tmp_path / f"p{i}.jpg", i) for i in range(5)]
    sheet = vv.contact_sheet(previews, tmp_path / "sheet.jpg", [False, True, False, False, True])
    assert sheet and Image.open(sheet).size[0] > 0


def test_source_badge_when_narration_cites_publisher():
    assert vv.source_badge("Theo VnExpress, giá xe giảm mạnh.", ["VnExpress", "Tuổi Trẻ"]) == "Theo VnExpress"
    assert vv.source_badge("Báo Tuổi Trẻ đưa tin sáng nay.", ["VnExpress", "Tuổi Trẻ"]) == "Theo Tuổi Trẻ"
    assert vv.source_badge("Không nhắc báo nào.", ["VnExpress"]) is None


def test_title_scores_reward_curiosity_and_pick_best(monkeypatch):
    weak = hooks.score_title("Tin tức xe điện mới nhất", ["VinFast"])
    strong = hooks.score_title("VinFast miễn phí sạc đến 2027: Ai thực sự được lợi?", ["VinFast"])
    spam = hooks.score_title("XE ĐIỆN SẮP CHẾT HẾT RỒI!!", ["xe điện"])
    assert strong["score"] >= 70 > weak["score"] and spam["score"] < 40
    assert any("tò mò" in r for r in strong["reasons"]) and any("chung chung" in r for r in weak["reasons"])
    # "tháng" không bị chấm nhầm là "thắng" (so khớp có dấu)
    assert not any("thắng" in r for r in hooks.score_title("Doanh số xe điện tháng 11 tăng", [])["reasons"])
    out = {"title_options": [{"title": "Tin tức xe điện mới nhất", "strategy": "practical"},
                             {"title": "VinFast miễn phí sạc đến 2027: Ai thực sự được lợi?", "strategy": "question"},
                             {"title": "Cập nhật chính sách sạc", "strategy": "paradox"}], "selected_title_index": 0}
    from ev_studio.config import get_settings

    picked = hooks.apply_title_pick(out, ["VinFast"])
    assert picked["selected_title_index"] == 1 and len(picked["title_scores"]) == 3 and out["selected_title_index"] == 0
    bal = hooks.apply_title_pick(out, ["VinFast"], settings=get_settings().model_copy(update={"title_style": "can_bang"}))
    assert bal["selected_title_index"] == 0 and "title_scores" in bal
    assert "GIẬT TÍT" in hooks.script_note() and "GIẬT TÍT" not in hooks.script_note(
        get_settings().model_copy(update={"title_style": "can_bang"}))


def test_car_heavy_video_gets_car_footage():
    """Video nói nhiều về ô tô → hầu hết cảnh tìm hình ô tô, kể cả cảnh lời đọc nói chung chung (chủ kênh 30/11/2026 19:53)."""
    texts = ["Chiếc SUV điện mới của VinFast vừa ra mắt.", "Mẫu xe này có giá khá cạnh tranh trong phân khúc ô tô gia đình.",
             "Điều đáng nói là trải nghiệm lái thực tế.", "Nhiều người vẫn băn khoăn.", "Ô tô điện đang thay đổi thói quen đi lại.",
             "Liệu đây có phải lựa chọn hợp lý?", "Chúng ta cùng xem tiếp.", "Xe hơi điện cũng cần bảo dưỡng định kỳ."]
    scenes = [{"idx": i, "text": t, "start": i * 5, "end": i * 5 + 5} for i, t in enumerate(texts)]
    main = shotplan.main_subject(texts, "SUV điện VinFast: ô tô gia đình có đáng mua?")
    assert main == shotplan.CAR_TOPIC
    plan = shotplan.plan_shots(scenes, claims=[], claim_map=[], title="SUV điện VinFast: ô tô gia đình có đáng mua?", pillar="P1")
    car = [p for p in plan if shotplan.on_topic(p["query_en"], shotplan.CAR_TOPIC)]
    assert len(car) >= 0.75 * len(plan), [p["query_en"] for p in plan]
    # Claude chọn từ khoá lạc đề (hoa, bầu trời) cho cảnh nói về ô tô → thay bằng từ khoá ô tô
    raw = {"shots": [{"idx": i, "kind": "broll", "query_en": "blue sky clouds", "overlay_vi": "Ô tô điện"} for i in range(len(texts))]}
    fixed = shotplan.validate_llm_plan(raw, scenes, {}, main)
    assert all(shotplan.on_topic(p["query_en"], main) for p in fixed)


def test_keep_relevant_drops_off_topic_stock_results():
    found = [_fa("u1"), _fa("u2"), _fa("u3")]
    found[0].scene_description, found[1].scene_description, found[2].scene_description = "flower, garden", "car, suv, road", "cars, traffic"
    got = vv.keep_relevant(found, "suv driving highway")
    assert [g.source_url for g in got][0] == "u2" and "u1" not in [g.source_url for g in got]
    assert vv.keep_relevant(found[:1], "suv driving") == found[:1]  # không có gì khớp → vẫn giữ kết quả đầu


def test_animated_text_layers_and_karaoke_subtitles(tmp_path):
    """Chữ trên màn hình có hiệu ứng (khung trượt, dòng trồi lên, số đếm lên) + phụ đề sáng dần theo giọng đọc."""


    from ev_studio.services import renderer, subtitles
    from ev_studio.services.media import graphics, motion_text

    kp = graphics.overlay_keypoint(tmp_path / "kp.png", "VinFast giảm giá VF 5 còn 468 triệu đồng cho khách mua tháng này "
                                   "và áp dụng đến hết năm sau", "Điểm chính", "Kênh")
    graphics.add_source(kp, "Theo VnExpress")
    items = motion_text.load_layers(kp)
    anims = [x["anim"] for x in items]
    assert anims[0] == "static" and "slide" in anims and anims.count("rise") >= 2 and anims[-1] == "static"
    assert sum(1 for a in anims if a == "rise") <= 3  # chữ dài được thu nhỏ, không cắt mất (tối đa 3 dòng)
    st = graphics.overlay_stat(tmp_path / "st.png", "150.000", "cổng", "Mạng lưới trạm sạc", "VnExpress", "Kênh")
    seq = [x for x in motion_text.load_layers(st) if x["anim"] == "count"]
    assert seq and seq[0]["frames"] > 5 and Path(seq[0]["seq"] % (seq[0]["frames"] - 1)).exists()
    assert motion_text.count_values("150.000", 4)[-1] == "150.000" and motion_text.count_values("1,5", 3)[-1] == "1,5"
    assert motion_text.highlight_words("Giá còn 468 triệu đồng") == {2, 3}
    bg = graphics.backdrop(tmp_path / "bg.png", 1)
    clip = renderer.render_layered_clip({"kind": "graphic", "path": str(bg), "motion": "zoom_in"}, st, 3.0, tmp_path / "c.mp4", 30)
    assert round(renderer.video_duration(clip), 1) == 3.0
    cues = subtitles.build_cues([{"text": "VinFast giảm giá VF 5 còn 468 triệu đồng cho khách mua tháng này, áp dụng đến hết năm.",
                                  "start": 0, "end": 5}])
    assert len(cues) == 1  # không để chữ lẻ "năm." thành phụ đề riêng
    ass = subtitles.write_ass(cues, tmp_path / "a.ass").read_text(encoding="utf-8")
    assert "\\kf" in ass and "\\fad(120,90)" in ass and "&H0000D7FF" in ass
    ks = [int(x) for x in __import__("re").findall(r"\\kf(\d+)", ass)]
    assert sum(ks) == 500  # chữ sáng hết đúng lúc đọc xong câu
    assert "\\kf" not in subtitles.write_ass(cues, tmp_path / "b.ass", style="classic").read_text(encoding="utf-8")

