"""Chống lặp hình ảnh (chủ kênh 29/11/2026: "hình ảnh của các video phải không bị trùng lặp quá nhiều").

Ba tầng:
1. Trong kế hoạch cảnh quay: một từ khoá tìm tư liệu dùng cho tối đa MAX_SCENES_PER_QUERY cảnh; cảnh sau được đổi góc máy
   ("close up", "aerial view", "at night"…) → kho tư liệu trả về cảnh quay khác.
2. Giữa các video của kênh: tư liệu kho ảnh đã lên hình trong RECENT_DAYS ngày gần đây bị đẩy xuống cuối (chỉ dùng khi hết
   tư liệu mới), vì Pixabay/Pexels luôn trả cùng một nhóm kết quả đầu cho cùng từ khoá.
3. Theo nội dung khung hình: dHash 64 bit của ảnh / khung giữa video. Hai tư liệu khác link nhưng gần như cùng một hình
   (khoảng cách Hamming ≤ NEAR_BITS) chỉ giữ một; cảnh liền nhau không dùng hai hình gần giống nhau.

Kết quả đo được ghi vào `visual_report.json` + `contact_sheet.jpg` (dải ảnh mọi cảnh) để chủ kênh nhìn một lần là thấy lặp.
Chỉ để CẢNH BÁO — không chặn video (công tắc "Bỏ qua mọi kiểm tra").
"""
from __future__ import annotations

import json
import logging
import re
from datetime import timedelta
from pathlib import Path

log = logging.getLogger(__name__)

MAX_SCENES_PER_QUERY = 3
RECENT_DAYS = 21
NEAR_BITS = 6  # dHash 64 bit: ≤ 6 bit khác nhau ≈ cùng một hình (cắt/nén khác)
GOOD_SCORE = 70
ANGLES = ("close up", "aerial view", "at night", "wide shot", "detail", "people", "slow motion", "time lapse", "interior",
          "sunset")
SPECIAL = ("formula", "timeline", "pros_cons", "credits", "slide_bullets", "slide_compare", "slide_icons", "slide_stat",
           "end_screen", "flag", "slide_comment")  # slide đồ họa / cờ bay toàn màn hình: không tính vào độ đa dạng tư liệu


# ------------------------------------------------------------------ 1. từ khoá

def _with_angle(base: str, angle: str) -> str:
    words = [w for w in base.split() if w not in angle.split()]
    return " ".join(words[: max(1, 6 - len(angle.split()))] + angle.split())


def diversify_queries(plan: list[dict], max_per_query: int = MAX_SCENES_PER_QUERY) -> list[dict]:
    """Mỗi từ khoá tối đa N cảnh; cảnh thừa nhận biến thể có góc máy khác (không trùng biến thể đã dùng)."""
    count: dict[str, int] = {}
    out = []
    for p in plan:
        q = (p.get("query_en") or "").strip()
        if not q:
            out.append(p)
            continue
        new = q
        if count.get(q, 0) >= max_per_query:
            cands = [_with_angle(q, a) for a in ANGLES]
            new = next((c for c in cands if count.get(c, 0) < max_per_query), q)
        count[new] = count.get(new, 0) + 1
        out.append({**p, "query_en": new, "query_base": q} if new != q else p)
    return out


# ------------------------------------------------------------------ 2. tư liệu kênh đã dùng gần đây

def asset_key(source_url: str | None, local_path: str | None) -> str | None:
    """Định danh tư liệu dùng chung giữa các video: link trang nguồn (Pixabay/Pexels…), không có thì tên file kho đệm."""
    if source_url:
        return source_url.strip().rstrip("/").lower()
    if local_path:
        return Path(local_path).name.lower()
    return None


