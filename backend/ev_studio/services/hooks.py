"""Tít giật + mở đầu gây tò mò (chủ kênh 29/11/2026: "nội dung tin phải giật tít và gây tò mò mạnh", "video phải đủ sức
thuyết phục người xem").

- `script_note()`: đoạn nối vào prompt Phòng Biên kịch — công thức tiêu đề, 15 giây đầu, vòng lặp mở, bằng chứng thuyết phục.
  (Không sửa prompts/youtube_script_10min.md vì có test khớp spec.)
- `score_title()`: chấm 0–100 sức hút của tiêu đề (độ dài hợp YouTube, con số, khoảng trống tò mò, mâu thuẫn, từ khoá
  đứng đầu, câu hỏi mở…) kèm lý do bằng lời thường.
- `apply_title_pick()`: chế độ "giat_tit" (mặc định) → tự chọn tiêu đề điểm cao nhất trong 3 phương án.

Giật tít nhưng KHÔNG bịa: tiêu đề hứa gì thì video phải trả lời đúng điều đó — YouTube phạt metadata gây hiểu lầm
(giảm đề xuất, có thể bị gỡ video), và người xem bấm vào thấy không đúng sẽ thoát sớm, làm tụt thời gian xem.
"""
from __future__ import annotations

import re

from .ranker import strip_accents

STYLES = ("giat_tit", "can_bang")

SCRIPT_NOTE = """

## TIÊU ĐỀ GIẬT TÍT + MỞ ĐẦU GÂY TÒ MÒ (yêu cầu của chủ kênh — ưu tiên cao)
Kênh cần tiêu đề và 15 giây đầu khiến người xem KHÔNG THỂ lướt qua. Gây tò mò thật mạnh, nhưng mọi lời hứa trong tiêu đề phải
được video trả lời bằng nội dung có trong RESEARCH_PACK (không bịa sự kiện, con số, phát ngôn).

title_options — 3 tiêu đề KHÁC KIỂU nhau, mỗi cái 45–70 ký tự, từ khoá chính (tên hãng/mẫu xe/chủ đề) trong 3–4 từ đầu:
- "question" → câu hỏi mở chạm nỗi lo/quyền lợi: "VinFast miễn phí sạc đến 2027: Ai thực sự được lợi?"
- "paradox" → nghịch lý/mâu thuẫn, có "nhưng", "hóa ra", "không như", "cái giá": "Xe điện rẻ hơn xăng, nhưng cái giá ít ai nói"
- "practical" → hệ quả cụ thể cho người xem, ưu tiên con số có trong nguồn: "3 điều phải kiểm tra trước khi xuống tiền mua VF 3"
Từ gợi tò mò nên dùng khi đúng nội dung: sự thật, phía sau, ít ai biết, cái bẫy, cái giá, hóa ra, bất ngờ, đảo chiều, cảnh báo,
đừng vội, sai lầm, nước cờ, cuộc chiến. Có thể VIẾT HOA 1–2 từ đắt nhất. Không viết hoa cả câu, không "!!!", không emoji.
Đặt selected_title_index = tiêu đề có khoảng trống tò mò mạnh nhất.

spoken_script — giữ chân & thuyết phục:
- Câu 1–2 (≈ 15 giây đầu): ném thẳng vào điều gây sốc/nghịch lý/rủi ro lớn nhất có căn cứ, rồi hứa một câu trả lời sẽ đến
  ("…và điều đáng nói nhất nằm ở phút cuối"). Không chào hỏi, không giới thiệu kênh, không tóm tắt cả bài ngay đầu.
- Mở 3–4 vòng lặp tò mò ("lát nữa mình sẽ nói vì sao…") và ĐÓNG đủ từng vòng ở phần sau. Cứ 45–60 giây có một thông tin mới
  hoặc một cú đảo chiều nhỏ.
- Thuyết phục bằng bằng chứng: nêu nguồn bằng tên báo ("theo VnExpress…"), con số cụ thể có trong nguồn, so sánh dễ hình dung,
  tình huống đời thường của người Việt; nói rõ điều gì đã chắc chắn, điều gì còn bỏ ngỏ (người xem tin kênh dám nói thẳng).
- Kết: trả lời dứt khoát câu hỏi ở tiêu đề, rồi một câu hỏi bình luận gây tranh luận."""

