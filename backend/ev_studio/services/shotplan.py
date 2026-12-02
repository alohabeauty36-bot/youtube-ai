"""Phòng Đạo diễn hình ảnh: lên danh sách cảnh quay cho từng cảnh của video.

Mỗi cảnh (3–9 giây) nhận: loại cảnh, từ khoá tiếng Anh để tìm video/ảnh trong kho tư liệu (Pixabay, Pexels, Wikimedia, thư viện
chủ kênh), một câu chữ nhấn mạnh ngắn hiện trên màn hình, và (nếu có) số liệu lấy từ claim ĐÃ XÁC MINH.
- Có Claude (qua bộ não phòng ban, model rẻ): một lần gọi cho cả video, kết quả được kiểm tra lại từng cảnh.
- Không có Claude / DEMO / kết quả sai: dùng từ điển chủ đề xe điện (miễn phí).
Số liệu trên màn hình KHÔNG BAO GIỜ do AI tự viết: chỉ lấy từ trường value/unit của claim đã xác minh.
"""
from __future__ import annotations

import json
import logging
import math
import re
from typing import Any

from pydantic import BaseModel, Field

from .ranker import strip_accents

log = logging.getLogger(__name__)
KINDS = ("broll", "keypoint", "question", "stat")

# (mẫu trong lời đọc đã bỏ dấu, các từ khoá tiếng Anh cho kho tư liệu — xoay vòng để cảnh cùng chủ đề không cùng một hình)
TOPICS: list[tuple[str, tuple[str, ...]]] = [
    (r"tram sac|sac nhanh|cong sac|tru sac|cay sac|sac dien|\bsac\b",
     ("electric car charging station", "hand plugging ev charger", "charging cable close up", "ev charging station night",
      "row of ev chargers parking", "charging port electric car")),
    (r"\bpin\b|battery|kwh|ki lo oat|dung luong",
     ("electric vehicle battery", "battery cells factory", "battery pack technology", "battery level indicator screen")),
    (r"xe may dien|xe ga dien|xe hai banh",
     ("electric scooter city street", "scooter rider traffic asia", "motorbike parking street", "electric scooter charging")),
    (r"chung cu|bai do|ham xe|gara",
     ("underground parking garage cars", "apartment building parking lot", "car park ramp", "residential building aerial")),
    (r"nha may|san xuat|day chuyen|lap rap",
     ("car factory assembly line", "industrial robot arm welding", "factory workers production line", "car body painting robot")),
    (r"chinh sach|quy dinh|nghi dinh|thong tu|chinh phu|bo cong thuong|le phi|thue",
     ("government policy documents meeting", "signing documents desk", "conference room meeting", "stamp official document")),
    (r"thi truong|doanh so|canh tranh|hang xe|dai ly|showroom",
     ("car dealership showroom", "new cars parked row", "stock market chart screen", "salesman handing car keys")),
    (r"gia ban|chi phi|tien|tiet kiem|hoa don|uu dai|giam gia|tra gop|khuyen mai",
     ("calculator money saving", "counting cash hands", "wallet money coins", "paying bill smartphone")),
    (r"xang|dau|cay xang|nhien lieu",
     ("gas station fuel pump", "refueling car nozzle", "fuel price sign", "oil refinery")),
    (r"khi thai|o nhiem|moi truong|carbon|xanh",
     ("city air pollution traffic", "exhaust smoke car", "green forest aerial", "smog city skyline")),
    (r"bao duong|sua chua|bao hanh|ky thuat vien",
     ("car mechanic workshop", "mechanic checking engine", "car lift service garage", "technician tablet diagnostics")),
    (r"luoi dien|dien nang|nang luong|mat troi|dien luc",
     ("power grid electricity lines", "solar panels field", "electric substation", "wind turbines landscape")),
    (r"ung dung|app|dien thoai|phan mem|cap nhat",
     ("smartphone app car", "hand scrolling smartphone", "car touchscreen dashboard", "phone map navigation")),
    (r"duong dai|cao toc|hanh trinh|di tinh|quang duong|\bkm\b|ki lo met",
     ("car driving highway", "road trip mountain road", "highway aerial view", "driver hands steering wheel")),
    (r"thanh pho|noi do|giao thong|ket xe|un tac|pho",
     ("city traffic motorbikes", "traffic jam rush hour", "busy intersection aerial", "city street night traffic")),
    (r"gia dinh|tre em|nguoi dung|chu xe|khach hang|nguoi mua",
     ("family car ownership", "family loading car trunk", "couple buying car", "woman driving car smiling")),
    (r"tuong lai|xu huong|cong nghe|tu lai|thong minh",
     ("futuristic electric car technology", "self driving car sensors", "digital technology abstract", "futuristic city night")),
    (r"an toan|tai nan|chay no|phong chay",
     ("car safety test", "fire truck emergency", "car crash test dummy", "firefighter extinguisher")),
    # ô tô nói chung — để CUỐI: chủ đề cụ thể hơn (trạm sạc, pin, showroom…) thắng khi số lần nhắc bằng nhau
    (r"\bo to\b|\boto\b|xe hoi|xe con\b|sedan|\bsuv\b|ban tai|hatchback|crossover|\bmpv\b|xe bon banh|xe 4 banh|\bvf ?\d|vinfast|"
     r"toyota|hyundai|\bkia\b|mazda|mercedes|\bbmw\b|\bbyd\b|tesla|\bford\b|mitsubishi|\bxe dien\b|\bxe\b",
     ("car driving city street", "electric car driving road", "suv driving highway", "new car showroom", "car interior dashboard",
      "sedan parked street", "car headlights night", "car wheel close up", "cars traffic road aerial", "driver hands steering wheel",
      "electric car parked", "car rear lights city")),
]
# từ khoá hình (tiếng Anh) cho từng chủ đề — dùng để kiểm tra kế hoạch/tư liệu có đúng chủ đề tin không
TOPIC_TAGS: list[tuple[str, ...]] = [
    ("charging", "charger", "charge", "station", "plug", "cable"), ("battery", "batteries", "cell", "cells"),
    ("scooter", "motorbike", "motorcycle", "moped", "bike"), ("parking", "garage", "apartment", "building"),
    ("factory", "assembly", "robot", "production", "manufacturing"), ("government", "documents", "meeting", "signing", "office"),
    ("dealership", "showroom", "cars", "car", "dealer"), ("money", "cash", "calculator", "wallet", "coins", "bill"),
    ("gas", "fuel", "petrol", "pump", "refueling"), ("pollution", "smog", "exhaust", "forest", "environment"),
    ("mechanic", "repair", "workshop", "engine", "garage"), ("grid", "electricity", "solar", "power", "turbines"),
    ("smartphone", "phone", "app", "touchscreen", "screen"), ("highway", "road", "driving", "trip", "steering"),
    ("traffic", "street", "city", "motorbikes", "intersection"), ("family", "couple", "people", "woman", "man"),
    ("futuristic", "technology", "self", "digital", "sensors"), ("safety", "crash", "fire", "firefighter", "emergency"),
    ("car", "cars", "suv", "sedan", "vehicle", "automobile", "auto", "driving", "wheel", "headlights", "dashboard"),
]
CAR_TOPIC = len(TOPICS) - 1


