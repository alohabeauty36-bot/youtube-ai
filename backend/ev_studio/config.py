"""Cấu hình ứng dụng. Không chứa secret mặc định; secrets đọc từ env/.env."""
from __future__ import annotations

import secrets as _secrets
import threading
import time
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
PKG_DIR = Path(__file__).resolve().parent
FONT_DIR = PKG_DIR / "assets" / "fonts"
MIN_VIDEO_SECONDS = 600.0  # 10 phút — video không bao giờ được ngắn hơn


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(REPO_ROOT / ".env"), env_file_encoding="utf-8", extra="ignore",
                                      populate_by_name=True)

    # --- chế độ ---
    app_mode: Literal["demo", "production"] = "demo"
    data_dir: Path = REPO_ROOT / "data"
    database_url: str = f"sqlite:///{(REPO_ROOT / 'data' / 'ev_studio.db').as_posix()}"
    artifacts_dir: Path = REPO_ROOT / "artifacts"
    prompts_dir: Path = REPO_ROOT / "prompts"
    configs_dir: Path = REPO_ROOT / "configs"
    fixtures_dir: Path = REPO_ROOT / "fixtures"
    media_library_dir: Path = REPO_ROOT / "media_library"
    public_base_url: str = "http://localhost:8010"
    trust_localhost: bool = Field(False, validation_alias="EVCS_TRUST_LOCALHOST")  # run.py bật khi chỉ nghe 127.0.0.1
    frontend_base_url: str = "http://localhost:3000"
    timezone: str = "Asia/Ho_Chi_Minh"

    # --- bảo mật ---
    secret_key: SecretStr | None = None  # bắt buộc ở production (mã hoá token + ký link)
    admin_token: SecretStr | None = None  # quyền owner
    editor_token: SecretStr | None = None  # quyền editor (không upload)
    signed_link_ttl_seconds: int = 72 * 3600

    # --- Anthropic ---
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    anthropic_max_tokens: int = 16000
    writer_provider: Literal["auto", "demo", "anthropic", "agents"] = "auto"

    # --- Ban Tài chính: ngân sách AI (USD). Đây là trần CỨNG: chạm trần thì không gọi Claude/ChatGPT nữa ---
    budget_monthly_usd: float = 50.0
    budget_safety_margin: float = 0.05  # giữ lại 5% trần tháng phòng sai số ước tính
    budget_story_max_usd: float = 0.75  # trần chi cho một video (gồm cả các lần viết lại)
    stories_per_day: int = 3  # CHỈ TIÊU video/ngày của chủ kênh (Ban Tăng trưởng chỉ được nâng); Autopilot bù khi chậm
    hot_news_per_day: int = 1  # mỗi ngày N video tin nóng; các suất còn lại của chỉ tiêu làm theo Kênh mẫu (nếu có)
    ref_videos_max: int = 300  # đọc tối đa N video mỗi kênh mẫu (~1 đơn vị quota YouTube / 50 video)
    ref_comment_videos: int = 15  # đọc bình luận nổi bật của N video nhiều view nhất
    channel_niche: str = ("Kênh YouTube tiếng Việt độc lập về VinFast và xe điện. Ba trụ cột: P1 trước khi mua xe, P2 mẹo dùng và "
                          "tối ưu chi phí, P3 trạm sạc, thị trường và chính sách. Video phân tích dài ≥ 10 phút, giọng đọc AI.")
    stories_per_day_min: int = 2  # mục tiêu tối thiểu; ngân sách ngày luôn chừa đủ cho số tin này
    model_prices_json: str = ""  # ghi đè/bổ sung giá: {"ten-model": [gia_vao, gia_ra]} USD/1M token

    # --- Bộ não phòng ban (agent học từ Claude/ChatGPT rồi tự viết bằng model chạy trên máy) ---
    agents_enabled: bool = True
    teacher_strategy: Literal["anthropic", "openai", "alternate"] = "anthropic"
    model_claims: str = "claude-haiku-5-5"  # Phòng Săn tin: việc đơn giản → model rẻ
    model_research: str = "claude-sonnet-5-5"
    model_script: str = ""  # để trống = dùng anthropic_model
    model_editor: str = "claude-haiku-5-5"
    model_director: str = "claude-haiku-5-5"  # Phòng Đạo diễn hình ảnh: danh sách cảnh quay
    openai_api_key: SecretStr | None = None
    openai_model: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    local_llm_url: str = ""  # Ollama, ví dụ http://localhost:11434 — để trống = chưa có "trò"
    local_llm_model: str = "qwen2.5:7b-instruct"
    local_llm_timeout_seconds: float = 1800
    agent_shadow_learning: bool = True  # mỗi lần thầy làm, trò làm thử cùng đề để chấm điểm (miễn phí)
    agent_shadow_async: bool = True
    agent_graduation_window: int = 20
    agent_graduation_min: int = 10
    agent_graduation_rate: float = 0.8
    agent_audit_rate: float = 0.15  # sau khi tốt nghiệp vẫn nhờ thầy chấm ngẫu nhiên 15% số việc
    # cấp Bậc thầy: tốt nghiệp + đủ số lần đạt + tỷ lệ đạt rất cao → tự làm, không gửi thầy kiểm tra nữa
    agent_master_min_passes: int = 40
    agent_master_rate: float = 0.95
    agent_master_audit_rate: float = 0.0

    # --- Tự động hoàn toàn: một công tắc cho Autopilot + lịch quét + tự sửa lỗi + tự công khai có hẹn giờ ---
    full_auto: bool = False
    auto_publish_delay_minutes: int = 120  # 0 = không tự công khai (vẫn giữ riêng tư như cũ)
    golden_hours_enabled: bool = True  # tự công khai đúng giờ vàng (agents/golden_hours.py) thay vì ngay khi hết thời gian chờ
    golden_lead_minutes: int = 60  # công khai trước giờ cao điểm N phút để YouTube kịp xử lý, đề xuất
    golden_max_wait_hours: int = 24  # chờ giờ vàng tối đa N giờ sau khi hết thời gian chờ (tin nóng không để quá lâu)
    golden_min_gap_hours: int = 2  # hai video tự công khai cách nhau tối thiểu N giờ
    auto_heal: bool = True  # tự xử lý lỗi cho mọi video (không cần bật Tự động hoàn toàn)
    auto_heal_max_attempts: int = 3  # tự sửa tối đa N lần, vẫn hỏng thì giữ video cho chủ kênh xem (không bỏ)

    # --- Ban Tăng trưởng: theo dõi kênh bằng YouTube Analytics, chạy theo KPI doanh thu tháng ---
    kpi_monthly_revenue_usd: float = 0.0  # 0 = chưa đặt KPI. Doanh thu quảng cáo YouTube (estimatedAdRevenue), USD
    growth_auto_apply: bool = True  # Ban Tăng trưởng tự chỉnh số video/ngày + tỷ trọng trụ cột (trong trần ngân sách)
    growth_max_stories_per_day: int = 6  # trần cứng số video/ngày mà Ban Tăng trưởng được đặt
    model_growth: str = "claude-haiku-5-5"  # viết bản ghi nhớ chiến lược hằng tuần (rẻ)

    # --- Phòng Bài luận: tự research web + viết bài luận theo chủ đề ---
    model_essay: str = "claude-sonnet-5-5"
    essay_teacher_strategy: Literal["inherit", "anthropic", "openai", "alternate"] = "alternate"  # học cả Claude lẫn ChatGPT
    essay_language: str = "vi"
    essay_default_words: int = 1200
    research_search_provider: Literal["auto", "wikipedia", "searxng", "brave", "fixture"] = "auto"
    research_online_in_demo: bool = False  # DEMO mặc định dùng tư liệu giả lập; bật để DEMO cũng tìm trên mạng thật
    research_wiki_langs: str = "vi,en"
    searxng_url: str = ""  # SearXNG tự cài, ví dụ http://localhost:8888
    brave_api_key: SecretStr | None = None
    research_max_sources: int = 8
    research_max_fetch: int = 10

    # --- TTS ---
    tts_provider: Literal["auto", "demo", "vieneu_local", "vieneu_http"] = "auto"
    vieneu_mode: str = "v3turbo"
    vieneu_backend: str | None = None  # "onnx" để ép CPU
    vieneu_http_url: str = "http://localhost:8001"
    vieneu_voice: str = "Quang Sơn"
    vieneu_model_version: str = "vieneu-3.8.5-v3turbo"
    # Giọng riêng (LoRA đã merge, trang "Giọng riêng"): thư mục model chứa voices_v3_turbo.json. Trống = model gốc.
    vieneu_custom_model: str = ""

    # --- media ---
    # analysis: bài phân tích tin đã đăng (tin mới có 1 báo đưa vẫn làm được, phải ghi "theo <báo>"); strict: chỉ claim đã xác minh
    # off (mặc định): không luật xác minh nào chặn video
    # Luật duyệt bài: kenh_ca_nhan = bỏ mọi luật kiểm chứng, chỉ giữ 4 quy tắc của kênh (services/content_rules.py; ép
    # fact_mode=off + skip_quality_gates); tuy_chinh = dùng fact_mode / skip_quality_gates như cài bên dưới
    review_rules: Literal["kenh_ca_nhan", "tuy_chinh"] = "kenh_ca_nhan"
    fact_mode: Literal["off", "analysis", "strict"] = "off"
    # Bỏ qua mọi kiểm tra chất lượng (Script QA, Media QA): lỗi chỉ ghi lại làm cảnh báo, video chạy tiếp.
    # Không bỏ được: video dưới 10 phút, hình chưa có giấy phép, file đổi sau QA, kịch bản rỗng (xem quality_gates.py).
    skip_quality_gates: bool = True
    pixabay_api_key: SecretStr | None = None  # nguồn video/ảnh chính (key miễn phí, cấp ngay)
    pexels_api_key: SecretStr | None = None  # chỉ dùng key cũ: Pexels dừng cấp key mới từ ~30/9/2026
    wikimedia_enabled: bool = True
    wikimedia_user_agent: str = "EVCreatorStudio/1.0 (contact: owner@example.invalid)"

    # --- YouTube ---
    youtube_provider: Literal["auto", "demo", "google"] = "auto"
    google_client_secrets_file: Path | None = None
    google_client_secrets_json: SecretStr | None = None  # dán nội dung client_secret.json trong trang Cấu hình
    youtube_expected_channel_id: str | None = None
    youtube_made_for_kids_confirmed_false: bool = False  # chủ kênh xác nhận nội dung KHÔNG dành cho trẻ em
    youtube_contains_synthetic_media: bool = True  # giọng AI → khai báo nội dung tổng hợp
    youtube_category_id: str = "2"  # Autos & Vehicles

    # --- Telegram ---
    telegram_provider: Literal["auto", "demo", "telegram"] = "auto"
    telegram_bot_token: SecretStr | None = None
    telegram_allowed_chat_ids: str = ""  # danh sách, phân tách bằng dấu phẩy
    telegram_webhook_secret: SecretStr | None = None
    telegram_callback_ttl_seconds: int = 7 * 24 * 3600

    # --- biên tập / thời lượng ---
    # Video KHÔNG được dưới 10 phút (MIN_VIDEO_SECONDS). Mục tiêu 11 phút để audio đo thật có biên an toàn.
    # Bài luận 15–20 phút đọc (chủ kênh 30/11/2026 13:20); sàn cứng vẫn là 10 phút (MIN_VIDEO_SECONDS)
    duration_target_seconds: float = 1050
    duration_min_seconds: float = 900
    duration_max_seconds: float = 1200
    # CHỈ dành cho test tự động (rút ngắn thời lượng cho nhanh). Không đặt biến này khi chạy thật.
    allow_short_duration_for_tests: bool = Field(False, validation_alias="EVCS_ALLOW_SHORT_DURATION")
    max_script_revisions: int = 3
    score_shortlist: int = 75
    score_research: int = 60
    score_autopilot: int = 80
    max_videos_per_week: int = 21
    scan_interval_hours: float = 3
    freshness_max_age_hours: float = 24

    # --- hình ảnh video ---
    stock_max_queries: int = 70  # tối đa số từ khoá tìm tư liệu cho một video (mỗi từ khoá ≤ 3 cảnh → ~120 cảnh/11 phút)
    title_style: Literal["giat_tit", "can_bang"] = "giat_tit"
    # Ai viết kịch bản: claude_web = chủ kênh dán prompt vào claude.ai rồi dán bài lại (trang Claude web / Telegram);
    # api = Claude API tự viết (tốn tiền API, chạy tự động hoàn toàn). Chế độ DEMO luôn dùng bộ viết DEMO.
    script_writer: Literal["claude_web", "api"] = "claude_web"  # giật tít + mở đầu gây tò mò mạnh (chủ kênh 29/11/2026)
    music_volume_db: float = -20.0  # nhạc nền (thư viện chủ kênh media_library/music), tự giảm thêm khi có giọng đọc
    channel_brand: str = ""  # chữ logo góc màn hình; trống = tên kênh YouTube
    # Thumbnail: prompt mẫu của chủ kênh (trống = prompt mặc định trong services/thumbnail.py) + ảnh nền AI
    thumbnail_prompt: str = ""
    thumbnail_ai: bool = True
    # Agent theo dõi CTR: video có tỷ lệ nhấp thumbnail dưới ngưỡng (đủ lượt hiển thị) → tự tạo thumbnail mới + đăng lên video
    thumb_ctr_watch: bool = True
    thumb_ctr_threshold_pct: float = 4.0  # dưới 4% là phải đổi
    thumb_ctr_min_impressions: int = 500  # chưa đủ lượt hiển thị thì CTR chưa đáng tin, chưa đổi
    thumb_ctr_cooldown_days: int = 3  # sau mỗi lần đổi, chờ ít nhất N ngày lấy số liệu của ảnh mới
    thumb_ctr_max_changes: int = 3  # tối đa số lần agent tự đổi một video (sau đó báo chủ kênh)
    thumb_ctr_max_per_run: int = 5  # mỗi lượt chạy đổi tối đa N video (quota YouTube: 50 đơn vị/lần đặt thumbnail)

    # --- ảnh minh họa AI (FLUX.1 schnell): lấp cảnh kho tư liệu không có hình phù hợp ---
    ai_image_provider: Literal["auto", "cloudflare", "fal", "off"] = "auto"  # auto: Cloudflare (miễn phí) trước, rồi fal.ai
    ai_images_per_video: int = 20
    # Kiểu hình của video (chủ kênh 01/12/2026): stock = video/ảnh tư liệu; hoat_hinh = tranh vẽ tay AI cùng phong cách
    # giai_thich (01/12/2026): video tư liệu xen slide đồ họa phẳng kiểu video giải thích (≈1/4 số cảnh)
    visual_style: Literal["stock", "hoat_hinh", "giai_thich"] = "stock"
    # chuyển cảnh lóe sáng (light leak): auto = chỉ video kiểu giải thích; bat = mọi video; tat = cắt thẳng
    light_leaks: Literal["auto", "bat", "tat"] = "auto"
    # kiểu giải thích: tối đa số tranh hoạt hình chibi mỗi video (~15% số cảnh; 0 = tắt)
    explainer_cartoons_per_video: int = 24
    # linh vật dẫn chuyện góc dưới phải (~10% cảnh): tat | pin | phich | set | rieng (ảnh PNG chủ kênh tải lên)
    mascot: Literal["tat", "pin", "phich", "set", "rieng"] = "tat"
    # hiệu ứng âm thanh khớp hình: auto = chỉ video kiểu giải thích; bat = mọi video; tat = không
    sound_effects: Literal["auto", "bat", "tat"] = "auto"
    sfx_volume_db: float = -8.0
    illustration_images_per_video: int = 48  # 3 video/ngày × 48 ≈ 144 < 150 ảnh miễn phí/ngày của Cloudflare
    illustration_style_prompt: str = ""  # trống = phong cách vẽ tay mặc định (services/media/illustration.py)  # 3 video/ngày × 20 = 60 ảnh, dưới mức miễn phí ~150 ảnh/ngày của Cloudflare
    cloudflare_account_id: str = ""
    cloudflare_api_token: SecretStr | None = None
    cloudflare_image_model: str = "@cf/black-forest-labs/flux-1-schnell"
    cloudflare_daily_images: int = 150  # ~57 neurons/ảnh → 150 ảnh ≈ 8.600 neurons, dưới 10.000 neurons miễn phí/ngày
    fal_api_key: SecretStr | None = None
    fal_model: str = "fal-ai/flux-1/schnell"
    fal_image_size: str = "landscape_16_9"
    fal_price_per_image: float = 0.003  # USD; Ban Tài chính giữ chỗ trước mỗi ảnh

    # --- dọn dữ liệu (chủ kênh 30/11/2026: video đã lên kênh xoá dữ liệu sau 24 giờ) ---
    cleanup_enabled: bool = True
    cleanup_after_hours: float = 24  # sau khi YouTube xác nhận đã nhận video
    cleanup_rejected_days: float = 3  # video đã bỏ
    cache_keep_days: float = 14  # kho đệm tư liệu/ảnh AI không dùng lại trong N ngày

    # --- đạo diễn dựng phim (services/director, 02/12/2026): bộ công cụ mã nguồn mở miễn phí ---
    director_best_moment: bool = True  # PySceneDetect + OpenCV: chọn đoạn đẹp nhất của mỗi clip B-roll, không cắt ngang vết cắt
    semantic_match: Literal["auto", "tat"] = "auto"  # OpenCLIP chấm hình khớp nghĩa lời đọc (auto = dùng nếu đã cài)
    semantic_model: str = "ViT-B-32/laion2b_s34b_b79k"
    shot_grammar: bool = True  # cỡ cảnh + chuyển động máy theo luật dựng phim
    cut_on_beat: bool = True  # cắt trước câu ~0,12 s + kéo điểm cắt về phách nhạc nền
    color_look: Literal["dien_anh", "am_ap", "lanh_cong_nghe", "tin_tuc", "tu_nhien", "tat"] = "dien_anh"
    color_look_strength: float = 0.6  # 0..1
    color_lut_file: str = ""  # LUT .cube riêng trong media_library/luts/ (trống = LUT tự sinh theo color_look)
    color_vignette: bool = True
    film_grain: bool = False
    voice_polish: bool = True  # EQ + de-esser + nén nhẹ cho giọng đọc
    loudness_target: float = -14.0  # LUFS (chuẩn YouTube); 0 = tắt chuẩn hoá
    word_align: Literal["auto", "tat"] = "auto"  # stable-ts + faster-whisper: phụ đề khớp từng từ (auto = dùng nếu đã cài)
    word_align_model: Literal["tiny", "base", "small"] = "base"
    timeline_export: bool = True  # xuất timeline .otio (DaVinci Resolve / Kdenlive / Premiere)

    # --- render ---
    render_preset: str = "veryfast"
    render_burn_subtitles: bool = True
    subtitle_style: Literal["karaoke", "classic"] = "karaoke"  # karaoke: từng từ sáng vàng theo giọng đọc
    render_fps: int = 30
    font_path: Path = FONT_DIR / "DejaVuSans.ttf"  # đóng gói kèm → chạy được trên Windows/macOS/Linux
    font_bold_path: Path = FONT_DIR / "DejaVuSans-Bold.ttf"
    font_thumb_path: Path = FONT_DIR / "InterDisplay-Black.otf"  # chữ thumbnail (SIL OFL, đủ dấu tiếng Việt)

    # --- jobs ---
    job_executor: Literal["inline", "celery"] = "inline"
    redis_url: str = "redis://localhost:6379/0"
    job_max_attempts: int = 4
    job_backoff_base_seconds: float = 2.0
    job_concurrency: int = 2

    @field_validator("data_dir", "artifacts_dir", "prompts_dir", "configs_dir", "fixtures_dir", "media_library_dir", mode="before")
    @classmethod
    def _abs(cls, v):
        p = Path(v)
        return p if p.is_absolute() else (REPO_ROOT / p)

    @model_validator(mode="after")
    def _enforce_min_duration(self):
        """Sàn cứng 10 phút. Giá trị cũ (vd. .env có DURATION_MIN_SECONDS=570) được nâng lên, không làm sập app."""
        if self.allow_short_duration_for_tests:
            return self
        lo = max(float(self.duration_min_seconds), MIN_VIDEO_SECONDS)
        target = float(self.duration_target_seconds)
        if target < lo + 30:  # mục tiêu sát sàn → audio đo thật dễ hụt dưới 10 phút
            target = lo + 60
        hi = max(float(self.duration_max_seconds), target + 60)
        object.__setattr__(self, "duration_min_seconds", lo)
        object.__setattr__(self, "duration_target_seconds", target)
        object.__setattr__(self, "duration_max_seconds", hi)
        return self

    @property
    def is_demo(self) -> bool:
        return self.app_mode == "demo"

    @property
    def allowed_chat_ids(self) -> set[str]:
        return {c.strip() for c in self.telegram_allowed_chat_ids.split(",") if c.strip()}

    def secret_bytes(self) -> bytes:
        if self.secret_key:
            return self.secret_key.get_secret_value().encode()
        if self.app_mode == "production":
            raise RuntimeError("SECRET_KEY bắt buộc ở chế độ production")
        return b"demo-only-insecure-secret-key-do-not-use-in-production"