BALANCED_NOTE = """

## TIÊU ĐỀ & MỞ ĐẦU
Tiêu đề 45–70 ký tự, từ khoá chính đứng đầu, gợi tò mò vừa phải và đúng nội dung. 15 giây đầu nêu ngay mâu thuẫn chính;
dẫn nguồn bằng tên báo, đóng đủ các vòng lặp mở."""

# so khớp trên chữ CÓ DẤU (bỏ dấu thì "tháng" thành "thang", "tài liệu" chứa "lieu" → chấm sai)
CURIOSITY = ("sự thật", "phía sau", "đằng sau", "ít ai biết", "ít ai", "không ai nói", "bẫy", "cái giá", "hóa ra", "hoá ra", "bất ngờ",
             "đảo chiều", "cảnh báo", "đừng vội", "sai lầm", "nước cờ", "cuộc chiến", "bí mật", "lộ diện", "thực sự", "thật ra",
             "chuyện gì", "điều gì", "vì sao", "tại sao", "liệu", "có nên", "nguy cơ", "rủi ro", "mặt trái", "sóng gió", "thua",
             "thắng", "thiệt", "sốc", "không như", "ngỡ ngàng", "ai được lợi", "ai chịu", "ai thắng", "lật ngược", "báo động")
CONTRAST = ("nhưng", "hay là", "hóa ra", "hoá ra", "vs", "không phải", "hay chỉ", "thay vì")
GENERIC = ("tin tức", "cập nhật", "thông tin về", "tổng hợp", "bản tin", "mới nhất")


def _has(phrase: str, text: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text) is not None


def score_title(title: str, keywords: list[str] | None = None) -> dict:
    """Điểm sức hút 0–100 + lý do (dương / âm) bằng tiếng Việt."""
    import unicodedata

    t = unicodedata.normalize("NFC", (title or "").strip())
    n = len(t)
    low = t.lower()
    pts, why = 25, []

    def add(v: int, reason: str):
        nonlocal pts
        pts += v
        why.append(("+" if v > 0 else "") + f"{v} {reason}")

    if 45 <= n <= 70:
        add(15, "độ dài vừa khung YouTube (45–70 ký tự)")
    elif 35 <= n <= 80:
        add(7, f"độ dài tạm được ({n} ký tự)")
    elif n > 100:
        add(-15, f"quá dài ({n} ký tự), bị cắt trên điện thoại")
    else:
        add(-5, f"{'ngắn' if n < 35 else 'dài'} ({n} ký tự)")
    if re.search(r"\d", t):
        add(10, "có con số cụ thể")
    hits = [c for c in CURIOSITY if _has(c, low)]
    if hits:
        add(min(24, 10 * len(hits)), "khoảng trống tò mò (" + ", ".join(hits[:3]) + ")")
    if any(_has(c, low) for c in CONTRAST) or re.search(r"[:—–]", t):
        add(8, "có mâu thuẫn / hai vế")
    if t.endswith("?") or t.endswith("…"):
        add(8, "câu hỏi mở, buộc phải xem mới biết")
    plain = strip_accents(t).lower()
    kws = [strip_accents(k).lower() for k in (keywords or []) if k and len(k) >= 2]
    head = " ".join(plain.split()[:4])
    if kws and any(k in head for k in kws):
        add(10, "từ khoá chính đứng đầu")
    elif kws and not any(k in plain for k in kws):
        add(-8, "thiếu từ khoá chính của tin")
    caps = [w for w in re.findall(r"\w+", t) if len(w) >= 2 and w.isupper() and not w.isdigit()]
    words = re.findall(r"\w+", t)
    if words and len(caps) >= max(3, len(words) * 0.6):
        add(-12, "viết hoa cả câu (trông như spam)")
    elif 1 <= len(caps) <= 2 and any(not w.isupper() for w in words):
        add(4, "nhấn 1–2 từ viết hoa")
    if "!!" in t or "??" in t:
        add(-8, "dấu câu lặp")
    if any(_has(g, low) for g in GENERIC):
        add(-12, "kiểu bản tin chung chung")
    return {"score": max(0, min(100, pts)), "reasons": why}


