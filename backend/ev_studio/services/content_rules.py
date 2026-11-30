"""Luật của kênh luận điểm cá nhân (chủ kênh 30/11/2026 05:49: "loại bỏ hết các luật. như kiểm chứng tin tức. kênh của tôi làm về
luận điểm cá nhân, không nói quá sự thật và không bịa đặt số liệu, không nói về chính trị, không bôi nhọ tổ chức nào là được").

`review_rules = kenh_ca_nhan` (mặc định):
- BỎ mọi luật kiểm chứng tin (fact_mode = off), mọi kiểm tra Script QA / Media QA chỉ còn là cảnh báo (skip_quality_gates),
  bỏ bước kiểm chứng lại + chặn claim trước khi tự công khai.
- CHỈ GIỮ 4 QUY TẮC của kênh, đưa vào prompt người viết (Claude API / Claude web) và tự sửa sau khi viết — không chặn video:
  1. Không nói quá sự thật: cụm khẳng định tuyệt đối được làm mềm; câu phán "phá sản / sụp đổ / khai tử…" không có trong
     nguồn bị bỏ.
  2. Không bịa số liệu: câu có con số không có trong tin gốc / nguồn / gói nghiên cứu bị bỏ (trừ câu ví dụ, giả định, năm,
     số đếm nhỏ ≤ 12).
  3. Không nói chính trị: câu nói về đảng phái, bầu cử, lãnh đạo chính trị, thể chế, biểu tình, chủ quyền… bị bỏ.
     Tin chính sách xe điện (Chính phủ, Bộ, nghị định, thuế phí) KHÔNG tính là chính trị.
  4. Không bôi nhọ tổ chức: câu dùng từ xúc phạm / buộc tội ("lừa đảo", "gian lận", "tham nhũng"…) mà nguồn không nêu bị bỏ.
- Tiêu đề vi phạm không được chọn.
Còn lại vẫn giữ vì là lỗi kỹ thuật / bản quyền, không phải luật nội dung: video dưới 10 phút, hình chưa có giấy phép,
file đổi sau QA, kịch bản rỗng, giọng đọc im lặng.
"""
from __future__ import annotations

import re
import unicodedata

from ..config import get_settings

MODES = ("kenh_ca_nhan", "tuy_chinh")

RULES_TEXT = """QUY TẮC CỦA KÊNH (chỉ 4 quy tắc này — ưu tiên hơn mọi quy tắc kiểm chứng/xác minh ở trên)
Kênh làm video LUẬN ĐIỂM CÁ NHÂN: được nêu quan điểm, đánh giá, dự đoán riêng (nói rõ là ý kiến của kênh: "theo mình", "góc nhìn
của kênh"), không cần kiểm chứng như báo chí, không cần nguồn thứ hai. Mọi claim trong dữ liệu đều được dùng.
1. KHÔNG NÓI QUÁ SỰ THẬT: không phóng đại, không khẳng định tuyệt đối ("chắc chắn 100%", "ai cũng biết", "vĩnh viễn"),
   không phán "phá sản / sụp đổ / khai tử" khi dữ liệu không nói vậy. Dự đoán phải nói là dự đoán.
2. KHÔNG BỊA SỐ LIỆU: mọi con số (giá, %, số lượng, km, kWh, ngày tháng) phải có trong dữ liệu được cung cấp. Phép tính ví dụ
   phải nói rõ "ví dụ / giả sử" và nêu giả định. Không nhớ số thì nói chung chung, không đoán số.
3. KHÔNG NÓI VỀ CHÍNH TRỊ: không bàn đảng phái, bầu cử, lãnh đạo chính trị, thể chế, biểu tình, chủ quyền lãnh thổ, xung đột
   chính trị quốc tế. Chính sách xe điện (thuế, phí, nghị định, hạ tầng sạc) thì được nói, chỉ nêu nội dung và tác động.
4. KHÔNG BÔI NHỌ TỔ CHỨC NÀO: được phê bình sản phẩm/quyết định bằng lý lẽ, nhưng không dùng từ xúc phạm hay buộc tội
   ("lừa đảo", "gian lận", "tham nhũng", "lươn lẹo", "rác"…) với doanh nghiệp, cơ quan, tổ chức nào."""

RESEARCH_NOTE = "\n\n" + RULES_TEXT + """
- `blocking_issues` luôn để [] (kênh không chặn video vì thông tin chưa xác minh). Ghi lưu ý (nếu có) vào `risk_notes`."""

SCRIPT_NOTE = "\n\n" + RULES_TEXT + """
- Không để `unresolved_questions_for_editor` chỉ vì thông tin chưa được xác minh — cứ viết.
- Có thể nêu tên báo khi dẫn dữ kiện ("theo VnExpress…") để người xem tin hơn."""


def mode(settings=None) -> str:
    v = getattr(settings or get_settings(), "review_rules", "kenh_ca_nhan")
    return v if v in MODES else "kenh_ca_nhan"


def on(settings=None) -> bool:
    return mode(settings) == "kenh_ca_nhan"