# ---------------------------------------------------------------------------------------------
# Cấu hình nhiều lớp: mặc định < biến môi trường/.env < giá trị chủ kênh lưu trong trang Cấu hình (DB, mã hoá).
# SECRET_KEY, DATABASE_URL, các thư mục là cấu hình hạ tầng → chỉ đọc từ env (không sửa qua giao diện).

_base: Settings | None = None
_cached: tuple[float, Settings] | None = None
_lock = threading.RLock()
CACHE_TTL_SECONDS = 15.0


def _secret_file(data_dir: Path) -> Path:
    return data_dir / ".secret_key"


def get_base_settings() -> Settings:
    """Settings từ env; tự sinh SECRET_KEY lưu ở data/.secret_key nếu chưa có (để mã hoá key API)."""
    global _base
    with _lock:
        if _base is None:
            s = Settings()
            if not s.secret_key:
                f = _secret_file(s.data_dir)
                if not f.exists():
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_text(_secrets.token_urlsafe(48), encoding="utf-8")
                    try:
                        f.chmod(0o600)
                    except OSError:  # Windows
                        pass
                s.secret_key = SecretStr(f.read_text(encoding="utf-8").strip())
            _base = s
        return _base


def get_settings() -> Settings:
    global _cached
    with _lock:
        now = time.monotonic()
        if _cached and now - _cached[0] < CACHE_TTL_SECONDS:
            return _cached[1]
        base = get_base_settings()
        from .runtime_config import load_overrides  # import muộn: tránh vòng lặp

        ov = load_overrides(base)
        if ov:
            data = {k: v for k, v in base.model_dump().items()}
            data.update(ov)
            try:
                merged = Settings.model_validate(data)
            except Exception:  # giá trị DB hỏng không được làm sập ứng dụng
                merged = base
        else:
            merged = base
        _cached = (now, merged)
        return merged


def reset_settings_cache(base_too: bool = False) -> None:
    global _cached, _base
    with _lock:
        _cached = None
        if base_too:
            _base = None