def score_titles(title_options: list[dict], keywords: list[str] | None = None) -> list[dict]:
    return [score_title(o.get("title", ""), keywords) for o in title_options]


def title_style(settings=None) -> str:
    from ..config import get_settings

    v = getattr(settings or get_settings(), "title_style", "giat_tit")
    return v if v in STYLES else "giat_tit"


def duration_note(settings=None) -> str:
    """Prompt gốc (prompts/youtube_script_10min.md, có test khớp spec) viết cho video 10 phút; chủ kênh muốn bài dài hơn
    (30/11/2026: "bài luận dài 15 - 20 phút đọc") → ghi đè độ dài và giãn nhịp giữ chân theo tỉ lệ."""
    from ..config import get_settings

    s = settings or get_settings()
    lo, hi, t = float(s.duration_min_seconds), float(s.duration_max_seconds), float(s.duration_target_seconds)
    if t <= 720:
        return ""
    def n(x: float) -> str:
        return f"{int(x):,}".replace(",", ".")

    wl, wh, wt = n(lo * 2.42), n(hi * 2.42), n(t * 2.42)
    tm = f"{t / 60:.1f}".replace(".", ",")
    return f"""

## ĐỘ DÀI BÀI LUẬN (chủ kênh yêu cầu — ưu tiên hơn mọi chỗ nói "10 phút" / "11 phút" ở trên)
Bài luận dài {lo / 60:.0f}–{hi / 60:.0f} phút đọc, nhắm khoảng {tm} phút: spoken_script khoảng {wl}–{wh} từ tiếng Việt
(nhắm {wt} từ). Các mốc nhịp giữ chân ở trên kéo giãn theo tỉ lệ (mở đầu vẫn ≤ 30 giây). Độ dài đến từ NHIỀU luận
điểm hơn — 5–7 luận điểm, mỗi luận điểm có ví dụ đời thường, phản biện, tác động tới người xem — không kéo dài một ý, không
lặp câu. Thêm 1–2 lần "đổi góc nhìn" và 4–6 vòng lặp tò mò được đóng ở phần sau."""


def script_note(settings=None) -> str:
    base = SCRIPT_NOTE if title_style(settings) == "giat_tit" else BALANCED_NOTE
    return base + duration_note(settings)


def apply_title_pick(out: dict, keywords: list[str] | None = None, settings=None) -> dict:
    """Ghi điểm từng tiêu đề vào out['title_scores']; chế độ giật tít → chọn tiêu đề điểm cao nhất (hoà thì giữ lựa chọn
    của Biên kịch). Trả bản sao, không sửa dict gốc."""
    opts = out.get("title_options") or []
    if not opts:
        return out
    scores = score_titles(opts, keywords)
    res = {**out, "title_scores": scores}
    banned = set(out.get("title_violations") or [])  # tiêu đề vi phạm luật kênh: không được chọn
    for i in banned:
        if i < len(scores):
            scores[i] = {"score": 0, "reasons": ["vi phạm luật kênh — không dùng"]}
            res["title_scores"] = scores
    if title_style(settings) == "giat_tit" and not out.get("title_locked"):  # tiêu đề chủ kênh tự đặt: không đổi
        cur = int(out.get("selected_title_index") or 0)
        cur = cur if 0 <= cur < len(opts) else 0
        allowed = [i for i in range(len(opts)) if i not in banned] or list(range(len(opts)))
        best = max(allowed, key=lambda i: (scores[i]["score"], i == cur))
        if scores[best]["score"] > scores[cur]["score"]:
            res["selected_title_index"] = best
            res["title_pick_note"] = (f"Tự chọn tiêu đề {best + 1} ({scores[best]['score']} điểm) thay tiêu đề "
                                      f"{cur + 1} ({scores[cur]['score']} điểm)")
    return res