def topic_counts(text: str) -> dict[int, int]:
    t = strip_accents((text or "").lower())
    return {i: n for i, (pat, _) in enumerate(TOPICS) if (n := len(re.findall(pat, t)))}


def main_subject(texts: list[str], title: str = "") -> int | None:
    """Chủ đề hình ảnh chính của cả video (vd. ô tô): chủ đề được nhắc nhiều nhất trong lời đọc + tiêu đề (tiêu đề ×3)."""
    total: dict[int, int] = {}
    for tx in texts:
        for i, n in topic_counts(tx).items():
            total[i] = total.get(i, 0) + n
    for i, n in topic_counts(title).items():
        total[i] = total.get(i, 0) + 3 * n
    if not total:
        return None
    best = max(total, key=lambda i: (total[i], -i))
    return best if total[best] >= 2 else None


def query_words(q: str) -> set[str]:
    stop = {"a", "an", "the", "of", "and", "in", "on", "at", "with", "close", "up", "view", "aerial", "night", "wide", "shot",
            "slow", "motion", "time", "lapse", "detail", "people", "interior", "sunset"}
    return {w.rstrip("s") if len(w) > 3 else w for w in re.findall(r"[a-z]+", (q or "").lower()) if w not in stop}


def on_topic(q: str, topic: int | None) -> bool:
    if topic is None:
        return True
    tags = {w.rstrip("s") if len(w) > 3 else w for w in TOPIC_TAGS[topic]}
    return bool(query_words(q) & tags)