def recent_channel_usage(session, story, days: int = RECENT_DAYS) -> dict[str, int]:
    """{asset_key: số video khác đã dùng} — chỉ tính tư liệu THỰC SỰ lên hình (Scene.asset_ids) ở video khác trong N ngày."""
    from sqlalchemy import select

    from ..models import Asset, Scene, Story, now

    since = now() - timedelta(days=days)
    rows = session.execute(select(Scene.story_id, Scene.asset_ids).join(Story, Story.id == Scene.story_id)
                           .where(Scene.story_id != story.id, Story.created_at >= since)).all()
    ids_by_story: dict[str, set[str]] = {}
    for sid, ids in rows:
        ids_by_story.setdefault(sid, set()).update(ids or [])
    all_ids = {i for s in ids_by_story.values() for i in s}
    if not all_ids:
        return {}
    keys = {a.id: asset_key(a.source_url, a.local_path)
            for a in session.scalars(select(Asset).where(Asset.id.in_(all_ids), Asset.is_ai_generated.is_(False)))}
    out: dict[str, int] = {}
    for ids in ids_by_story.values():
        for k in {keys.get(i) for i in ids} - {None}:
            out[k] = out.get(k, 0) + 1
    return out


def prefer_fresh(found: list, recent: dict[str, int], want: int, have: int) -> list:
    """Chọn tư liệu chưa lên hình ở video gần đây trước. Không còn tư liệu mới và từ khoá chưa có gì → lấy 1 tư liệu cũ ít dùng nhất."""
    fresh = [f for f in found if asset_key(f.source_url, f.local_path) not in recent]
    pick = fresh[:want]
    if not pick and not have and found:
        pick = [min(found, key=lambda f: recent.get(asset_key(f.source_url, f.local_path) or "", 0))]
    return pick


# ------------------------------------------------------------------ đúng chủ đề

def relevance(query: str | None, desc: str | None) -> int:
    """Số từ khoá (đã bỏ góc máy/từ phụ) của truy vấn xuất hiện trong mô tả/tag của tư liệu (Pixabay tags, Pexels alt…)."""
    from .shotplan import query_words

    if not query or not desc:
        return 0
    return len(query_words(query) & query_words(desc))


def keep_relevant(found: list, query: str) -> list:
    """Bỏ tư liệu kho ảnh không khớp từ khoá (vd. tìm "car showroom" ra ảnh hoa). Không còn gì thì giữ kết quả đầu."""
    scored = [(relevance(query, f.scene_description), i, f) for i, f in enumerate(found)]
    good = [f for sc, i, f in sorted(scored, key=lambda x: (-x[0], x[1])) if sc > 0]
    return good or found[:1]


# ------------------------------------------------------------------ 3. dHash theo nội dung

def dhash_image(path: Path) -> int | None:
    try:
        from PIL import Image

        with Image.open(path) as im:
            g = im.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
            px = [g.getpixel((x, y)) for y in range(8) for x in range(9)]
    except Exception:  # noqa: BLE001
        return None
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def hamming(a: int | None, b: int | None) -> int:
    if a is None or b is None:
        return 64
    return bin(a ^ b).count("1")


class HashCache:
    """dHash lưu đệm theo (file, mtime, size) — video chỉ cắt khung một lần."""

    def __init__(self, path: Path | None):
        self.path = path
        self.data: dict[str, int] = {}
        if path and path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                self.data = {}
        self.dirty = False

    def get(self, file: Path, media_type: str, tmp_dir: Path) -> int | None:
        try:
            st = file.stat()
        except OSError:
            return None
        key = f"{file.resolve()}|{int(st.st_mtime)}|{st.st_size}"
        if key in self.data:
            return self.data[key]
        if media_type == "video":
            from . import renderer

            dur = renderer.video_duration(file) or 2.0
            still = renderer.still_from_video(file, max(0.0, dur / 2), tmp_dir / f"dh_{abs(hash(key)) % 10**10}.jpg")
            h = dhash_image(still) if still else None
            if still:
                still.unlink(missing_ok=True)
        else:
            h = dhash_image(file)
        if h is not None:
            self.data[key] = h
            self.dirty = True
        return h

    def save(self) -> None:
        if self.dirty and self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".part")
            tmp.write_text(json.dumps(self.data), encoding="utf-8")
            tmp.replace(self.path)


