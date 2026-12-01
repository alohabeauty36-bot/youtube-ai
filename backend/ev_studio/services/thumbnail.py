"""Thumbnail 1280×720 (JPG < 2MB), 2 biến thể A/B.

Quy trình (chủ kênh 29/11/2026: "đẩy prompt tạo ảnh thumbnail mẫu vào phần mềm, thumbnail nhìn xấu quá"):
1. PROMPT MẪU của chủ kênh (Thiết lập → Thumbnail; tiếng Việt hay tiếng Anh đều được, có thể dùng {title} {topic} {hook}
   {scene_en} {pillar}) + nội dung video → Phòng Đạo diễn (Claude Haiku qua bộ não phòng ban) viết `image_prompt_en`
   (prompt ảnh tiếng Anh theo đúng phong cách prompt mẫu), `headline` (2–5 từ tiếng Việt) và `highlight` (từ cần tô màu).
   Không có Claude → điền chỗ trống trong prompt mẫu, chữ lấy từ tiêu đề.
2. Ảnh nền: ảnh AI (Cloudflare miễn phí → fal.ai) theo `image_prompt_en`; không tạo được thì dùng ảnh/khung video của video.
3. Dựng chữ: font Inter Display Black, chữ rất lớn 1–2 dòng, viền đen dày + bóng đổ, một từ tô vàng (A) hoặc trên nền đỏ (B),
   nền tối dần phía sau chữ, logo kênh nhỏ, nhãn "Ảnh minh họa AI" khi nền là ảnh AI.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from ..config import get_settings
from .media.graphics import ACCENT, BG, FG, RED, WARN, font

log = logging.getLogger(__name__)
TW, TH = 1280, 720
STOP = {"và", "của", "là", "có", "cho", "với", "một", "những", "các", "khi", "thì", "mà", "được", "này", "đó"}
YELLOW = (255, 214, 0)

DEFAULT_PROMPT = (
    "YouTube thumbnail background for a Vietnamese news-analysis video about electric vehicles. Main scene: {scene_en}. "
    "One large, clear subject placed on the RIGHT third of the frame; the LEFT half darker and uncluttered for big headline "
    "text. Dramatic cinematic lighting, strong contrast, vivid saturated colors, a sense of tension and curiosity, "
    "photorealistic, wide 16:9."
)
THUMB_STYLE = ("16:9 YouTube thumbnail background. No text, no letters, no numbers, no logos, no brand names, "
               "no license plates, no watermark, no real celebrities.")
PLACEHOLDERS = ("title", "topic", "hook", "scene_en", "pillar")

SYSTEM = """Bạn là designer thumbnail YouTube giỏi nhất mảng xe điện Việt Nam, làm việc cho một kênh phân tích tin tức.
Bạn nhận PROMPT MẪU do chủ kênh viết (phong cách ảnh chủ kênh muốn) và nội dung một video.

Trả về DUY NHẤT một JSON object:
{"image_prompt_en": "...", "headline": "...", "highlight": "..."}

- image_prompt_en: prompt TIẾNG ANH 25–90 từ cho model vẽ ảnh FLUX, mô tả ẢNH NỀN thumbnail cho video này. Làm ĐÚNG theo
  phong cách, bố cục, ánh sáng, màu sắc, cảm xúc mà PROMPT MẪU yêu cầu; áp vào chủ đề của video. Nếu prompt mẫu không nói bố cục,
  đặt chủ thể chính lệch sang phải và chừa nửa trái tối, trống để đặt chữ. KHÔNG yêu cầu chữ, số, logo, tên thương hiệu,
  biển số xe, người nổi tiếng có thật trong ảnh (chữ sẽ được dựng riêng).
- headline: 2–5 từ TIẾNG VIỆT, VIẾT HOA, gây tò mò mạnh nhưng ĐÚNG với tiêu đề/nội dung (không bịa sự kiện, không thêm con số
  không có trong tiêu đề). Ví dụ kiểu: "SẠC MIỄN PHÍ CÓ BẪY?", "AI THẮNG CUỘC?", "ĐỪNG VỘI MUA".