GENERIC = ["electric car driving road", "electric car charging cable", "modern car interior dashboard", "aerial highway traffic",
           "city street cars night", "electric suv exterior", "hand plugging ev charger", "car driving countryside road"]


CHUNK = 36  # số cảnh mỗi lần gọi Phòng Đạo diễn (~6.000 token đầu ra)


class ShotLLM(BaseModel):
    idx: int
    kind: str = "broll"
    query_en: str = ""
    overlay_vi: str = ""
    image_prompt_en: str = ""
    claim_id: str | None = None
    shot: str = ""             # cỡ cảnh: wide | medium | close | detail | aerial (director/grammar.py)
    slide: dict | None = None  # chỉ video kiểu giải thích (media/explainer.py)
    cartoon: bool = False      # kiểu giải thích: cảnh vẽ tranh hoạt hình chibi


class ShotPlanLLM(BaseModel):
    shots: list[ShotLLM] = Field(default_factory=list)


SYSTEM = """Bạn là ĐẠO DIỄN HÌNH ẢNH cho video YouTube bình luận tin xe điện tiếng Việt (dài, giọng đọc AI).
Với mỗi cảnh (đoạn lời đọc 3–9 giây), chọn hình ảnh minh họa có thật trong kho video/ảnh miễn phí (Pixabay, Pexels, Wikimedia).

Trả về DUY NHẤT JSON: {"shots": [{"idx": 0, "kind": "broll|keypoint|question|stat", "shot": "wide|medium|close|detail|aerial",
"query_en": "...", "overlay_vi": "...", "image_prompt_en": "...", "claim_id": null}]}, đủ MỌI idx được cho.
- shot (NGỮ PHÁP CẢNH QUAY như đạo diễn thật): cảnh đầu mỗi ý/đoạn mới = wide hoặc aerial (thiết lập bối cảnh), rồi đi dần
  vào medium → close/detail khi lời đọc nói tới chi tiết; KHÔNG để 2 cảnh liền nhau cùng cỡ cảnh trên cùng chủ thể (cắt nhảy).
  Ghi cỡ cảnh vào query_en khi hợp lý ("aerial view of ...", "close up of ...", "wide shot ...").
- query_en: 2–5 từ tiếng Anh, mô tả cảnh quay CỤ THỂ, quay được (vd "ev charging station night", "hand holding smartphone
  app", "car dealership showroom"). Không tên thương hiệu, không người nổi tiếng, không chữ. Cảnh liền nhau không trùng query.
  ĐÚNG CHỦ ĐỀ: hình phải minh họa đúng thứ lời đọc đang nói. Có `main_visual_subject` (chủ đề video nói nhiều nhất, vd. ô tô)
  thì ≥ 60% cảnh phải có chủ thể đó trong hình (query chứa một từ trong must_show), kể cả cảnh lời đọc nói chung chung;
  không dùng cảnh trừu tượng (bầu trời, hoa, văn phòng) khi có thể quay chủ thể chính.
  CHỐNG LẶP HÌNH: một query_en dùng cho TỐI ĐA 2 cảnh trong cả video. Cùng ý lặp lại thì đổi chủ thể / góc máy / bối cảnh
  (cận cảnh tay cắm sạc → toàn cảnh trạm sạc ban đêm → flycam bãi đỗ). Số query khác nhau ≥ 60% số cảnh.
- kind: broll (mặc định, chỉ hình + phụ đề) | keypoint (hiện câu nhấn mạnh) | question (câu hỏi mở cho người xem) |
  stat (chỉ khi cảnh nhắc đúng một claim có số liệu trong CLAIMS; ghi claim_id). Khoảng 1/3 số cảnh là keypoint.
- overlay_vi: 3–9 từ tiếng Việt có dấu, tóm ý chính của cảnh, KHÔNG thêm số liệu hay dữ kiện không có trong lời đọc.
- image_prompt_en: 12–30 từ tiếng Anh mô tả một bức ảnh minh họa chung (dùng khi kho video không có cảnh phù hợp):
  bối cảnh, ánh sáng, góc máy. KHÔNG thương hiệu, KHÔNG mẫu xe cụ thể, KHÔNG người có thể nhận ra, KHÔNG chữ/số.
Không bịa số. Không chèn lời bình ngoài nội dung lời đọc.
Kịch bản dài được gửi thành nhiều phần ("part": "2/5"): chỉ trả các cảnh của phần này (đủ mọi idx được cho); KHÔNG dùng lại
query_en có trong "queries_used_earlier" (hình phần trước đã dùng) trừ khi bắt buộc."""


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