def drop_near_duplicates(assets: list[dict], max_bits: int = NEAR_BITS) -> tuple[list[dict], list[str]]:
    """Giữ một tư liệu trong mỗi nhóm gần giống (ưu tiên video, rồi tư liệu chưa dùng ở video gần đây). assets có khoá 'dhash'."""
    order = sorted(assets, key=lambda a: (bool(a.get("recent")), a.get("media_type") != "video"))
    kept, dropped = [], []
    for a in order:
        if a.get("dhash") is not None and any(hamming(a["dhash"], k.get("dhash")) <= max_bits for k in kept):
            dropped.append(a["id"])
        else:
            kept.append(a)
    keep_ids = {a["id"] for a in kept}
    return [a for a in assets if a["id"] in keep_ids], dropped


def near_map(assets: list[dict], max_bits: int = NEAR_BITS + 4) -> dict[str, set[str]]:
    """Cặp tư liệu trông giống nhau (ngưỡng rộng hơn) — để tránh đặt cạnh nhau."""
    out: dict[str, set[str]] = {}
    for i, a in enumerate(assets):
        for b in assets[i + 1:]:
            if hamming(a.get("dhash"), b.get("dhash")) <= max_bits:
                out.setdefault(a["id"], set()).add(b["id"])
                out.setdefault(b["id"], set()).add(a["id"])
    return out


# ------------------------------------------------------------------ đo + báo cáo

def report(rows: list[dict], *, recent: dict[str, int] | None = None, dropped_near: int = 0) -> dict:
    """rows: mỗi cảnh {idx, kind, bg_id (id tư liệu hoặc None), bg_key (link/khoá nguồn), graphic (đường dẫn nền đồ họa),
    dhash, start, end}. Điểm 0–100: số hình khác nhau / số cảnh (≥ 60% là trọn điểm), nhân hệ số % cảnh có tư liệu thật,
    % cảnh không trùng video gần đây, cảnh liền nhau không giống nhau."""
    recent = recent or {}
    body = [r for r in rows if r.get("kind") not in SPECIAL]
    n = max(1, len(body))
    visuals = [r.get("bg_id") or r.get("graphic") or f"none-{r['idx']}" for r in body]
    uses: dict[str, int] = {}
    for v in visuals:
        uses[v] = uses.get(v, 0) + 1
    unique = len(uses)
    footage = [r for r in body if r.get("bg_id")]
    adjacent = sum(1 for a, b in zip(body, body[1:])
                   if (a.get("bg_id") or a.get("graphic")) == (b.get("bg_id") or b.get("graphic"))
                   or hamming(a.get("dhash"), b.get("dhash")) <= NEAR_BITS)
    seen_before = [r for r in footage if r.get("bg_key") and r["bg_key"] in recent]
    last_time: dict[str, float] = {}
    min_gap = None
    for r in body:
        v = r.get("bg_id") or r.get("graphic")
        if v in last_time:
            g = r["start"] - last_time[v]
            min_gap = g if min_gap is None else min(min_gap, g)
        last_time[v] = r.get("end", r["start"])
    unique_ratio = unique / n
    footage_ratio = len(footage) / n
    fresh_ratio = 1 - (len(seen_before) / max(1, len(footage)))
    adj_ratio = 1 - adjacent / max(1, n - 1)
    # đủ 60% số cảnh là hình khác nhau = trọn điểm; thiếu tư liệu thật / dùng lại hình video cũ / cảnh liền nhau giống nhau thì trừ
    score = round(100 * min(1.0, unique_ratio / 0.6) * (0.7 + 0.3 * footage_ratio) * (0.7 + 0.3 * fresh_ratio)
                  * (0.8 + 0.2 * adj_ratio))
    notes = []
    if unique_ratio < 0.4:
        notes.append(f"Chỉ {unique} hình khác nhau cho {n} cảnh — nhập Pixabay key / bật ảnh AI để có thêm tư liệu.")
    if footage_ratio < 0.6:
        notes.append(f"{n - len(footage)} cảnh chỉ có nền đồ họa (thiếu video/ảnh thật).")
    if seen_before:
        notes.append(f"{len(seen_before)} cảnh dùng lại tư liệu đã lên hình ở video khác trong {RECENT_DAYS} ngày.")
    if adjacent:
        notes.append(f"{adjacent} cặp cảnh liền nhau trông giống nhau.")
    return {"score": max(0, min(100, score)), "good": score >= GOOD_SCORE, "scenes": len(rows), "body_scenes": n,
            "unique_visuals": unique, "unique_ratio": round(unique_ratio, 2), "footage_ratio": round(footage_ratio, 2),
            "max_reuse": max(uses.values()) if uses else 0, "adjacent_similar": adjacent,
            "reused_from_recent_videos": len(seen_before), "near_duplicates_dropped": dropped_near,
            "min_repeat_gap_s": round(min_gap, 1) if min_gap is not None else None, "notes": notes}


