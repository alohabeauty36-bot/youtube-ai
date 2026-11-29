"""Luật kênh luận điểm cá nhân: bỏ mọi luật kiểm chứng, chỉ giữ 4 quy tắc (chủ kênh 30/11/2026 05:49)."""
from sqlalchemy import select

from ev_studio.config import get_settings
from ev_studio.services import content_rules as cr
from ev_studio.services import fact_checker as fc
from ev_studio.services import hooks
from ev_studio.services import quality_gates as qg

SRC = ["VinFast giảm giá VF 5 còn 468 triệu đồng, áp dụng tới 31/12. Mạng lưới có 150.000 cổng sạc, tăng 25% so với năm trước."]


def test_personal_mode_turns_off_fact_checking_and_blocking_gates():
    s = get_settings()
    personal = s.model_copy(update={"review_rules": "kenh_ca_nhan", "fact_mode": "strict", "skip_quality_gates": False})
    assert fc.fact_mode(personal) == "off" and fc.off_mode(personal) and qg.skip_on(personal)
    note = fc.prompt_note("script", personal)
    assert "LUẬN ĐIỂM CÁ NHÂN" in note and "KHÔNG BỊA SỐ LIỆU" in note and "CHÍNH TRỊ" in note and "BÔI NHỌ" in note
    custom = s.model_copy(update={"review_rules": "tuy_chinh", "fact_mode": "strict", "skip_quality_gates": False})
    assert fc.fact_mode(custom) == "strict" and not qg.skip_on(custom)


def test_numbers_must_come_from_sources_except_examples_years_and_small_counts():
    c = cr.Corpus(SRC)
    assert cr.classify("Giá VF 5 giờ chỉ còn 468 triệu đồng.", c) is None
    assert cr.classify("Mạng lưới có 150.000 cổng sạc.", c) is None
    assert cr.classify("Doanh số tăng 300% chỉ trong một tháng.", c) == ("bia_so", "300")
    assert cr.classify("Ví dụ bạn đi 1.500 km mỗi tháng thì chi phí khác hẳn.", c) is None
    assert cr.classify("Có 3 điều bạn cần biết về năm 2027.", c) is None
    assert cr.classify("Mức giảm 10% nghe hấp dẫn.", c) == ("bia_so", "10")  # phần trăm phải có trong nguồn


def test_politics_defamation_exaggeration_detected_policy_allowed():
    c = cr.Corpus(SRC)
    assert cr.classify("Chuyện này liên quan tới bầu cử sắp tới.", c)[0] == "chinh_tri"
    assert cr.classify("Ai cũng thấy nghị quyết của Đảng tác động lớn.", c)[0] == "chinh_tri"
    assert cr.classify("Nghị định mới của Chính phủ giảm lệ phí trước bạ cho xe điện.", c) is None  # chính sách xe điện: được nói
    assert cr.classify("Hãng này đang lừa đảo khách hàng.", c)[0] == "boi_nho"
    assert cr.classify("Theo báo, công an điều tra vụ lừa đảo.", cr.Corpus(["công an điều tra vụ lừa đảo bán xe"])) is None
    assert cr.classify("Thương hiệu này sắp phá sản.", c)[0] == "noi_qua"
    assert cr.classify("Hãng có nhiều điểm mạnh nhưng cũng nhiều rủi ro.", c) is None


def test_enforce_removes_bad_sentences_softens_and_skips_bad_titles():
    spoken = ("VinFast giảm giá VF 5 còn 468 triệu đồng. Chắc chắn 100% người mua sẽ có lợi.\n\n"
              "Doanh số chắc tăng 300% ngay tháng sau. Chuyện này dính tới bầu cử.\n\n"
              "Hãng kia thì lươn lẹo với khách. Câu hỏi là bạn có nên mua lúc này?")
    out = {"spoken_script": spoken, "closing_teaser": "Câu hỏi là bạn có nên mua lúc này?", "selected_title_index": 0,
           "title_options": [{"title": "VinFast sắp phá sản?", "strategy": "question"},
                             {"title": "VF 5 còn 468 triệu: Ai thực sự được lợi?", "strategy": "paradox"},
                             {"title": "Giảm giá tới 50%: có nên mua?", "strategy": "practical"}]}
    res, rep = cr.enforce(out, SRC)
    s = res["spoken_script"]
    assert "468 triệu" in s and "rất có thể người mua" in s and "300%" not in s and "bầu cử" not in s and "lươn lẹo" not in s
    assert {r["rule"] for r in rep["removed"]} == {"bia_so", "chinh_tri", "boi_nho"} and rep["softened"] == 1
    assert s.count("\n\n") == 1  # đoạn chỉ còn câu vi phạm bị bỏ hẳn, các đoạn còn lại giữ cấu trúc
    assert s.rstrip().endswith(res["closing_teaser"])
    assert res["title_violations"] == [0, 2] and res["selected_title_index"] == 1
    picked = hooks.apply_title_pick(res, ["VinFast"])
    assert picked["selected_title_index"] == 1 and picked["title_scores"][0]["score"] == 0
    names = {c["name"]: c for c in cr.checks(rep)}
    assert not names["Luật kênh: Không bịa số liệu"]["ok"] and all(c["blocking"] is False for c in names.values())