_TRAIL = {"và", "của", "là", "có", "cho", "với", "một", "những", "các", "khi", "thì", "mà", "được", "này", "đó", "để", "đến",
          "từ", "tại", "ở", "về", "trong", "trên", "dưới", "sau", "trước", "hay", "hoặc", "nhưng", "vì", "nên", "rằng", "như"}


def overlay_phrase(text: str, max_words: int = 10) -> str:
    """Câu chữ nhấn trên màn hình: ưu tiên câu có số liệu; lấy vế gọn nhất ≤ max_words từ, không bỏ lửng bằng "…",
    không kết thúc bằng từ nối; viết hoa chữ đầu."""
    sents = [x.strip() for x in re.split(r"(?<=[.!?…])\s+", text) if x.strip()]
    best = next((x for x in sents if re.search(r"\d", x)), sents[0] if sents else text)
    clauses = [c.strip() for c in re.split(r"[,;:—–]\s+", best) if c.strip()]
    good = [c for c in clauses if 3 <= len(c.split()) <= max_words]
    clause = (max(good, key=lambda c: (bool(re.search(r"\d", c)), len(c.split()))) if good else clauses[0] if clauses else best)
    w = clause.split()[:max_words]
    while len(w) > 3 and w[-1].lower().strip(",.;:!?…") in _TRAIL:
        w = w[:-1]
    out = " ".join(w).strip(" ,.;:!…")
    return out[:1].upper() + out[1:] if out else out


def heuristic_query(text: str, recent: list[str], k: int, counts: dict[str, int] | None = None,
                    main: int | None = None) -> str:
    """Từ khoá theo chủ đề lời đọc; cùng chủ đề lặp lại thì xoay sang biến thể ít dùng nhất (khác hình). Cảnh không nhắc chủ
    đề nào → dùng chủ đề CHÍNH của cả video (vd. video nói nhiều về ô tô → hình ô tô), không dùng hình chung chung."""
    counts = counts if counts is not None else {}
    scored = sorted(((n, i) for i, n in topic_counts(text).items()), key=lambda x: (-x[0], x[1]))
    groups = [TOPICS[i][1] for _, i in scored]
    if main is not None and main not in [i for _, i in scored]:
        groups.append(TOPICS[main][1])
    for qs in groups:
        options = [q for q in qs if q not in recent[-3:]]
        if options:
            return min(options, key=lambda q: (counts.get(q, 0), qs.index(q)))
    for i in range(len(GENERIC)):
        q = GENERIC[(k + i) % len(GENERIC)]
        if q not in recent[-3:]:
            return q
    return GENERIC[k % len(GENERIC)]