# ------------------------------------------------------------------ từ khoá (so khớp chữ CÓ DẤU, chữ thường)

POLITICS = ("chính trị", "đảng cộng sản", "đảng viên", "đảng phái", "đa đảng", "đảng cầm quyền", "đảng đối lập", "bầu cử",
            "tổng bí thư", "bộ chính trị", "ban chấp hành trung ương", "chủ tịch nước", "chủ nghĩa xã hội", "chủ nghĩa tư bản",
            "chủ nghĩa cộng sản", "phản động", "biểu tình", "dân chủ", "nhân quyền", "tự do ngôn luận", "biển đông", "hoàng sa",
            "trường sa", "chủ quyền", "lật đổ", "chế độ cộng sản", "cách mạng màu", "độc tài", "đảo chính")
POLITICS_CASED = ("Đảng",)  # "Đảng" viết hoa giữa câu = đảng chính trị

DEFAME = ("lừa đảo", "gian lận", "lừa dối", "lừa gạt", "bịp bợm", "dối trá", "ăn cắp", "ăn cướp", "cướp trắng", "tham nhũng",
          "lươn lẹo", "lật lọng", "bất lương", "vô liêm sỉ", "táng tận", "rác rưởi", "đồ rác", "hút máu", "móc túi", "chặt chém",
          "mafia", "trục lợi", "coi khách hàng như", "vô trách nhiệm", "làm ăn bẩn", "lừa khách")

HARD_EXAGGERATION = ("phá sản", "sụp đổ", "khai tử", "xóa sổ", "xoá sổ", "chết yểu", "thảm họa", "thảm hoạ", "tốt nhất thế giới",
                     "số một thế giới", "số 1 thế giới", "rẻ nhất thế giới", "đứng đầu thế giới", "vô đối", "không có đối thủ")
SOFTEN = {"chắc chắn 100%": "rất có thể", "100% chắc chắn": "rất có thể", "chắc chắn một trăm phần trăm": "rất có thể",
          "ai cũng biết": "nhiều người biết", "tất cả mọi người đều": "nhiều người", "không bao giờ sai": "khó sai",
          "vĩnh viễn": "lâu dài", "mãi mãi": "lâu dài", "tuyệt đối không có rủi ro": "rủi ro thấp", "không hề có rủi ro": "rủi ro thấp"}

EXAMPLE = re.compile(r"\b(ví dụ|giả sử|giả dụ|giả định|chẳng hạn|minh họa|minh hoạ|phép tính|nếu bạn|nếu mỗi|nếu một)\b")
NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def _has(phrase: str, text_lower: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text_lower) is not None


def _numkey(tok: str) -> str:
    return re.sub(r"[.,]", "", tok).lstrip("0") or "0"


class Corpus:
    """Mọi chữ/số có trong tin gốc, nguồn, claim, gói nghiên cứu — thứ người viết được phép dùng."""

    def __init__(self, texts: list[str]):
        self.text = _norm(" \n ".join(t for t in texts if t)).lower()
        self.nums = {_numkey(m) for m in NUM.findall(self.text)}

    def has_phrase(self, p: str) -> bool:
        return _has(p, self.text)


def sentences(paragraph: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.!?…])\s+", paragraph.strip()) if x.strip()]


def unknown_numbers(sentence: str, corpus: Corpus) -> list[str]:
    low = sentence.lower()
    if EXAMPLE.search(low):
        return []
    out = []
    for m in NUM.finditer(sentence):
        tok = m.group(0)
        k = _numkey(tok)
        after = sentence[m.end():m.end() + 12].lower()
        pct = after.lstrip().startswith(("%", "phần trăm"))
        if not pct and re.fullmatch(r"\d+", tok):
            v = int(tok)
            if v <= 12 or 1900 <= v <= 2100:  # số đếm nhỏ ("3 điều", "tháng 5"), năm
                continue
        if k not in corpus.nums:
            out.append(tok)
    return out


def classify(sentence: str, corpus: Corpus, check_numbers: bool = True) -> tuple[str, str] | None:
    """(quy tắc bị vi phạm, chi tiết) hoặc None."""
    s = _norm(sentence)
    low = s.lower()
    hit = [p for p in POLITICS if _has(p, low)] + [p for p in POLITICS_CASED if _has(p, s[1:])]
    if hit:
        return "chinh_tri", ", ".join(hit[:3])
    bad = [w for w in DEFAME if _has(w, low) and not corpus.has_phrase(w)]
    if bad:
        return "boi_nho", ", ".join(bad[:3])
    ex = [w for w in HARD_EXAGGERATION if _has(w, low) and not corpus.has_phrase(w)]
    if ex:
        return "noi_qua", ", ".join(ex[:3])
    nums = unknown_numbers(s, corpus) if check_numbers else []
    if nums:
        return "bia_so", ", ".join(nums[:4])
    return None