- highlight: MỘT từ (tối đa hai từ liền nhau) nằm trong headline, là chỗ đắt nhất để tô màu nổi bật."""


class _Keep(dict):
    def __missing__(self, k):  # chỗ trống không biết giữ nguyên
        return "{" + k + "}"


def fill_template(template: str, **values: str) -> str:
    try:
        return (template or "").format_map(_Keep({k: (values.get(k) or "") for k in PLACEHOLDERS}))
    except (ValueError, IndexError):  # prompt có ngoặc nhọn lạ → dùng nguyên văn
        return template or ""


TRAILING = STOP | {"đến", "từ", "tại", "ở", "về", "trong", "trên", "dưới", "sau", "trước", "hay", "hoặc", "nhưng", "vì", "nên"}


def thumb_text(title: str, max_words: int = 5) -> str:
    """Chữ dự phòng (không có Claude): vế đầu tiêu đề, tối đa 5 từ, không kết thúc bằng từ nối ("đến", "của"…)."""
    head = re.split(r"[:?!—]", title)[0].strip()
    words = head.split() if len(head.split()) >= 2 else title.split()
    words = words[:max_words]
    while len(words) > 2 and words[-1].lower().strip(",.") in TRAILING:
        words = words[:-1]
    return " ".join(words).upper()


def fallback_highlight(headline: str) -> str:
    words = [w.strip("?!.,:") for w in headline.split()]
    nums = [w for w in words if re.search(r"\d", w)]
    return nums[0] if nums else (words[-1] if words else "")


def clean_image_prompt(prompt: str) -> str:
    from .media.ai_images import NEGATIVE_FACTS

    p = NEGATIVE_FACTS.sub("", prompt or "")
    p = re.sub(r"\d", "", p)
    p = re.sub(r"\s+", " ", p).strip(" ,.")
    return f"{p}. {THUMB_STYLE}"[:1500]


def validate_brief(raw: Any, title: str) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("cần JSON object")
    ip = str(raw.get("image_prompt_en") or "").strip()
    hl = re.sub(r"\s+", " ", str(raw.get("headline") or "")).strip().upper()
    hi = str(raw.get("highlight") or "").strip().upper()
    if not ip.isascii() or not 15 <= len(ip.split()) <= 120:
        raise ValueError("image_prompt_en phải là tiếng Anh 15–120 từ")
    if not 1 <= len(hl.split()) <= 6 or len(hl) > 42:
        raise ValueError("headline 1–6 từ, tối đa 42 ký tự")
    title_digits = set(re.findall(r"\d+", title))
    if any(d not in title_digits for d in re.findall(r"\d+", hl)):
        raise ValueError("headline có con số không có trong tiêu đề")
    words = [w.strip("?!.,:") for w in hl.split()]
    hi_words = [w.strip("?!.,:") for w in hi.split()]
    if not hi_words or any(w not in words for w in hi_words) or len(hi_words) > 2:
        hi = max(words, key=len)
    return {"image_prompt_en": ip, "headline": hl, "highlight": hi.strip("?!.,:")}


REDO_SYSTEM = SYSTEM + """

LẦN NÀY LÀ THIẾT KẾ LẠI để CỨU CTR (tỷ lệ nhấp). Bạn nhận thêm `thumbnail_cu` (các chữ/ảnh đã dùng) và có thể `ctr_hien_tai`.
- Chọn GÓC NHÌN KHÁC hẳn các thumbnail cũ: đổi kiểu câu (câu hỏi ↔ cảnh báo ↔ so sánh ↔ hệ quả), đổi chủ thể/bối cảnh/màu ảnh nền.
  KHÔNG lặp lại headline cũ, không chỉ đảo vài chữ.
- Gây tò mò mạnh (khoảng trống thông tin): người xem phải muốn bấm để biết câu trả lời — nhưng nội dung video phải trả lời được.
- Chuẩn SEO: headline chứa 1 từ khoá chính của tiêu đề (tên mẫu xe, chủ đề, đối tượng) để thumbnail và tiêu đề ăn khớp, nhưng KHÔNG
  chép nguyên tiêu đề; 2–4 từ là tốt nhất, đọc được trên màn hình điện thoại.