def heuristic_plan(scenes: list[dict], stat_claims: dict[str, dict], main: int | None = None) -> list[dict]:
    plan, recent, counts = [], [], {}
    for k, sc in enumerate(scenes):
        q = heuristic_query(sc["text"], recent, k, counts, main)
        recent.append(q)
        counts[q] = counts.get(q, 0) + 1
        t = strip_accents(sc["text"])
        claim = next((cid for cid, c in stat_claims.items() if c.get("_excerpt") and c["_excerpt"] in t), None)
        kind = "stat" if claim else "question" if sc["text"].strip().endswith("?") else "keypoint" if k % 3 == 1 else "broll"
        plan.append({"idx": sc["idx"], "kind": kind, "query_en": q, "overlay_vi": overlay_phrase(sc["text"]),
                     "claim_id": claim, "source": "heuristic"})
    return plan


def _valid_query(q: str) -> bool:
    return bool(q) and q.isascii() and 1 <= len(q.split()) <= 6 and not re.search(r"\d{3,}", q)


def validate_llm_plan(raw: dict, scenes: list[dict], stat_claims: dict[str, dict], main: int | None = None) -> list[dict]:
    """Giữ cảnh hợp lệ từ Claude; cảnh thiếu/sai → dùng từ điển. claim_id phải là claim có số liệu đã xác minh.
    Cảnh nói về một chủ đề (vd. ô tô) mà từ khoá Claude chọn lạc đề (không có hình chủ đề đó) → dùng từ khoá theo chủ đề."""
    fallback = {p["idx"]: p for p in heuristic_plan(scenes, stat_claims, main)}
    got = {s.idx: s for s in ShotPlanLLM.model_validate(raw).shots}
    out, recent = [], []
    for sc in scenes:
        s = got.get(sc["idx"])
        fb = fallback[sc["idx"]]
        if s is None:
            out.append(fb)
            recent.append(fb["query_en"])
            continue
        q = _clean(s.query_en).lower()
        q = q if _valid_query(q) and q not in recent[-2:] else fb["query_en"]
        tops = topic_counts(sc["text"])
        need = max(tops, key=lambda i: (tops[i], -i)) if tops else main
        if need is not None and not on_topic(q, need) and not (main is not None and on_topic(q, main)):
            q = fb["query_en"]  # lạc đề so với lời đọc / chủ đề chính của video
        kind = s.kind if s.kind in KINDS else "broll"
        claim = s.claim_id if s.claim_id in stat_claims else None
        if kind == "stat" and not claim:
            kind = "keypoint"
        ov = _clean(s.overlay_vi)
        if not ov or len(ov.split()) > 12 or re.search(r"\d", ov) and not re.search(r"\d", sc["text"]):
            ov = fb["overlay_vi"]  # không cho chữ trên màn hình có số mà lời đọc không có
        ip = _clean(s.image_prompt_en)
        if not (ip.isascii() and 5 <= len(ip.split()) <= 45) or re.search(r"\d", ip):
            ip = ""
        row = {"idx": sc["idx"], "kind": kind, "query_en": q, "overlay_vi": ov, "claim_id": claim, "source": "llm",
               "image_prompt_en": ip}
        if (s.shot or "").strip().lower() in ("wide", "medium", "close", "detail", "aerial"):
            row["shot"] = s.shot.strip().lower()
        if s.cartoon and ip:
            row["cartoon"] = True
        if s.slide:
            from .media.explainer import validate_slide

            sl = validate_slide(s.slide, sc["text"])
            if sl:
                row["slide"] = sl
        out.append(row)
        recent.append(q)
    return out