def test_too_many_unknown_numbers_are_kept_and_warned():
    spoken = " ".join(f"Con số {100 + i} xuất hiện ở đây." for i in range(6)) + " Kết luận là vậy."
    res, rep = cr.enforce({"spoken_script": spoken, "title_options": []}, SRC)
    assert res["spoken_script"].count("Con số") == 6 and rep["kept_numbers_unverified"] and len(rep["warned"]) == 6


def test_script_save_applies_rules_without_blocking(seeded, monkeypatch):
    """save_script_version ở chế độ kênh cá nhân: tự bỏ câu vi phạm, Script QA chỉ cảnh báo, video không bị chặn."""
    from sqlalchemy import select

    from ev_studio.db import SessionLocal
    from ev_studio.models import NewsItem, ScriptVersion, Story
    from ev_studio.providers import Providers
    from ev_studio.workers import jobs

    monkeypatch.setattr(jobs, "get_settings", lambda: get_settings().model_copy(update={"review_rules": "kenh_ca_nhan"}))
    monkeypatch.setattr(cr, "get_settings", lambda: get_settings().model_copy(update={"review_rules": "kenh_ca_nhan"}))
    monkeypatch.setattr(qg, "get_settings", lambda: get_settings().model_copy(update={"review_rules": "kenh_ca_nhan"}))
    with SessionLocal() as s:
        n = clone_news(s, "rules")
        st = Story(news_item_id=n.id, pillar=n.pillar or "P1", topic=n.title.replace("[DEMO] ", ""), is_demo=True,
                   created_at=jobs.now().replace(year=2020))
        s.add(st)
        s.commit()
        jobs.research_job(s, st, Providers())
        s.commit()
        out, _ = Providers().get_writer().write_script(jobs.script_ctx(s, st))
        paras = out["spoken_script"].split("\n\n")
        paras.insert(1, "Doanh số chắc chắn tăng 987% trong tháng tới. Đây là chuyện bầu cử.")
        out["spoken_script"] = "\n\n".join(paras)
        res = jobs.save_script_version(s, st, out, created_by="test", model="demo", is_demo=True, change_note="test")
        sv = s.get(ScriptVersion, res["script_version_id"])
        assert sv.qa_passed and "987" not in sv.spoken_script and "bầu cử" not in sv.spoken_script
        names = {c["name"]: c for c in sv.qa["checks"]}
        assert not names["Luật kênh: Không bịa số liệu"]["ok"] and not names["Luật kênh: Không nói về chính trị"]["ok"]
        assert names["Luật kênh: Không bôi nhọ tổ chức"]["ok"]
        assert sv.content["content_rules"]["removed"]


def clone_news(s, suffix: str):
    """Bản sao tin DEMO (không dùng tin gốc — các test Autopilot khác còn cần tin chưa có video)."""
    from ev_studio.models import Claim, NewsItem as _N

    src = s.scalar(select(_N).where(_N.is_demo.is_(True), _N.status == "shortlist").order_by(_N.score.desc()))
    n = _N(**{c.name: getattr(src, c.name) for c in _N.__table__.columns if c.name != "id"})
    n.canonical_url, n.article_hash, n.status = src.canonical_url + "?" + suffix, suffix + "-" + src.article_hash, "dismissed"
    s.add(n)
    s.flush()
    for c in src.claims:
        s.add(Claim(**{k.name: getattr(c, k.name) for k in Claim.__table__.columns if k.name not in ("id", "news_item_id")},
                    news_item_id=n.id))
    s.flush()
    return n