def contact_sheet(previews: list[Path], out: Path, flags: list[bool] | None = None, cols: int = 12) -> Path | None:
    """Dải ảnh mọi cảnh (mỗi ô 160×90). Ô viền đỏ = cảnh trùng/giống cảnh khác."""
    try:
        from PIL import Image, ImageDraw, ImageOps
    except ImportError:  # pragma: no cover
        return None
    if not previews:
        return None
    tw, th, pad = 160, 90, 4
    rows = (len(previews) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (tw + pad) + pad, rows * (th + pad) + pad), (12, 20, 33))
    d = ImageDraw.Draw(sheet)
    for i, p in enumerate(previews):
        x, y = pad + (i % cols) * (tw + pad), pad + (i // cols) * (th + pad)
        try:
            with Image.open(p) as im:
                tile = ImageOps.fit(im.convert("RGB"), (tw, th))
            sheet.paste(tile, (x, y))
        except Exception:  # noqa: BLE001
            d.rectangle([x, y, x + tw, y + th], fill=(40, 40, 40))
        if flags and i < len(flags) and flags[i]:
            d.rectangle([x, y, x + tw - 1, y + th - 1], outline=(231, 76, 60), width=4)
        d.text((x + 4, y + 2), str(i), fill=(255, 255, 255))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, "JPEG", quality=82)
    return out


def flags_for(rows: list[dict]) -> list[bool]:
    """Cảnh nào bị đánh dấu: cùng hình với cảnh khác trong vòng 8 cảnh, hoặc giống cảnh liền trước."""
    flags = []
    for i, r in enumerate(rows):
        v = r.get("bg_id") or r.get("graphic")
        bad = False
        if r.get("kind") not in SPECIAL and v:
            for j in range(max(0, i - 8), i):
                o = rows[j]
                if o.get("kind") in SPECIAL:
                    continue
                if (o.get("bg_id") or o.get("graphic")) == v or (j == i - 1 and hamming(o.get("dhash"), r.get("dhash")) <= NEAR_BITS):
                    bad = True
                    break
        flags.append(bad)
    return flags


def source_badge(text: str, publishers: list[str]) -> str | None:
    """Lời đọc dẫn nguồn ("theo VnExpress…", "VnExpress đưa tin") → nhãn "Theo VnExpress" trên màn hình (tăng độ tin)."""
    from .ranker import strip_accents

    t = strip_accents(text or "").lower()
    for p in publishers:
        if not p:
            continue
        pn = strip_accents(p).lower()
        if re.search(r"\b" + re.escape(pn) + r"\b", t):
            return f"Theo {p}"
    return None