def plan_shots(scenes: list[dict], *, claims: list[dict], claim_map: list[dict], title: str, pillar: str,
               brain: Any = None, story_id: str | None = None, explainer: bool = False) -> list[dict]:
    """scenes: [{idx, text, start, end}]. claims: claim đã xác minh [{claim_key, text, value, unit}]."""
    excerpts = {e["claim_id"]: strip_accents(e.get("relevant_script_excerpt") or "")[:50] for e in claim_map}
    stat_claims = {c["claim_key"]: {**c, "_excerpt": excerpts.get(c["claim_key"], "")} for c in claims
                   if c.get("value") not in (None, "") and re.search(r"\d", str(c.get("value")))}
    from .visual_variety import diversify_queries

    main = main_subject([s["text"] for s in scenes], title)
    if brain is None:
        return diversify_queries(heuristic_plan(scenes, stat_claims, main))
    from ..agents.brain import Task

    subject = ({"main_visual_subject": {"example_queries": list(TOPICS[main][1][:6]), "must_show": list(TOPIC_TAGS[main][:5])}}
               if main is not None else {})
    extra = {}
    system = SYSTEM
    if explainer:  # video kiểu giải thích: Claude đề xuất luôn slide đồ họa cho ~1/4 số cảnh
        from .media.explainer import CARTOON_NOTE, ICONS, LLM_NOTE

        system = SYSTEM + LLM_NOTE + CARTOON_NOTE
        extra = {"icons_available": {k: v[3] for k, v in ICONS.items()}}
    claims_in = [{"claim_id": k, "text": v["text"], "value": v.get("value"), "unit": v.get("unit")} for k, v in stat_claims.items()]
    # Video 15–20 phút có ~190 cảnh × ~160 token mỗi cảnh ≈ 30.000 token đầu ra — một lần gọi sẽ bị cắt (max_tokens) mà vẫn
    # tính tiền rồi rơi về từ điển. → Lập kế hoạch theo LÔ CHUNK cảnh; lô sau biết các từ khoá đã dùng để không lặp hình.
    out: list[dict] = []
    used: list[str] = []
    n_parts = max(1, math.ceil(len(scenes) / CHUNK))
    stop = None
    for k in range(n_parts):
        part = scenes[k * CHUNK:(k + 1) * CHUNK]
        if stop is not None:
            out += heuristic_plan(part, stat_claims, main)
            continue
        user = json.dumps({"title": title, "pillar": pillar, **subject, **extra, "claims": claims_in,
                           "part": f"{k + 1}/{n_parts}" if n_parts > 1 else None,
                           "queries_used_earlier": list(dict.fromkeys(used))[-80:] if used else None,
                           "scenes": [{"idx": s_["idx"], "seconds": round(s_["end"] - s_["start"], 1), "narration": s_["text"]}
                                      for s_ in part]}, ensure_ascii=False)
        try:
            res, _usage = brain.ask(Task("dao_dien", system, user,
                                         lambda raw, part=part: validate_llm_plan(raw, part, stat_claims, main), None,
                                         query=title, story_id=story_id, max_tokens=min(16000, 1200 + 225 * len(part))))
        except Exception as e:  # noqa: BLE001 — lô này dùng từ điển; hết tiền / thiếu khoá → các lô sau cũng dùng từ điển
            log.info("Phòng Đạo diễn lô %d/%d dùng từ điển thay Claude: %s", k + 1, n_parts, e)
            res = heuristic_plan(part, stat_claims, main)
            if type(e).__name__ in ("BudgetExceeded", "BlockedByCredentials", "GateBlocked"):
                stop = e
        out += res
        used += [r["query_en"] for r in res]
    return diversify_queries(out)