def soften(text: str, corpus: Corpus) -> tuple[str, int]:
    n = 0
    for k, v in SOFTEN.items():
        if corpus.has_phrase(k):
            continue
        pat = re.compile(r"(?<!\w)" + re.escape(k) + r"(?!\w)", re.I)
        text, c = pat.subn(v, text)
        n += c
    return text, n


LABEL = {"noi_qua": "Không nói quá sự thật", "bia_so": "Không bịa số liệu", "chinh_tri": "Không nói về chính trị",
         "boi_nho": "Không bôi nhọ tổ chức"}
MAX_DROP_RATIO = 0.25  # bỏ quá 1/4 số câu vì số liệu → nhiều khả năng nguồn thiếu, chỉ cảnh báo phần số liệu


def enforce(out: dict, corpus_texts: list[str], check_numbers: bool = True) -> tuple[dict, dict]:
    """check_numbers=False: bài luận chủ kênh tự viết — chủ kênh là nguồn số liệu, không bỏ câu vì số.
    Áp 4 quy tắc lên kịch bản: làm mềm câu nói quá, bỏ câu vi phạm, gạt tiêu đề vi phạm. Trả (kịch bản mới, báo cáo)."""
    corpus = Corpus(corpus_texts)
    spoken = _norm(out.get("spoken_script") or "")
    spoken, softened = soften(spoken, corpus)
    paras = [p for p in re.split(r"\n\s*\n", spoken) if p.strip()]
    total = sum(len(sentences(p)) for p in paras) or 1
    verdicts = [[classify(x, corpus, check_numbers) for x in sentences(p)] for p in paras]
    num_drops = sum(1 for vs in verdicts for v in vs if v and v[0] == "bia_so")
    keep_numbers = num_drops / total > MAX_DROP_RATIO
    removed: list[dict] = []
    warned: list[dict] = []
    new_paras = []
    for p, vs in zip(paras, verdicts):
        kept = []
        for sent, v in zip(sentences(p), vs):
            if v and not (v[0] == "bia_so" and keep_numbers):
                removed.append({"rule": v[0], "sentence": sent, "detail": v[1]})
            else:
                if v:
                    warned.append({"rule": v[0], "sentence": sent, "detail": v[1]})
                kept.append(sent)
        if kept:
            new_paras.append(" ".join(kept))
    new_spoken = "\n\n".join(new_paras)
    res = dict(out)
    res["spoken_script"] = new_spoken
    teaser = (out.get("closing_teaser") or "").strip()
    if not teaser or not new_spoken.rstrip().endswith(_norm(teaser).rstrip()):
        last = sentences(new_paras[-1]) if new_paras else []
        res["closing_teaser"] = last[-1] if last else ""
    # tiêu đề vi phạm: không được chọn
    bad_titles = []
    for i, t in enumerate(out.get("title_options") or []):
        title = _norm(str(t.get("title") or ""))
        title_soft, _ = soften(title, corpus)
        v = classify(title_soft, corpus, check_numbers)
        if v:
            bad_titles.append({"index": i, "rule": v[0], "detail": v[1], "title": title})
        elif title_soft != title:
            res["title_options"] = [dict(x) for x in res.get("title_options", out["title_options"])]
            res["title_options"][i]["title"] = title_soft
    res["title_violations"] = [b["index"] for b in bad_titles]
    idx = int(out.get("selected_title_index") or 0)
    if idx in res["title_violations"]:
        ok = [i for i in range(len(out.get("title_options") or [])) if i not in res["title_violations"]]
        if ok:
            res["selected_title_index"] = ok[0]
    report = {"removed": removed, "warned": warned, "softened": softened, "bad_titles": bad_titles,
              "kept_numbers_unverified": keep_numbers, "sentences": total}
    res["content_rules"] = report
    return res, report


def checks(report: dict) -> list[dict]:
    """Dòng Script QA (chỉ cảnh báo) cho từng quy tắc."""
    out = []
    for rule, label in LABEL.items():
        rm = [r for r in report["removed"] if r["rule"] == rule]
        wn = [r for r in report["warned"] if r["rule"] == rule]
        tt = [t for t in report["bad_titles"] if t["rule"] == rule]
        parts = []
        if rm:
            parts.append(f"đã tự bỏ {len(rm)} câu: " + " | ".join(f"«{r['sentence'][:90]}» ({r['detail']})" for r in rm[:3]))
        if wn:
            parts.append(f"{len(wn)} câu có số chưa thấy trong nguồn, giữ lại vì quá nhiều — nên xem: "
                         + " | ".join(f"«{r['sentence'][:70]}» ({r['detail']})" for r in wn[:3]))
        if tt:
            parts.append("tiêu đề không được chọn: " + " | ".join(f"«{t['title']}» ({t['detail']})" for t in tt))
        if rule == "noi_qua" and report.get("softened"):
            parts.append(f"đã làm mềm {report['softened']} cụm khẳng định tuyệt đối")
        out.append({"name": f"Luật kênh: {label}", "ok": not (rm or wn or tt), "detail": "; ".join(parts), "blocking": False})
    return out