- Chuẩn CTR: một chủ thể lớn rõ nét, tương phản mạnh, cảm xúc rõ (bất ngờ, lo lắng, tò mò), nền không rối.
- Tuyệt đối không sai sự thật / giật tít lừa (vi phạm chính sách YouTube): không hứa điều video không có."""


def make_brief(*, title: str, topic: str = "", hook: str = "", scene_en: str = "", pillar: str = "", brain: Any = None,
               story_id: str | None = None, template: str | None = None, redo: dict | None = None) -> dict:
    """Prompt ảnh + chữ thumbnail cho một video. Không bao giờ raise: lỗi AI → dùng prompt mẫu điền sẵn.
    `redo` (thiết kế lại để tăng CTR): {"old": [{"headline", "image_prompt_en"}...], "ctr_pct", "impressions",
    "title_options": [...], "seed"}."""
    s = get_settings()
    tpl = (template if template is not None else s.thumbnail_prompt) or DEFAULT_PROMPT
    filled = fill_template(tpl, title=title, topic=topic or title, hook=hook, scene_en=scene_en or "electric car on a city street",
                           pillar=pillar)
    if brain is not None:
        from ..agents.brain import Task

        payload = {"prompt_mau_cua_chu_kenh": filled, "tieu_de_video": title, "chu_de": topic, "cau_mo_dau": hook,
                   "canh_chinh_tieng_anh": scene_en, "tru_cot": pillar}
        if redo:
            payload |= {"thumbnail_cu": redo.get("old") or [], "ctr_hien_tai": redo.get("ctr_pct"),
                        "luot_hien_thi": redo.get("impressions"), "tieu_de_khac": redo.get("title_options") or []}
        old = {_norm(o.get("headline")) for o in (redo or {}).get("old") or []}

        def check(res: dict) -> tuple[bool, list[str]]:
            return (False, ["headline trùng thumbnail cũ — cần góc nhìn khác"]) if _norm(res["headline"]) in old else (True, [])

        try:
            res, _ = brain.ask(Task("dao_dien", REDO_SYSTEM if redo else SYSTEM, json.dumps(payload, ensure_ascii=False),
                                    lambda raw: validate_brief(raw, title), check if redo else None,
                                    query=f"thumbnail {title}", story_id=story_id, max_tokens=800, use_cache=not redo))
            if redo and _norm(res["headline"]) in old:  # thầy vẫn lặp chữ cũ → giữ ảnh mới, đổi chữ theo tiêu đề khác
                fb = _redo_fallback(title, res["image_prompt_en"], filled, redo)
                return {**res, "headline": fb["headline"], "highlight": fb["highlight"], "source": "dao_dien",
                        "template_filled": filled}
            return {**res, "source": "dao_dien", "template_filled": filled}
        except Exception as e:  # noqa: BLE001 — hết ngân sách / lỗi mạng / sai schema → không chặn video
            log.info("Phòng Đạo diễn chưa viết được brief thumbnail, dùng prompt mẫu: %s", e)
    prompt = filled if filled.isascii() else fill_template(DEFAULT_PROMPT, scene_en=scene_en or "electric car on a city street")
    if redo:
        return _redo_fallback(title, prompt, filled, redo)
    hl = thumb_text(title)
    return {"image_prompt_en": prompt, "headline": hl, "highlight": fallback_highlight(hl),
            "source": "template", "template_filled": filled}


def _norm(h: str | None) -> str:
    return re.sub(r"[^\w?]+", " ", (h or "").upper()).strip()  # "X?" (câu hỏi) khác "X" (khẳng định)


REDO_MOODS = (  # không có Claude: mỗi lần làm lại đổi hẳn không khí ảnh nền
    "Dramatic night scene with glowing blue and orange rim light, wet reflective road, strong contrast",
    "Bright high-key daylight, clean bold colors, sharp focus, energetic and optimistic mood",
    "Moody stormy sky, deep red and teal grade, tense suspenseful atmosphere, cinematic",
    "Close-up detail shot, shallow depth of field, warm golden hour light, curiosity and mystery",
)


def _redo_fallback(title: str, prompt: str, filled: str, redo: dict) -> dict:
    """Thiết kế lại khi không có Claude: chữ lấy từ một tiêu đề phương án KHÁC chưa dùng (vẫn đúng nội dung video),
    hoặc đặt thành câu hỏi; ảnh nền đổi không khí theo lần làm lại."""
    old = {_norm(o.get("headline")) for o in redo.get("old") or []}
    cands = [thumb_text(t) for t in (redo.get("title_options") or []) if t] + [thumb_text(title)]
    cands += [c.rstrip("?!. ") + "?" for c in list(cands)]
    hl = next((c for c in cands if _norm(c) not in old), cands[-1])
    mood = REDO_MOODS[int(redo.get("seed") or len(old)) % len(REDO_MOODS)]
    return {"image_prompt_en": f"{prompt.rstrip('. ')}. {mood}.", "headline": hl, "highlight": fallback_highlight(hl),
            "source": "title_option", "template_filled": filled}


def ai_background(brief: dict, cache: Path, db, story_id: str | None, seed: int = 7) -> tuple[Path | None, str]:
    """Ảnh nền AI theo brief (Cloudflare → fal.ai). Trả (đường dẫn, ghi chú). Tắt/thiếu key/hết lượt → (None, lý do)."""
    s = get_settings()
    if not s.thumbnail_ai:
        return None, "đã tắt ảnh AI cho thumbnail"
    from .media.ai_images import AIImageMaker, providers_in_order

    if not providers_in_order(s):
        return None, "chưa cấu hình Cloudflare/fal.ai"
    maker = AIImageMaker(s, cache, db, story_id)
    g = maker.make("thumbnail", None, seed=seed, prompt=clean_image_prompt(brief["image_prompt_en"]))
    return (g.path, g.provider) if g else (None, "; ".join(maker.notes[:2]) or "không tạo được ảnh AI")


# ------------------------------------------------------------------ dựng chữ

def _thumb_font(size: int) -> ImageFont.FreeTypeFont:
    p = get_settings().font_thumb_path
    try:
        return ImageFont.truetype(str(p), size)
    except OSError:
        return font(size, True)


def _lines(headline: str) -> list[str]:
    words = headline.split()
    if len(words) <= 2 or len(headline) <= 14:
        return [headline]
    cut = max(range(1, len(words)), key=lambda i: -abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
    return [" ".join(words[:cut]), " ".join(words[cut:])]


def _fit(d: ImageDraw.ImageDraw, lines: list[str], max_w: int, max_h: int) -> ImageFont.FreeTypeFont:
    size = 210
    while size > 70:
        f = _thumb_font(size)
        if max(d.textlength(ln, font=f) for ln in lines) <= max_w and len(lines) * size * 1.05 <= max_h:
            return f
        size -= 6
    return _thumb_font(70)


def _background(photo: Path | None) -> Image.Image:
    if photo and Path(photo).exists():
        img = ImageOps.fit(Image.open(photo).convert("RGB"), (TW, TH), method=Image.LANCZOS)
        img = ImageEnhance.Color(img).enhance(1.25)
        return ImageEnhance.Contrast(img).enhance(1.12)
    img = Image.new("RGB", (TW, TH), BG)
    d0 = ImageDraw.Draw(img)
    for i in range(-TH, TW, 46):  # họa tiết tia sạc chéo
        d0.line([(i, TH), (i + TH, 0)], fill=(18, 44, 70), width=14)
    return img.filter(ImageFilter.GaussianBlur(3))


def _shade(img: Image.Image, text_w: int) -> Image.Image:
    """Nền tối dần phía sau chữ (trái) + đáy, để chữ luôn đọc được trên mọi ảnh."""
    from PIL import ImageChops

    left = Image.new("L", (TW, TH), 0)
    ld = ImageDraw.Draw(left)
    edge = min(TW, text_w + 260)
    for x in range(edge):
        ld.line([(x, 0), (x, TH)], fill=int(215 * (1 - x / edge) ** 1.4))
    bottom = Image.new("L", (TW, TH), 0)
    bd = ImageDraw.Draw(bottom)
    for y in range(TH - 220, TH):
        bd.line([(0, y), (TW, y)], fill=int(150 * ((y - (TH - 220)) / 220) ** 1.6))
    grad = ImageChops.lighter(left, bottom)  # lấy chỗ tối hơn của hai lớp, không ghi đè nhau
    black = Image.new("RGB", (TW, TH), (0, 0, 0))
    return Image.composite(black, img, grad)


def make_thumbnail(out: Path, title: str, photo: Path | None, variant: str = "A", demo: bool = False,
                   illustration: bool = False, *, headline: str | None = None, highlight: str | None = None,
                   brand: str = "", ai_label: bool = False, mascot: Image.Image | None = None) -> Path:
    """mascot: ảnh sticker linh vật (media/mascot.sticker) đặt góc dưới phải; chữ thu hẹp lại để không bị che."""
    hl = (headline or thumb_text(title)).upper()
    hi = {w.strip("?!.,:") for w in (highlight or "").upper().split()}  # từ (hoặc cụm từ) tô màu
    lines = _lines(hl)
    img = _background(photo)
    d = ImageDraw.Draw(img)
    f = _fit(d, lines, 690 if mascot is not None else 780, 500)
    text_w = int(max(d.textlength(ln, font=f) for ln in lines))
    img = _shade(img, text_w)
    d = ImageDraw.Draw(img)
    accent = YELLOW if variant == "A" else RED
    line_h = int(f.size * 1.04)
    y = (TH - line_h * len(lines)) // 2 + 10
    x0 = 56
    stroke = max(6, f.size // 14)
    for ln in lines:
        x = x0
        for w in ln.split(" "):
            word_w = d.textlength(w, font=f)
            is_hi = w.strip("?!.,:") in hi
            if is_hi and variant == "B":  # chữ trắng trên khối đỏ
                pad = f.size // 10
                bx = d.textbbox((x, y), w, font=f)
                d.rectangle([bx[0] - pad, bx[1] - pad // 2, bx[2] + pad, bx[3] + pad // 2], fill=RED)
                color, sw = FG, 0
            else:
                color, sw = (accent if is_hi else FG), stroke
            d.text((x + 6, y + 7), w, font=f, fill=(0, 0, 0))  # bóng đổ
            d.text((x, y), w, font=f, fill=color, stroke_width=sw, stroke_fill=(0, 0, 0))
            x += word_w + d.textlength(" ", font=f)
        y += line_h
    uy = y + int(f.size * 0.14)  # dưới dấu nặng/chấm dưới (ợ, ạ…) của dòng cuối
    d.rectangle([x0, uy, x0 + min(text_w, 360), uy + 14], fill=accent if variant == "A" else WARN)  # gạch nhấn dưới chữ
    if brand:
        bf = font(30, True)
        bw = d.textlength(brand, font=bf)
        d.rounded_rectangle([x0 - 8, 30, x0 + bw + 22, 82], 12, fill=(0, 0, 0))
        d.rectangle([x0 - 8, 30, x0 - 2, 82], fill=ACCENT)
        d.text((x0 + 8, 38), brand, font=bf, fill=FG)
    if mascot is not None:  # linh vật góc dưới phải, chân khuất dưới mép
        img.paste(mascot, (TW - mascot.width + 6, TH - mascot.height + int(mascot.height * 0.1)), mascot)
        d = ImageDraw.Draw(img)
    if ai_label or illustration:
        tag = "Ảnh minh họa AI" if ai_label else "Ảnh minh họa"
        tf = font(24, True)
        tw = d.textlength(tag, font=tf)
        tx = 20 if mascot is not None else TW - tw - 44  # có linh vật bên phải → nhãn sang góc trái
        d.rounded_rectangle([tx, TH - 52, tx + tw + 24, TH - 18], 8, fill=(0, 0, 0))
        d.text((tx + 12, TH - 49), tag, font=tf, fill=FG)
    if demo:
        d.rounded_rectangle([TW - 220, 24, TW - 24, 76], 10, fill=RED)
        d.text((TW - 200, 30), "DEMO", font=font(36, True), fill=FG)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=90, optimize=True)
    return out
