"""Storyboard tự động từ audio timeline: cảnh 3–9 giây (nhịp cắt cảnh của video tin tức), mỗi cảnh có nền chuyển động
(video B-roll / ảnh hợp quyền / đồ họa nội bộ) và lớp chữ phủ theo kế hoạch của Phòng Đạo diễn hình ảnh."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .ranker import strip_accents

MIN_S, TARGET_S, MAX_S = 3.0, 5.5, 9.0
SPLIT_S = 7.0  # cảnh dài hơn MAX_S được chia thành các đoạn ≤ 7 giây
# Mở đầu (45 giây đầu) cắt cảnh nhanh hơn: người xem quyết định ở lại hay bấm đi trong vài chục giây đầu
HOOK_S, HOOK_TARGET_S, HOOK_MAX_S, HOOK_SPLIT_S = 45.0, 3.5, 5.0, 3.5


def _limits(t: float) -> tuple[float, float, float]:
    """(target, max, split) theo thời điểm bắt đầu cảnh."""
    return (HOOK_TARGET_S, HOOK_MAX_S, HOOK_SPLIT_S) if t < HOOK_S else (TARGET_S, MAX_S, SPLIT_S)


@dataclass
class SceneSpec:
    idx: int
    start: float
    end: float
    segment_keys: list[str]
    text: str
    visual_type: str = "narration"
    asset_ids: list[str] = field(default_factory=list)
    claim_ids: list[str] = field(default_factory=list)
    payload: dict = field(default_factory=dict)


def group_segments(segments: list[dict], total: float) -> list[SceneSpec]:
    groups: list[list[dict]] = []
    cur: list[dict] = []
    for s in segments:
        dur_cur = (cur[-1]["end"] - cur[0]["start"]) if cur else 0
        seg_d = s["end"] - s["start"]
        new_par = bool(cur) and s["paragraph_idx"] != cur[-1]["paragraph_idx"]
        target, mx, _ = _limits(cur[0]["start"] if cur else s["start"])
        # vùng mở đầu: chỉ ngắt khi cảnh hiện tại đã đủ 3 giây (cảnh luôn 3–9 giây)
        overflow = dur_cur + seg_d > mx and (dur_cur >= MIN_S or mx >= MAX_S)
        if cur and (overflow or (dur_cur >= target) or (new_par and dur_cur >= MIN_S)):
            groups.append(cur)
            cur = []
        cur.append(s)
    if cur:
        groups.append(cur)
    scenes: list[SceneSpec] = []
    for g in groups:
        scenes.append(SceneSpec(0, g[0]["start"], g[-1]["end"], [x["segment_key"] for x in g], " ".join(x["text"] for x in g)))
    # phủ kín timeline: start cảnh sau = end cảnh trước (bao cả khoảng nghỉ)
    for i, sc in enumerate(scenes):
        sc.start = 0.0 if i == 0 else scenes[i - 1].end
        sc.end = scenes[i + 1].start if i + 1 < len(scenes) else total
    # tách cảnh > 12s (segment dài) thành nhiều cảnh ≤ 10s
    out: list[SceneSpec] = []
    for sc in scenes:
        d = sc.end - sc.start
        _, mx, split = _limits(sc.start)
        if d > mx:
            n = max(1, min(math.ceil(d / split), math.floor(d / MIN_S)))  # mỗi phần vẫn ≥ 3 giây
            step = d / n
            for k in range(n):
                part = SceneSpec(0, sc.start + k * step, sc.start + (k + 1) * step, sc.segment_keys, sc.text)
                part.payload["part"] = f"{k + 1}/{n}"
                out.append(part)
        else:
            out.append(sc)
    # gộp cảnh < 4s vào cảnh trước nếu không vượt 12s
    merged: list[SceneSpec] = []
    for sc in out:
        _, mx, _ = _limits(merged[-1].start if merged else sc.start)
        if merged and (sc.end - sc.start) < MIN_S and (sc.end - merged[-1].start) <= max(mx, MAX_S):
            merged[-1].end = sc.end
            merged[-1].segment_keys += [k for k in sc.segment_keys if k not in merged[-1].segment_keys]
            merged[-1].text += " " + sc.text
        else:
            merged.append(sc)
    for i, sc in enumerate(merged):
        sc.idx = i
    return merged


def chapter_title(text: str, max_words: int = 7) -> str:
    first = re.split(r"(?<=[.!?…:])\s+", text.strip())[0]
    w = first.split()[:max_words]
    return " ".join(w).rstrip(" ,;:.") + ("…" if len(first.split()) > max_words else "")


def key_sentence(text: str, max_words: int = 26) -> str:
    sents = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text) if s.strip()]
    best = max(sents, key=lambda s: (len(s.split()) <= max_words, -abs(len(s.split()) - 16))) if sents else text
    w = best.split()
    return " ".join(w[:max_words]) + ("…" if len(w) > max_words else "")


def assign_visuals(scenes: list[SceneSpec], *, claim_map: list[dict], claims: dict[str, dict], title: str,
                   photo_assets: list[dict], has_timeline: bool, pillar: str) -> list[SceneSpec]:
    """Gán kiểu cảnh. Mỗi cảnh: asset_id (ảnh hợp quyền) hoặc đồ họa nội bộ."""
    excerpt_to_claim = [(strip_accents(e["relevant_script_excerpt"])[:80], e["claim_id"]) for e in claim_map]
    used_claims: set[str] = set()
    photo_i = 0
    photo_uses: dict[str, int] = {}
    last_photo_idx = -99
    max_uses = 3
    used_types = {"formula": False, "timeline": False, "pros_cons": False}
    last_type = None
    for sc in scenes:
        t = strip_accents(sc.text)
        claim_here = next((cid for ex, cid in excerpt_to_claim if ex and ex[:50] in t and cid not in used_claims), None)
        if sc.idx == 0:
            sc.visual_type, sc.payload["title"] = "title", title
        elif claim_here and claim_here in claims:
            sc.visual_type = "fact"
            sc.claim_ids = [claim_here]
            used_claims.add(claim_here)
        elif "phep tinh vi du" in t and not used_types["formula"]:
            sc.visual_type = "formula"
            used_types["formula"] = True
        elif has_timeline and not used_types["timeline"] and ("ba moc" in t or "thoi han" in t or "ngay ket thuc" in t):
            sc.visual_type = "timeline"
            used_types["timeline"] = True
        elif not used_types["pros_cons"] and ("phe ung ho" in t or "kich ban" in t):
            sc.visual_type = "pros_cons"
            used_types["pros_cons"] = True
        elif sc.text.strip().endswith("?") and last_type != "question":
            sc.visual_type = "question"
        elif (photo_assets and sc.idx - last_photo_idx >= max(2, 8 // len(photo_assets))
              and any(photo_uses.get(x["id"], 0) < max_uses for x in photo_assets)):
            # luân phiên ảnh, mỗi ảnh tối đa 3 lần, giãn cách để tránh lặp khung hình
            a = min(photo_assets, key=lambda x: photo_uses.get(x["id"], 0))
            photo_uses[a["id"]] = photo_uses.get(a["id"], 0) + 1
            last_photo_idx = sc.idx
            sc.visual_type = "photo"
            sc.asset_ids = [a["id"]]
        else:
            sc.visual_type = "narration"
        last_type = sc.visual_type
        sc.payload.setdefault("caption", key_sentence(sc.text))
    if len(scenes) > 2:
        scenes[-1].visual_type = "credits"
    return scenes


# ------------------------------------------------------------------ nền + lớp phủ theo kế hoạch cảnh quay

MAX_USES = {"video": 2, "image": 1}  # video dùng lại tối đa 2 lần (đoạn khác + khung cắt khác), ảnh tĩnh 1 lần
NO_REPEAT_WINDOW = 8  # cùng một tư liệu không xuất hiện lại trong 8 cảnh liền


def special_kind(sc: SceneSpec, *, excerpt_to_claim: list[tuple[str, str]], claims: dict[str, dict], used: dict,
                 has_timeline: bool) -> tuple[str | None, str | None]:
    """Cảnh đồ họa dữ kiện có sẵn (ưu tiên hơn kế hoạch): thẻ dữ kiện/số liệu theo claim, phép tính, timeline, lợi ích/rủi ro."""
    t = strip_accents(sc.text)
    claim = next((cid for ex, cid in excerpt_to_claim if ex and ex[:50] in t and cid not in used["claims"]), None)
    if claim and claim in claims:
        used["claims"].add(claim)
        c = claims[claim]
        return ("stat" if c.get("value") and re.search(r"\d", str(c["value"])) else "fact"), claim
    if "phep tinh vi du" in t and not used["formula"]:
        used["formula"] = True
        return "formula", None
    if has_timeline and not used["timeline"] and ("ba moc" in t or "thoi han" in t or "ngay ket thuc" in t):
        used["timeline"] = True
        return "timeline", None
    if not used["pros_cons"] and ("phe ung ho" in t or "kich ban" in t):
        used["pros_cons"] = True
        return "pros_cons", None
    return None, None


def pick_background(idx: int, query: str | None, assets: list[dict], by_query: dict[str, list[str]], uses: dict[str, int],
                    last_seen: dict[str, int], prev_id: str | None = None, near: dict[str, set[str]] | None = None,
                    score=None) -> dict | None:
    """Chọn tư liệu cho cảnh: đúng từ khoá trước, rồi tư liệu ít dùng nhất; không lặp trong NO_REPEAT_WINDOW cảnh.
    Ưu tiên tư liệu chưa lên hình ở video gần đây của kênh (a["recent"]) và không giống hình cảnh liền trước (near).
    score(asset) (tuỳ chọn, director/semantic.py): điểm khớp nghĩa CLIP giữa hình và mô tả cảnh — tư liệu khớp hơn thắng
    (làm tròn theo bậc 0,03 để chênh lệch nhỏ vẫn nhường cho tư liệu ít dùng)."""
    by_id = {a["id"]: a for a in assets}
    near = near or {}
    similar_prev = near.get(prev_id or "", set()) | ({prev_id} if prev_id else set())

    def ok(a):
        return uses.get(a["id"], 0) < MAX_USES.get(a["media_type"], 1) and idx - last_seen.get(a["id"], -99) > NO_REPEAT_WINDOW

    from .visual_variety import relevance

    def sem(a):
        try:
            return round(float(score(a)) / 0.03) if score is not None and query else 0
        except Exception:  # noqa: BLE001 — chấm CLIP lỗi: bỏ qua tiêu chí này
            return 0

    def rank(a):  # đúng chủ đề cảnh trước, khớp nghĩa (CLIP), rồi ít dùng, chưa lên hình ở video cũ, video trước ảnh
        return (a["id"] in similar_prev, -min(2, relevance(query, a.get("tags"))), -sem(a), uses.get(a["id"], 0),
                bool(a.get("recent")), a["media_type"] != "video")

    cands = [by_id[i] for i in by_query.get(query or "", []) if i in by_id and ok(by_id[i])]
    cands = [a for a in cands if a["id"] not in similar_prev] or cands
    if not cands:
        cands = [a for a in assets if ok(a)]
    if not cands:  # thiếu tư liệu: cho dùng lại (đoạn khác của clip, khung cắt khác), vẫn tránh lặp trong cửa sổ cảnh liền nhau
        cands = [a for a in assets if idx - last_seen.get(a["id"], -99) > min(NO_REPEAT_WINDOW, max(1, len(assets) - 1))]
    if not cands:
        cands = [a for a in assets if last_seen.get(a["id"], -99) != idx - 1]
    if not cands:
        return None
    a = min(cands, key=rank)
    uses[a["id"]] = uses.get(a["id"], 0) + 1
    last_seen[a["id"]] = idx
    return a


REFRAMES = ("center", "left", "right", "top")


def reframe_for(use_no: int) -> str | None:
    """Lần dùng thứ 2 trở đi của cùng một tư liệu: cắt cận một vùng khác của khung hình để trông như cảnh quay khác."""
    return None if use_no <= 1 else REFRAMES[(use_no - 2) % len(REFRAMES)]
