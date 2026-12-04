# EV Creator Studio

Tòa soạn video AI **có người duyệt cuối** cho kênh YouTube tiếng Việt về VinFast và xe điện (ba trụ cột P1, P2, P3).
Quy trình: quét tin hợp lệ → gom nguồn, tách claim, xác minh → chấm điểm → Claude viết ResearchPack và kịch bản **bài luận 15–20 phút** (mục tiêu 17,5 phút; sàn cứng 10 phút) → VieNeu-TTS đọc (đo thời lượng bằng audio thật) → tư liệu có giấy phép hoặc đồ họa tự dựng → FFmpeg 1080p, phụ đề, thumbnail, SEO → **tải lên YouTube ở chế độ RIÊNG TƯ** → đọc lại để xác nhận private → nhắn Telegram → **chủ kênh tự công khai trên YouTube Studio**, hoặc app tự công khai sau thời gian chờ nếu bật Tự động hoàn toàn.

> 🔒 **Quyền riêng tư:** mọi upload dùng `privacyStatus="private"`, bị kiểm tra ba lớp (hàm tạo body, client ngay trước khi gọi API, ràng buộc CHECK trong DB) và được đọc lại bằng `videos.list`. Mặc định app **không bao giờ** công khai video: bấm "Đã kiểm duyệt" chỉ đổi trạng thái trong DB thành `APPROVED_PRIVATE`. Ngoại lệ duy nhất là chế độ **Tự động hoàn toàn** do chủ kênh tự bật (mục 3c): video được công khai sau thời gian chờ (mặc định 2 giờ), chỉ khi đã báo Telegram kèm nút **⛔ Dừng tự công khai**, chủ kênh không bấm Dừng, và kiểm chứng lại ngay trước đó vẫn đạt. Toàn bộ việc công khai nằm ở `services/youtube/publish.py`.

Đặc tả gốc: [`docs/EV_CREATOR_STUDIO_MASTER_ALL_IN_ONE.md`](docs/EV_CREATOR_STUDIO_MASTER_ALL_IN_ONE.md). Kế hoạch: [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md). Bảng nghiệm thu: [`ACCEPTANCE.md`](ACCEPTANCE.md).

---

## 1. Chạy bằng một lệnh

Cần có: **Python 3.11 trở lên** và **FFmpeg**. Trên Windows, nếu chưa có FFmpeg, lệnh chạy sẽ hỏi để tự cài bằng winget.

```bash
python run.py          # Windows: bấm đúp start.bat (hoặc: py run.py) · macOS/Linux: ./start.sh
```

**Lần chạy đầu**, lệnh này sẽ: tạo môi trường `.venv` riêng → cài thư viện → tạo database và khoá mã hoá (`data/.secret_key`) → chạy server → mở **http://localhost:8010**.
**Các lần sau**, ứng dụng khởi động ngay. Giao diện web và API chạy chung một cổng, không cần Node.js.

| Tuỳ chọn | Ý nghĩa |
|---|---|
| `--with-tts` | Cài thêm VieNeu-TTS để dùng giọng đọc thật (CPU) |
| `--with-voice-train` | Cài bộ huấn luyện **giọng riêng** (LoRA VieNeu: PyTorch CUDA, peft…). Cần card NVIDIA ~6 GB VRAM — mục 3f. Windows: bấm đúp `start-huan-luyen-giong.bat` |
| `--with-director-ai` | Cài phần AI của bộ Đạo diễn dựng phim: OpenCLIP (hình khớp nghĩa) + stable-ts (phụ đề từng từ) — mục 3e |
| `--port 8020` | Đổi cổng (mặc định 8010) |
| `--host 0.0.0.0` | Cho máy khác trong mạng truy cập. Khi đó **bắt buộc** đặt mật khẩu chủ kênh |
| `--no-browser` | Không tự mở trình duyệt |
| `--build-web` | Build lại giao diện từ `frontend/` (cần Node.js 20+, chỉ dành cho lập trình viên) |

**Giọng đọc thật:** nếu chỉ chạy `start.bat`/`run.py` thường, máy chưa có VieNeu-TTS và audio là **âm giả lập (tiếng ù/bíp), không phải giọng nói**. Để có giọng thật: Windows bấm đúp **`start-giong-that.bat`**; macOS/Linux chạy `python run.py --with-tts`. Lần đọc đầu tiên cần Internet để tải model (vài trăm MB). Kiểm tra ở **Thiết lập → tab Giọng đọc VieNeu → Kiểm tra**: ứng dụng đọc thử một câu và phát cho bạn nghe, hoặc báo lỗi thật (chưa cài, không tải được model, sai tên giọng). Khi đã cài VieNeu, ứng dụng dùng giọng thật cả ở chế độ DEMO.

Lần đầu, ứng dụng ở chế độ **DEMO**: mọi dữ liệu đều giả lập và gắn nhãn, không upload thật. Bạn bấm **Săn tin → Quét tin ngay** để xem cả quy trình hoạt động.

**Thời lượng: bài luận 15–20 phút đọc (từ 30/11/2026), không bao giờ dưới 10 phút.** Mặc định tối thiểu 900 giây, mục tiêu 1.050 giây, tối đa 1.200 giây, đo bằng audio thật; prompt (Claude API và Claude web) yêu cầu khoảng 2.200–2.900 từ, nhịp giữ chân giãn theo tỉ lệ (`hooks.duration_note`). Lần chạy đầu sau khi cập nhật, migration 0010 bỏ giá trị cũ 600/660/720 đã lưu trong Thiết lập (giá trị bạn tự đặt khác thì giữ). Audio lệch khung → Claude viết lại (tối đa 3 lần), vẫn ngắn → video dừng ở `NEEDS_REVIEW`, không render, không upload. Media QA có thêm kiểm tra cứng *Không dưới 10 phút* trên file MP4 cuối. Trang Thiết lập từ chối giá trị dưới 600 giây; file `.env` cũ còn `DURATION_MIN_SECONDS=570` được tự nâng lên 600/660/720.

**Quét tin ở chế độ production.** Lần quét đầu tiên khi chưa có nguồn RSS nào, ứng dụng tự thêm 4 nguồn mặc định: mục Xe của VnExpress, Tuổi Trẻ, Thanh Niên, Dân trí (chặn hoặc thêm nguồn ở **Thiết lập → Nguồn tin**). Sau mỗi lần bấm **Quét tin ngay**, trang hiện kết quả: số bài lấy được, bài mới, bài trùng, và **lý do của từng nguồn lỗi** (URL feed sai, trang trả 404, robots.txt chặn, mất mạng, vừa quét xong nên phải đợi giãn cách 60 giây). Một nguồn lỗi không làm hỏng các nguồn khác. Chưa nhập key Claude thì vẫn quét được; tin được lưu ở trạng thái `research` cho tới khi có Claude để tách và xác minh claim.

## 2. Cấu hình API ngay trong ứng dụng

Mở **Thiết lập**. Trang chia tab, mỗi tab là cấu hình của một phần (Chung · Kết nối dịch vụ · Sản xuất video · Vận hành); chấm màu cạnh tab cho biết dịch vụ đã kết nối (xanh) hay chưa nhập key (vàng), tab có thay đổi chưa lưu ghi "chưa lưu". Không cần sửa file nào. Key và token được mã hoá trước khi lưu vào database. Sau khi lưu, ứng dụng chỉ hiện lại 4 ký tự cuối. Giá trị nhập ở đây ghi đè file `.env`. Mỗi nhóm đều có nút **Kiểm tra** để thử kết nối.

| Nhóm | Bạn nhập | Nút "Kiểm tra" làm gì |
|---|---|---|
| Claude (Anthropic) | API key (tạo ở console.anthropic.com), chọn model | Liệt kê model mà tài khoản được dùng; bấm vào tên model để chọn |
| Giọng đọc VieNeu | `vieneu_local` (sau khi chạy `python run.py --with-tts`) hoặc `vieneu_http` + địa chỉ server GPU; chọn giọng | Kiểm tra thư viện đã cài hoặc server có phản hồi |
| YouTube | Dán hoặc tải lên `client_secret.json` (OAuth client loại *Web application*), ID kênh đích | Kiểm tra JSON và redirect URI. Trang hiển thị sẵn URI để bạn sao chép vào Google Cloud Console |
| Telegram | Bot token (lấy từ @BotFather) | Xác nhận bot hoạt động, liệt kê các chat vừa nhắn `/start` để bấm **Cho phép**, rồi gửi tin nhắn thử |
| Kho tư liệu | **Pixabay key** (miễn phí), Pexels key cũ (tuỳ chọn), bật/tắt Wikimedia | Tìm thử video + ảnh |
| Biên tập, Dựng video, Bảo mật | Thời lượng (không dưới 600 giây), ngưỡng Autopilot, preset FFmpeg, mật khẩu chủ kênh/biên tập viên | — |

Sau khi nhập key, đổi **Chế độ** sang `production`, rồi bấm **Kết nối kênh YouTube** để cấp quyền và chọn đúng kênh. Nếu thiếu key, video sẽ dừng ở trạng thái `BLOCKED_BY_CREDENTIALS` kèm đường dẫn mở trang Thiết lập, chứ không lặng lẽ chuyển sang dữ liệu giả lập.

**Chuyển sang chạy thật sẽ xoá hết dữ liệu DEMO.** Khi lưu **Chế độ** = `production`, ứng dụng hiện hộp xác nhận kèm số lượng sẽ xoá, rồi xoá trong cùng một lần lưu:
- Kênh, nguồn tin, tin fixture (kèm claim), mọi video DEMO và các bản viết lại, cùng ResearchPack, kịch bản, giọng đọc, cảnh, tư liệu, render, SEO, upload và tin Telegram giả lập, job, lượt duyệt và lỗi gắn với các video đó.
- Bài luận DEMO, chi phí ước tính DEMO, bộ nhớ AI học từ dữ liệu DEMO.
- File: `artifacts/<video>`, YouTube/Telegram giả lập, `media_library/demo`, cache giọng giả lập.
- **Autopilot bị tắt** nếu đang bật (thường do chạy thử DEMO). Bật lại ở **Thiết lập → tab Tự động hoàn toàn** khi đã sẵn sàng.

Giữ nguyên: cấu hình và key đã nhập, **sổ cái ngân sách** (tiền thật đã tiêu, kể cả khi thử Claude lúc DEMO), nhật ký audit, hồ sơ năng lực phòng ban và mọi dữ liệu thật. Không hoàn tác được. Nếu còn video DEMO đang chạy dở, ứng dụng từ chối đổi chế độ và báo đợi chạy xong. Nếu đặt `APP_MODE=production` trong `.env`, dữ liệu DEMO còn sót sẽ được xoá ngay khi khởi động.

**Truy cập:** khi mở trên chính máy chạy ứng dụng (127.0.0.1), bạn không cần mật khẩu. Khi truy cập từ máy khác, ứng dụng yêu cầu mật khẩu chủ kênh hoặc biên tập viên. Nếu ứng dụng nằm sau reverse proxy, các request có header proxy **không** được tin là truy cập cục bộ.

**Dành cho lập trình viên:** `make test` chạy 335 test. `make demo` chạy toàn tuyến DEMO 10 phút. Docker: `docker compose up -d --build` (Postgres + Redis + worker VieNeu), rồi mở http://localhost:8010.

### Windows 11
Nên dùng WSL2 (Ubuntu) với Docker Desktop. Cách native cũng chạy được với Python 3.12, FFmpeg (gyan.dev, có libass) và `pip install vieneu` (CPU/ONNX). GPU CUDA trên Windows cần cài `torch==2.8.0` cu128 trước, theo README của VieNeu.

## 3. Hai chế độ
- **MANUAL:** chủ kênh chọn tin ở trang Săn tin. Pipeline dừng ở *Bản nháp kịch bản* để chờ duyệt, rồi dừng ở *Sẵn sàng tải RIÊNG TƯ* để chờ chủ kênh tick xác nhận và bấm upload.
- **AUTOPILOT_PRIVATE** (bật trong Settings): tự chọn tin có điểm ≥ 80/100 và có ít nhất một dữ kiện trọng yếu có nguồn (xem **Chế độ phân tích** bên dưới), tối đa 3 tin/ngày và chỉ khi Ban Tài chính còn đủ ngân sách. Pipeline chạy đến upload RIÊNG TƯ và Telegram, nhưng **dừng và chuyển sang `NEEDS_REVIEW`** nếu thiếu nguồn (ở chế độ chặt: cả khi claim đang tranh cãi), sai thời lượng (dưới 10 phút hoặc quá dài) sau 3 lần viết lại, QA không đạt, sai kênh, hoặc thiếu credential (`BLOCKED_BY_CREDENTIALS`).

## 3c. Tự động hoàn toàn
Một công tắc trên **Bảng điều khiển** (hoặc Thiết lập → Tự động hoàn toàn). Khi bật, mỗi 10 phút app tự làm:
- **Quét tin và Autopilot**: lịch quét và Autopilot được coi là đang bật. Thiếu tin ≥ 80 điểm thì lấy tin trong shortlist (≥ 75 điểm), vẫn bắt buộc có dữ kiện trọng yếu có nguồn. Số video/ngày theo Ban Tăng trưởng, luôn trong trần ngân sách AI.

### Thumbnail theo prompt mẫu của bạn

Thiết lập → tab **Thumbnail**: dán **prompt mẫu** (tiếng Việt hoặc tiếng Anh; có thể chèn `{title}` tiêu đề video, `{topic}` chủ đề, `{hook}` câu mở đầu, `{scene_en}` cảnh chính bằng tiếng Anh, `{pillar}` P1/P2/P3). Với mỗi video, **Phòng Đạo diễn** (Claude Haiku, ~0,001 USD) đọc prompt mẫu + nội dung video rồi viết prompt ảnh tiếng Anh riêng và **2–5 chữ lớn** cho thumbnail (không bịa số liệu không có trong tiêu đề). Ảnh nền do **Cloudflare (miễn phí) → fal.ai** vẽ theo prompt đó; chưa có key thì dùng ảnh/khung hình từ video. Chữ dựng bằng font **Inter Display Black** (SIL OFL, đủ dấu tiếng Việt): rất lớn, viền đen dày, bóng đổ, một từ tô vàng (phương án A) hoặc trên khối đỏ (B), nền tối dần phía sau chữ, logo kênh góc trên, nhãn "Ảnh minh họa AI" khi nền là ảnh AI. Nút **"Tạo thử thumbnail"** trong tab cho xem ngay hai phương án (tốn 1 ảnh AI). Prompt và chữ Phòng Đạo diễn đã viết lưu ở `thumbnail_brief.json` cạnh file video.

### Tạo lại thumbnail và agent theo dõi CTR

**Trang video → tab "Xem trước · SEO · YouTube riêng tư" → thẻ Thumbnail:**
- **🔄 Tạo lại thumbnail**: Phòng Đạo diễn thiết kế lại A/B với **góc nhìn khác hẳn các bản cũ** (đổi kiểu câu, chủ thể, màu nền), gây tò mò, chứa từ khoá chính của tiêu đề, không sai sự thật. Không có Claude thì chữ lấy từ một tiêu đề phương án khác chưa dùng và ảnh nền đổi không khí.
- **🔄 Tạo lại & đăng lên video**: tạo xong đặt ngay ảnh A lên video trên YouTube (`thumbnails.set`, 50 đơn vị quota).
- **Đăng lên video** dưới từng ảnh: đặt ảnh A hoặc B đang có lên YouTube. Video chưa tải lên thì nút thành **Dùng ảnh này** (ảnh đó sẽ được dùng khi tải lên).
- Thẻ hiện CTR hiện tại, ảnh nào **đang dùng trên YouTube** và lịch sử mọi lần đổi (ai đổi, vì sao, CTR trước đó).

**Agent CTR** (chạy mỗi sáng sau Ban Tăng trưởng, hoặc bấm **Kiểm tra CTR ngay** ở trang Ban Tăng trưởng): đọc lượt hiển thị và tỷ lệ nhấp thumbnail của từng video app đã đăng, đo **từ ngày sau lần đặt thumbnail gần nhất** (tối đa 28 ngày). Video có **≥ 500 lượt hiển thị** mà **CTR < 4%** → tự thiết kế lại và đặt thumbnail mới, báo Telegram kèm ảnh. Sau mỗi lần đổi chờ 3 ngày lấy số liệu của ảnh mới; tối đa 3 lần/video, sau đó chỉ báo bạn xem lại tiêu đề/góc nội dung; mỗi lượt đổi tối đa 5 video. Mọi con số chỉnh ở **Thiết lập → Thumbnail**; tắt "Agent theo dõi CTR tự đổi thumbnail" thì agent chỉ theo dõi. Agent **chỉ đổi ảnh thumbnail**, không đổi tiêu đề, mô tả hay trạng thái riêng tư/công khai.

Nguồn số liệu CTR (chỉ đọc, dùng quyền Analytics sẵn có): thử YouTube Analytics API (`videoThumbnailImpressions`, `videoThumbnailImpressionsClickRate`); kênh nào bị API từ chối thì tự chuyển sang **YouTube Reporting API**, báo cáo `channel_reach_basic_a1`. Với đường này, lần đầu app đăng ký báo cáo và **YouTube cần 1–2 ngày mới có file đầu tiên**; cần bật thêm **YouTube Reporting API** trong Google Cloud Console (app báo rõ nếu chưa bật). Kênh phải **xác minh số điện thoại** (youtube.com/verify) mới đặt được thumbnail tùy chỉnh.

### Bỏ qua mọi kiểm tra (mặc định bật từ 27/11/2026)

Thiết lập → tab **Biên tập & thời lượng** → **Bỏ qua mọi kiểm tra (Script QA + Media QA)**. Khi bật, lỗi kiểm tra kịch bản (tiêu đề, độ dài, chép nguồn, trùng video cũ, câu hỏi chưa giải quyết…) và kiểm tra video (fps, thumbnail, đen hình, âm lượng…) chỉ ghi lại làm **cảnh báo**, video chạy tiếp. Chỉ dẫn dựng, markdown, đường link trong lời đọc được **tự xoá** thay vì chặn. Vẫn **không bỏ được**: video dưới 10 phút, hình chưa có giấy phép, file đổi sau khi kiểm tra, kịch bản rỗng.

Mỗi kịch bản trượt kiểm tra còn có nút **"Bỏ qua kiểm tra & duyệt"** (trang Biên tập và trang Video đang làm), dùng được cả khi công tắc tắt; mọi lần bỏ qua được ghi nhật ký. Video ở chế độ MANUAL có kịch bản chờ duyệt hiện nút **"Duyệt & dựng"** ngay ở trang Video đang làm.

### Luật duyệt bài: kênh luận điểm cá nhân (mặc định từ 30/11/2026)
Thiết lập → Biên tập & thời lượng → **Luật duyệt bài / video** = `kenh_ca_nhan` (mặc định) hoặc `tuy_chinh`.
- `kenh_ca_nhan`: **bỏ mọi luật kiểm chứng tin** (không cần nguồn thứ hai, không chặn vì claim chưa xác minh, không kiểm chứng lại trước khi tự công khai) và mọi kiểm tra Script QA / Media QA chỉ còn là cảnh báo. Chỉ giữ **4 quy tắc của kênh**: không nói quá sự thật, không bịa số liệu, không nói về chính trị, không bôi nhọ tổ chức nào.
- 4 quy tắc được dặn người viết (Claude API và prompt Claude web). Sau khi viết, app (`services/content_rules.py`) tự sửa, không chặn video: làm mềm cụm khẳng định tuyệt đối ("chắc chắn 100%" → "rất có thể"); bỏ câu có con số không có trong tin gốc / nguồn / gói nghiên cứu (trừ câu ví dụ – giả sử, năm, số đếm ≤ 12; nếu phải bỏ quá 1/4 số câu thì chỉ cảnh báo); bỏ câu nói chính trị (đảng phái, bầu cử, lãnh đạo chính trị, biểu tình, chủ quyền… — tin chính sách xe điện như nghị định, thuế phí vẫn được nói); bỏ câu dùng từ xúc phạm/buộc tội tổ chức ("lừa đảo", "gian lận", "tham nhũng"… mà nguồn không nêu) và câu phán "phá sản / sụp đổ / khai tử" không có trong nguồn. Tiêu đề vi phạm không được chọn. Các câu đã bỏ hiện ở Script QA (⚠️ "Luật kênh: …").
- Vẫn giữ (lỗi kỹ thuật / bản quyền, không phải luật nội dung): video dưới 10 phút, hình chưa có giấy phép, file đổi sau QA, kịch bản rỗng, giọng đọc im lặng.
- Mô tả video ghi "Video thể hiện góc nhìn, quan điểm cá nhân của kênh…".

### Xử lý tin chưa xác minh: off (mặc định) · analysis · strict

Thiết lập → tab **Biên tập & thời lượng** → **Cách xử lý tin chưa xác minh**:

- **off** (mặc định từ 27/11/2026, chủ kênh: "bỏ qua hết các luật cần xác minh"): **không luật xác minh nào dừng video**. Mọi thông tin báo đưa đều được dùng (kể cả chưa có nguồn thứ hai, các báo đưa số khác nhau); không kiểm tra lại nguồn trước khi dựng/tải lên; Autopilot chọn tin theo điểm, không cần thông tin đã xác minh. Kịch bản vẫn được dặn ghi nguồn ("theo <báo>") và không thêm thông tin ngoài bài báo, nhưng thiếu chỉ là **cảnh báo** trong Script QA. Các kiểm tra không thuộc xác minh vẫn giữ: chép dài từ bài báo, trùng video cũ, thời lượng ≥ 10 phút, giấy phép hình ảnh, video tải lên RIÊNG TƯ.

- **analysis**: video là **bài phân tích/bình luận tin báo chí đã đăng**, không khẳng định tin đó là sự thật. Thông tin mới có **một báo** đưa (chưa có nguồn thứ hai) có trạng thái **"đã đưa tin"** (`reported`) và **được dùng**, với điều kiện câu nói phải ghi nguồn ngay trong câu ("Theo VnExpress, …", "Tuổi Trẻ đưa tin…"). Script QA chặn câu dùng tin chưa xác minh mà không ghi nguồn. Tin có các báo đưa số khác nhau không còn làm dừng video; số liệu đó chỉ không được nói như dữ kiện. Mô tả video có thêm dòng: video phân tích dựa trên thông tin các báo đã đăng, một số chưa được nguồn thứ hai xác nhận.
- **Không bịa (ở chế độ analysis và strict)**: thông tin không có nguồn, hoặc trích dẫn không có trong bài báo gốc, bị loại. Con số, trích dẫn, tên người, ngày tháng chỉ lấy từ hồ sơ tư liệu; nhận định phải nói rõ là nhận định.
- **strict**: như trước: chỉ dùng thông tin có nguồn chính thức hoặc ≥ 2 báo uy tín xác nhận; tin chưa xác minh/tranh cãi chặn dựng và tải lên.

Đổi chế độ xong, lần quét tin hoặc lượt Autopilot kế tiếp tự xếp lại tin trong 14 ngày gần nhất theo chế độ mới.
- **Tự xử lý lỗi** (bật sẵn, chạy cho **mọi video** kể cả MANUAL, không cần bật Tự động hoàn toàn; Thiết lập → Tự động hoàn toàn → "Tự xử lý lỗi"): mỗi 10 phút, video bị dừng (`NEEDS_REVIEW`, `FAILED_*`) được app chẩn đoán và sửa theo loại lỗi, tối đa `auto_heal_max_attempts` lần (mặc định 3): kịch bản trượt kiểm tra → bỏ qua kiểm tra hoặc viết bản mới; video dưới 10 phút → viết kịch bản mới dài hơn; hết ngân sách → đợi ngày mới; lỗi mạng/khác → chạy lại. **Không tự xử lý được** (thiếu key/kết nối, hoặc đã thử đủ số lần) → app **giữ video**, ghi "🔎 Cần bạn xem" kèm lý do và nhắn Telegram một lần; **không bao giờ tự bỏ video**. Trang Video đang làm tách "App đang tự xử lý (k/3)" và "Cần bạn xem". Bấm Chạy lại thì app tự xử lý lại từ đầu.
- **Tự công khai có hẹn giờ** (`auto_publish_delay_minutes`, mặc định 120; 0 = không tự công khai): tin nhắn Telegram ghi giờ công khai và có nút **⛔ Dừng tự công khai**. Ngay trước giờ hẹn, app kiểm chứng lại claim và hạn hiệu lực, kiểm tra Media QA, độ dài ≥ 10 phút, đã báo Telegram. Không đạt → giữ riêng tư và nhắn lý do. Đạt → `videos.update` sang public, đọc lại, chuyển `PUBLISHED_AUTO`, nhắn link.
- **⏰ Giờ vàng** (`golden_hours_enabled`, mặc định bật — agents/golden_hours.py): hết thời gian chờ, agent chọn giờ công khai tốt nhất trong `golden_max_wait_hours` giờ tới (mặc định 24), lên trước giờ cao điểm `golden_lead_minutes` phút (mặc định 60), hai video cách nhau tối thiểu `golden_min_gap_hours` giờ (mặc định 2). Agent học từ chính kênh: video công khai ở khung giờ nào lên lượt xem nhanh hơn trung vị kênh (VideoMetric) và ngày nào trong tuần khán giả xem nhiều (ChannelMetricDay, 8 tuần). Kênh còn ít dữ liệu thì theo khung giờ tham khảo cho khán giả Việt (tối 19–22 giờ, trưa 11–13 giờ); càng nhiều video, dữ liệu kênh càng nặng ký. Tin nóng mất dần độ mới nên điểm khung giờ giảm một nửa sau mỗi 24 giờ chờ. Nghiên cứu lại mỗi sáng sau Ban Tăng trưởng; bảng điểm 7 ngày × 24 giờ và các video đang hẹn giờ ở trang **Tăng trưởng & KPI**. YouTube Analytics API không có số liệu theo giờ, nên agent không đọc được "giờ khán giả online" trong YouTube Studio.
- **Cần quyền mới**: `youtube.force-ssl` (đổi trạng thái video). Bấm **Kết nối kênh YouTube** lại sau khi cập nhật.

⚠️ **Project Google Cloud chưa qua audit YouTube API**: video tải lên qua API bị YouTube khoá riêng tư; app sẽ báo "YouTube giữ video ở chế độ RIÊNG TƯ" và nhắn Telegram. Làm theo [`docs/youtube-api-audit.md`](docs/youtube-api-audit.md): bật GitHub Pages (trang chủ + chính sách quyền riêng tư có sẵn trong `docs/`), Publish app OAuth (hết phải kết nối lại mỗi 7 ngày), rồi nộp đơn audit.

### 🎨 Video kiểu hoạt hình vẽ tay (01/12/2026)
Thiết lập → tab **Ảnh AI** → **Phong cách hình ảnh video** = `hoat_hinh` (mặc định `stock` = video tư liệu), hoặc chọn riêng cho từng video ở trang **📝 Dán bài luận** / thẻ **Làm video từ chủ đề** (ô "Hình: 🎨 hoạt hình vẽ tay").
- Lời đọc chia thành `illustration_images_per_video` đoạn (mặc định 48 ≈ 1 tranh/20 giây, 3 video/ngày vừa ~150 ảnh miễn phí/ngày của Cloudflare); mỗi đoạn một tranh vẽ tay tạo bằng AI (FLUX qua Cloudflare → fal.ai), cùng một phong cách cho cả video (`illustration_style_prompt`, trống = nét mực + màu nước nhạt + nền giấy ngà). Nội dung tranh lấy từ mô tả cảnh của Phòng Đạo diễn; bỏ tên hãng, số, chữ.
- Lần đầu một tranh xuất hiện: **hiệu ứng vẽ tay** — nét chì hiện dần trên giấy (quét trái → phải), rồi màu loang vào, sau đó Ken Burns. Các cảnh sau của cùng tranh cắt cận vùng khác (7 khung) + chuyển động khác. Chữ, phụ đề karaoke, số liệu đếm lên, nhạc giữ nguyên; thumbnail nền AI cũng vẽ tay cùng phong cách. Ảnh vẫn dán nhãn "Ảnh minh họa AI".
- Chưa cấu hình Cloudflare/fal.ai, hoặc tạo được dưới 6 tranh (hết lượt) → video tự dùng video tư liệu như thường; hết lượt giữa chừng → các đoạn còn lại dùng lại tranh gần nhất (`services/media/illustration.py`).

### 🎯 Hình ảnh đúng nội dung tin + chữ có hiệu ứng (30/11/2026)
- **Chủ đề hình chính**: app đếm chủ đề lời đọc nói nhiều nhất (ô tô, xe máy điện, trạm sạc, pin, nhà máy…; tiêu đề tính gấp 3). Video nói nhiều về ô tô → cảnh lời đọc nói chung chung cũng dùng hình ô tô (12 kiểu cảnh: xe chạy phố, cao tốc, showroom, nội thất, đèn pha đêm, flycam…) thay vì hình chung chung; từ khoá thuộc chủ đề chính lấy 3 clip/từ khoá thay vì 2. Claude (Phòng Đạo diễn) được dặn ≥ 60% cảnh có chủ thể chính; từ khoá Claude chọn lạc đề so với lời đọc bị thay bằng từ khoá theo chủ đề. Tư liệu Pixabay/Pexels có tag không khớp từ khoá bị bỏ; cảnh thiếu tư liệu đúng từ khoá thì lấy tư liệu gần chủ đề nhất.
- **Chữ trên màn hình có hiệu ứng** (`services/media/motion_text.py`): khung thẻ trượt vào giảm tốc mượt, từng dòng chữ trồi lên nối nhau, dấu "?" bật lên, **số liệu đếm từ 0 lên giá trị thật**, mọi chữ mờ dần khi hết cảnh; con số và tên riêng tô vàng; font tiêu đề Inter Display Black; chữ dài tự thu nhỏ (tối đa 3 dòng), không cắt mất chữ; câu chữ nhấn gọn, không bỏ lửng "…".
- **Phụ đề karaoke** (Thiết lập → Dựng video & job → `subtitle_style`, mặc định `karaoke`): chữ đậm viền đen, từng từ chuyển trắng → vàng theo giọng đọc, hiện/ẩn mờ nhẹ, không còn chữ lẻ cuối câu thành phụ đề riêng. `classic` = hộp nền tối như cũ.

### 💾 Tự dọn dữ liệu video đã lên kênh (30/11/2026)
Mỗi giờ app xoá file nặng của video đã tải lên YouTube (đọc lại thành công) quá **24 giờ**: MP4 1080p + bản xem trước + clip từng cảnh, âm thanh giọng đọc (cả đoạn trong kho đệm TTS chỉ video đó dùng), ảnh xem trước từng cảnh, tư liệu chép riêng. **Giữ** thumbnail (agent CTR vẫn đổi được), phụ đề, kịch bản, SEO, lịch sử trong DB. Video đã bỏ được dọn sau 3 ngày; kho đệm tư liệu / ảnh AI không dùng lại 14 ngày cũng bị xoá (mỗi lần dùng lại app đánh dấu lại). Trang **Phân tích & chi phí** có thẻ **💾 Bộ nhớ** (dung lượng, ổ đĩa còn trống, số video đã/chờ dọn) và nút **🧹 Dọn ngay**. Cài đặt ở Thiết lập → Dựng video & job (`cleanup_enabled`, `cleanup_after_hours`, `cleanup_rejected_days`, `cache_keep_days`). Muốn tải MP4 để đăng tay lên YouTube Studio thì tải trong 24 giờ đầu (`services/storage.py`).

### 📝 Dán bài luận → làm video (30/11/2026)
Menu **📝 Dán bài luận → video**: dán bài luận bạn đã có (viết tay, Claude, ChatGPT…), tiêu đề / chủ đề / nhóm tuỳ chọn, bấm **🎬 Làm video**. App không gọi AI để viết: bài được làm sạch cho giọng đọc (bỏ đề mục, gạch đầu dòng, link; dòng "Tiêu đề: …" ở đầu được lấy làm tiêu đề), áp luật kênh (bỏ câu chính trị / xúc phạm / nói quá — **số liệu của bạn được giữ**), coi như đã duyệt, rồi làm giọng đọc, hình ảnh, phụ đề, thumbnail, SEO và tải lên RIÊNG TƯ. Tiêu đề bạn đặt không bị app đổi; để trống thì app tự đặt tít và chấm điểm. Độ dài giữ nguyên như bài (không ép 15–20 phút), chỉ cần không dưới 10 phút (~1.450 từ); bài ngắn hơn thì sau khi đọc thử app soạn prompt Claude web "viết thêm" để bạn dán bản dài hơn. Trang hiện số từ ≈ số phút đọc và danh sách video đã làm từ bài luận (`services/own_essay.py`, API `/api/own-essay`).
- TTS QC từng đoạn (tốc độ đọc bất thường, clipping) không còn chặn video khi bật "Bỏ qua mọi kiểm tra" / luật kênh cá nhân — chỉ ghi lại.

### ✍️ Viết kịch bản bằng Claude trên web (dán tay, mặc định từ 30/11/2026)
Thiết lập → tab Claude → **Ai viết kịch bản** = `claude_web` (mặc định) hoặc `api`.
- Đến bước viết kịch bản, app soạn **prompt đầy đủ** (hướng dẫn Biên kịch, tin, nguồn, claim, yêu cầu tít giật, số từ cần viết) và đưa lên trang **✍️ Claude web** của app (nút *Sao chép prompt*, *Mở claude.ai*, *Tải file .txt*) và gửi qua **Telegram** (file `claude_web_prompt_….txt` + hướng dẫn; trên điện thoại có thể đính kèm thẳng file này vào app Claude).
- Bạn dán prompt vào claude.ai (gói Free/Pro trên web), bấm Copy câu trả lời rồi: dán vào ô trên trang Claude web → **Gửi bài & làm video**; hoặc dán cho bot Telegram (bài dài Telegram tự chia nhiều tin — app ghép lại, JSON đủ thì tự nhận; bài chữ thường gửi `/xong`; gửi file .txt cũng được; `/bai` xem video đang chờ, `/huy` dán lại từ đầu, nút *📥 Dán bài cho video này* chọn video nhận bài).
- **Làm video từ chủ đề của bạn**: ở đầu trang Claude web, nhập chủ đề (+ ghi chú: góc nhìn, dữ kiện, số liệu, link — tuỳ chọn), chọn nhóm P1/P2/P3 hoặc tự chọn, bấm **Tạo prompt**; hoặc gửi bot Telegram `/chude <chủ đề> | <ghi chú>`. App tìm tư liệu web miễn phí (Wikipedia, SearXNG/Brave nếu có, tin đã quét gần giống) và soạn prompt trong khoảng 1–3 phút (prompt có mục "TƯ LIỆU THAM KHẢO"), rồi chờ bạn dán bài như trên. Video tạo từ chủ đề luôn viết bằng Claude web, tải lên RIÊNG TƯ như video Autopilot và tính vào chỉ tiêu video/ngày. Số liệu trong bài chỉ được lấy từ ghi chú của bạn và tư liệu tìm được.
- App đọc câu trả lời (JSON đúng schema, hoặc bài chữ thường → tự lấy dòng "Tiêu đề:", thiếu thì tự đặt), làm sạch lời đọc, chấm điểm tiêu đề, lưu kịch bản, coi như bạn đã duyệt, rồi tự chạy tiếp giọng đọc → hình ảnh → dựng → tải RIÊNG TƯ. Audio lệch khung 10–12 phút → app soạn prompt "viết dài/ngắn hơn" mới và chờ bạn dán lại.
- Chưa có Anthropic API key hoặc hết ngân sách API: bước Nghiên cứu dùng gói cơ bản từ tin + claim (không gọi AI), Claude trên web tự phân tích.
- App **không** tự điều khiển claude.ai: điều khoản Anthropic cấm truy cập claude.ai bằng bot/script (trừ khi dùng API key), làm vậy tài khoản có thể bị khoá.
- Video chờ bài vẫn tính vào chỉ tiêu ngày (không mở thêm tin), Bảng điều khiển báo "video chờ bạn dán bài".

## 3d. Hình ảnh video
- **Phòng Đạo diễn hình ảnh** (Claude Haiku, ~0,002–0,005 USD/video; không có Claude thì dùng từ điển chủ đề xe điện) lên danh sách cảnh quay: mỗi cảnh 3–9 giây có một từ khoá tiếng Anh để tìm tư liệu, một câu chữ nhấn mạnh, và loại cảnh (video nền / chữ nhấn / câu hỏi / số liệu). Số liệu trên màn hình **chỉ lấy từ claim đã xác minh** (trường value/unit), không để AI tự viết số.
- **Tư liệu theo từng cảnh**: **video B-roll Pixabay** trước (bản ngang ~1920×1080), rồi video Pexels nếu còn key cũ, ảnh Pixabay (chỉ cho từ khoá chưa có video), ảnh Pexels, Wikimedia Commons, thư viện của chủ kênh (`media_library/`, ảnh hoặc video kèm `.license.json`). Mọi tư liệu qua license gate. Clip tải về lưu ở `artifacts/_stock_cache/` để video sau dùng lại; kết quả tìm Pixabay được lưu đệm 24 giờ đúng điều khoản API. **Cần Pixabay API key** (miễn phí, cấp ngay: đăng ký pixabay.com → đăng nhập → pixabay.com/api/docs, key nằm trong mục Parameters) ở Thiết lập → tab Kho tư liệu. **Pexels đã tạm dừng cấp key mới** (từ cuối 9/2026): ai còn key cũ thì vẫn nhập được. Thiếu cả hai thì chỉ có Wikimedia, thư viện chủ kênh, ảnh AI và nền đồ họa.
- **Dựng nhiều lớp**: nền luôn chuyển động (video B-roll, ảnh có Ken Burns 4 hướng, hoặc nền đồ họa có Ken Burns), lớp chữ trượt vào (chữ nhấn góc trên, thẻ dữ kiện có nguồn, số liệu cỡ lớn, câu hỏi), logo kênh góc trên phải, dải tối dưới đáy để phụ đề luôn rõ. Cùng một tư liệu không lặp ở cảnh liền kề.
- **Ảnh minh họa AI** (FLUX.1 schnell): chỉ lấp những từ khoá mà kho tư liệu không có video/ảnh thật, tối đa `ai_images_per_video` (mặc định 20) ảnh/video. Nguồn `auto`: **Cloudflare Workers AI** trước (miễn phí trong hạn mức 10.000 neurons/ngày; app dừng ở `cloudflare_daily_images` = 150 ảnh/ngày), hết lượt hoặc thiếu key thì **fal.ai** (~0,003 USD/ảnh, mỗi ảnh được Ban Tài chính giữ chỗ trong trần ngân sách). Prompt bỏ tên thương hiệu/mẫu xe/số, yêu cầu không chữ, không logo, không biển số, không khuôn mặt nhận ra được; ảnh được đánh dấu AI, góc màn hình ghi "Ảnh minh họa AI", mô tả video ghi công. Cấu hình ở **Thiết lập → tab Ảnh AI (Cloudflare · fal.ai)** (nút Kiểm tra tạo thử 1 ảnh). Ảnh đã tạo lưu ở `artifacts/_ai_cache/` để dùng lại.
- **Nhạc nền**: đặt file nhạc vào `media_library/music/` kèm `<tên file>.license.json`, ví dụ nhạc tải từ YouTube Studio → Thư viện âm thanh: `{"license_name": "YouTube Audio Library", "allowed_commercial": true, "source_url": "…", "attribution_text": "Tên bài — Tác giả"}`. Nhạc ở mức `music_volume_db` (mặc định -20 dB) và tự giảm thêm khi có giọng đọc; ghi công tự thêm vào mô tả video.
- **Luôn 16:9**: video 1920×1080 (Media QA kiểm tra cả DAR 16:9 và SAR 1:1), thumbnail 1280×720, ảnh AI đưa về 1920×1080. Tư liệu dọc hoặc vuông (rộng/cao < 1,3) không được dùng làm nền vì cắt sang 16:9 sẽ mất chủ thể; Wikimedia chỉ lấy ảnh ngang.
- Trang **Tư liệu & cảnh** hiện từng cảnh (ảnh xem trước có lớp chữ), loại cảnh, video hay ảnh, và từ khoá đã tìm.
- **Chống lặp hình ảnh** (30/11/2026, `services/visual_variety.py`): một từ khoá tìm tư liệu dùng cho tối đa 3 cảnh, cảnh sau tự đổi góc máy ("close up", "aerial view", "at night"…); từ điển chủ đề có 4–6 cảnh quay khác nhau cho mỗi chủ đề. Tư liệu đã lên hình ở video khác của kênh trong 21 ngày bị đẩy xuống cuối (app lấy dư kết quả Pixabay/Pexels rồi chọn tư liệu mới). Hai tư liệu khác link nhưng gần như cùng một hình (dHash) chỉ giữ một; cảnh liền nhau không đặt hai hình giống nhau. Video B-roll dùng tối đa 2 lần (lần 2 lấy đoạn khác và cắt cận một vùng khác của khung), ảnh tĩnh 1 lần, không lặp trong 8 cảnh liền. Nền đồ họa dự phòng có 12 biến thể.
- **Điểm đa dạng hình ảnh** (0–100, đạt ≥ 70): số hình khác nhau / số cảnh, % cảnh có tư liệu thật, % không trùng video cũ, cảnh liền nhau không giống nhau. Hiện ở trang **Kiểm duyệt** kèm **dải ảnh mọi cảnh** (viền đỏ = cảnh trùng hình) và một dòng cảnh báo trong Media QA — chỉ cảnh báo, không chặn video.
- **Thuyết phục hơn**: 45 giây đầu cắt cảnh nhanh (3–5 giây/cảnh); lời đọc nhắc tên báo ("theo VnExpress…") thì màn hình hiện nhãn **THEO VNEXPRESS** góc trên trái.
- **Tiêu đề giật tít** (Thiết lập → Biên tập & thời lượng → `title_style`, mặc định `giat_tit`): Phòng Biên kịch nhận thêm công thức tiêu đề (câu hỏi mở / nghịch lý / hệ quả cụ thể, 45–70 ký tự, từ khoá đứng đầu, từ gợi tò mò) và cách mở đầu 15 giây + vòng lặp tò mò; app chấm điểm 3 tiêu đề (`services/hooks.py`) và tự chọn tiêu đề điểm cao nhất. Trang Kiểm duyệt hiện điểm + lý do từng tiêu đề và nút **Dùng tiêu đề này** (trước khi tải lên). Tiêu đề vẫn phải đúng nội dung: YouTube phạt tiêu đề gây hiểu lầm. `can_bang` = gợi tò mò vừa phải.

## 3e. 🎬 Đạo diễn dựng phim — bộ công cụ mã nguồn mở miễn phí (02/12/2026)
Agent dựng video (`services/director/`) làm thêm những việc một người dựng phim thật làm, mỗi việc dùng thư viện mã nguồn mở
tốt nhất hiện có, chạy trên CPU, không tốn phí. Cấu hình ở **Thiết lập → 🎬 Đạo diễn dựng phim** (nút *Kiểm tra* cho biết công cụ
nào đã cài). Mọi công cụ có đường lùi: thiếu thư viện / lỗi → dựng như trước và ghi lý do, không chặn video.

| Việc của đạo diễn | Công cụ (giấy phép) | Kết quả trên video |
|---|---|---|
| **Chọn khoảnh khắc đẹp nhất** của mỗi clip B-roll | [PySceneDetect](https://github.com/Breakthrough/PySceneDetect) (BSD-3) + [OpenCV](https://github.com/opencv/opencv) (Apache-2) | App "xem" từng clip: tìm vết cắt bên trong clip, đo độ nét / sáng / chuyển động, lấy đoạn đẹp nhất — không cắt ngang vết cắt của clip gốc, tránh đoạn fade đen, mờ, rung. Dùng lại clip thì lấy đoạn chưa dùng. |
| **Hình khớp nghĩa lời đọc** | [OpenCLIP](https://github.com/mlfoundations/open_clip) (MIT) — phần AI | AI nhìn từng khung hình và chấm mức khớp với mô tả cảnh → chọn tư liệu và đoạn khớp nhất, không chỉ dựa vào tag người đăng gõ. |
| **Ngữ pháp cảnh quay** | luật dựng phim | Phòng Đạo diễn gắn cỡ cảnh (toàn / trung / cận / chi tiết / flycam), đầu đoạn mở bằng cảnh toàn. Ảnh tĩnh: cảnh toàn lia chậm, cảnh cận đẩy máy vào; không cắt giữa hai chuyển động ngược chiều; một đoạn giữ một hướng lia. Clip đứng im được đẩy máy chậm. |
| **Cắt trước câu + cắt theo nhịp nhạc** | [librosa](https://github.com/librosa/librosa) (ISC) nếu có, không thì bộ dò nhịp numpy | Hình đổi ~0,12 giây trước khi câu mới bắt đầu; có nhạc nền thì điểm cắt rơi đúng phách. Cảnh vẫn 3–9 giây. |
| **Chỉnh màu** | FFmpeg `lut3d` + LUT 3D app tự sinh (không bản quyền) | Clip nhiều nguồn được đồng bộ sáng/độ tươi rồi phủ chung một look: `dien_anh` (mặc định, xanh ngọc–cam), `am_ap`, `lanh_cong_nghe`, `tin_tuc`, `tu_nhien`; vignette nhẹ, hạt phim tuỳ chọn; LUT `.cube` riêng đặt ở `media_library/luts/`. Chữ, slide giữ màu gốc. |
| **Âm thanh phòng mix** | FFmpeg (EQ, de-esser, compressor, loudnorm EBU R128 2 lượt) | Giọng đọc rõ, đều; cả bản mix chuẩn **-14 LUFS**, đỉnh ≤ -1,5 dBTP (chuẩn YouTube). Media QA có dòng cảnh báo ⚠️ nếu lệch. |
| **Phụ đề khớp từng từ** | [stable-ts](https://github.com/jianfch/stable-ts) (MIT) + [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT) — phần AI | Karaoke sáng đúng lúc từng từ được đọc (trước đây chia theo số ký tự). |
| **Giao timeline cho người dựng** | định dạng [OpenTimelineIO](https://github.com/AcademySoftwareFoundation/OpenTimelineIO) (.otio; app tự ghi JSON, không cần cài thư viện — thư viện chưa có bản cho Python 3.14 trên Windows) | Mỗi bản dựng kèm `timeline.otio` (nút **⬇️ Timeline DaVinci Resolve** ở trang Kiểm duyệt): tư liệu gốc đúng đoạn app chọn, lớp chữ, cảnh đã dựng, giọng, nhạc, hiệu ứng, marker từng đoạn. Mở bằng DaVinci Resolve miễn phí (File → Import → Timeline…) hoặc Kdenlive để sửa tay. |

- **Cài đặt:** phần lõi (PySceneDetect, OpenCV) tự cài cùng app; chạy được trên Python 3.11–3.14. **Phần AI** (OpenCLIP + stable-ts + faster-whisper + librosa,
  ~1–2 GB kèm PyTorch CPU và model tải lần đầu): Windows bấm đúp **`start-dao-dien-ai.bat`** (cài luôn giọng đọc thật), hoặc
  `python run.py --with-director-ai`. Chưa cài phần AI thì 2 tính năng AI tự tắt, các tính năng khác vẫn chạy.
- Trang **Kiểm duyệt** có thẻ **🎬 Đạo diễn dựng phim**: số cảnh lấy khoảnh khắc đẹp nhất, số điểm cắt trước câu / theo nhịp, cỡ cảnh,
  look màu, LUFS trước/sau, phụ đề khớp từ hay ước lượng. Chi tiết: `render_v<N>/director_report.json`.
- Tham khảo khi chọn công cụ: các hệ agent dựng video mã nguồn mở nổi bật 2026 ([video-use](https://github.com/browser-use/video-use),
  [OpenMontage](https://github.com/calesthio/OpenMontage)) đều dựa trên FFmpeg + phụ đề theo từng từ + tự soát sau khi dựng; app
  dùng cùng hướng nhưng chỉ lấy thư viện giấy phép thoáng (MIT/BSD/Apache) và chạy được trên máy Windows không GPU.

## 3f. 🎙️ Giọng riêng — huấn luyện VieNeu-TTS bằng giọng của bạn (04/12/2026)
Menu **🎙️ Giọng riêng** dạy VieNeu-TTS v3 Turbo đọc bằng giọng của chủ kênh bằng **LoRA** (theo `finetune/` của repo VieNeu-TTS,
tag `v3.8.6`). Khác clone nhanh từ vài giây audio: LoRA học từ 10–30 phút giọng nên bám sát chất giọng và cách đọc hơn.

**Cần có:** card **NVIDIA ~6 GB VRAM** để huấn luyện (thu giọng thì máy nào cũng được), Internet lần đầu (PyTorch CUDA ~2–3 GB,
bộ công cụ VieNeu vài MB, model gốc từ Hugging Face). Cài: Windows bấm đúp **`start-huan-luyen-giong.bat`**; macOS/Linux
`python run.py --with-voice-train` (cài PyTorch CUDA 12.8 trước, rồi `vieneu[finetune]==3.8.5`; đã có PyTorch bản CPU thì tự cài lại bản CUDA).
Máy **không có card NVIDIA** thì bước này tự bỏ qua, ứng dụng vẫn chạy và vẫn thu giọng được. Cài bộ huấn luyện lỗi cũng chỉ cảnh báo, không chặn
ứng dụng. Nên dùng Python 3.12/3.13 (Python 3.14 còn mới, có thể chưa có PyTorch CUDA).

**Các bước trong app:**
1. **Máy của bạn có huấn luyện được không?** — app kiểm tra GPU, VRAM, thư viện; bấm **Tải bộ công cụ huấn luyện** (zip tag `v3.8.6` từ GitHub, mạng chặn file nén thì tự `git clone`).
2. **Tạo giọng** — đặt tên (tên này hiện trong danh sách giọng đọc), giới tính, mô tả, và **bắt buộc tích xác nhận** đây là giọng của bạn hoặc người đọc đã đồng ý (đặc tả mục TTS: không clone giọng người khác).
3. **Phòng thu** — đọc lần lượt 158 câu mẫu (`configs/voice_script_vi.txt`: câu dẫn chuyện, câu hỏi, số liệu, đơn vị, từ tiếng Anh, sát nội dung kênh). Bấm **Ghi** hoặc phím cách, đọc, bấm **Dừng**: clip tự gửi lên, đổi sang WAV 48 kHz, cắt khoảng lặng và **chấm chất lượng** (độ dài 3–15 giây, im lặng, rè/clipping, ồn nền, tốc độ đọc lạ). Clip đạt → tự sang câu kế; thu lại một câu thì bản cũ bị thay. Có thể dán bài luận cũ để thêm câu đúng văn phong kênh. Trình duyệt tắt khử ồn/tự chỉnh âm lượng khi thu để giữ giọng tự nhiên.
4. **Đã có file ghi âm?** — tải từng clip kèm lời đọc, hoặc một **.zip** gồm `metadata.csv` (`ten_file.wav|lời đọc`) + audio.
5. **Huấn luyện LoRA** — cần tối thiểu 40 câu đạt và 5 phút (nên 100–300 câu, 10–30 phút). Chọn mức *Nhanh / Chuẩn / Kỹ / Bám sát chất giọng*. App chạy lần lượt `prepare_dataset.py` → `train_lora.py --merge` → `make_voice.py --default` trong tiến trình riêng (không chặn máy chủ, **Huỷ** được), hiện bước, loss, `acc_cb0`, thời gian còn lại và nhật ký. GPU < 8 GB tự bật gradient checkpointing và giảm batch; GPU không có bf16 thì chạy fp32. Lỗi thường gặp (hết VRAM, thiếu thư viện, không tải được model, `acc_cb0` gần 0 do lời đọc không khớp audio) được giải thích bằng tiếng Việt. Mỗi lúc chỉ huấn luyện một giọng; app tắt giữa chừng thì lượt đó được đánh dấu *bị gián đoạn*.
6. **Dùng giọng này cho video** — app đặt `vieneu_custom_model` = thư mục model đã merge và giọng mặc định = giọng riêng. Adapter `vieneu_local` nạp `Vieneu(mode="v3turbo", backbone_repo=<model>, backend="pytorch")` (đường ONNX/CPU của VieNeu chỉ có model gốc, nên máy không GPU vẫn đọc được nhưng chậm). Khoá cache TTS đổi theo model → video sau đọc bằng giọng mới, không lấy audio cũ. **Đọc thử** ngay trên trang; **Về giọng có sẵn** để quay lại 25 giọng preset. Chỉ dùng được với cách chạy VieNeu `auto`/`vieneu_local` (server `vieneu_http` riêng chưa hỗ trợ nạp model giọng riêng).

Dữ liệu nằm ở `data/voice_lora/<tên-giọng>/` (`project.json`, `dataset/raw_audio`, `dataset/metadata.csv`, `output/<tên>/merged`, `train.log`);
bộ công cụ ở `data/tools/VieNeu-TTS-3.8.6/`. Máy thu giọng không có GPU: chép cả thư mục `data/voice_lora/<tên-giọng>` sang máy có GPU đã cài
app, huấn luyện ở đó, rồi dùng luôn trên máy đó. Video dùng giọng AI vẫn được khai báo *nội dung tổng hợp* khi tải lên theo Thiết lập YouTube.
Mã: `services/tts/voice_lora.py`, API `/api/voice-lora/*`, trang `frontend/app/giong-rieng`, test `tests/test_voice_lora.py`.

## 3b. Ngân sách AI và bộ não phòng ban

### Ban Tài chính — trần chi tiêu cứng
Mặc định **50 USD/tháng** cho Claude + ChatGPT (chỉnh ở **Thiết lập → Ngân sách AI**). Trước *mọi* lần gọi AI, ứng dụng giữ chỗ chi phí xấu nhất (token vào ước tính dư + toàn bộ `max_tokens` ra). Chạm bất kỳ trần nào thì **không gọi**, video dừng ở `NEEDS_REVIEW` với lý do `BLOCKED_BY_BUDGET`, bấm **Chạy tiếp** khi có ngân sách.

| Trần | Mặc định | Ghi chú |
|---|---|---|
| Tháng | 50 USD, giữ lại 5% phòng sai số → chi tối đa 47,5 USD | cứng |
| Ngày | phần còn lại của tháng ÷ số ngày còn lại, **không quá 2× bình quân** (~3,2 USD) | chống một ngày tiêu quá tay |
| Phòng ban | Săn tin 14%, Nghiên cứu 22%, Biên kịch 35%, Biên tập 6%, Bài luận 10%, Đào tạo 3%, Tăng trưởng 2%, Đạo diễn hình ảnh 8% (gồm ảnh fal.ai) | một phòng không ăn hết phần của phòng khác |
| Mỗi video | 0,75 USD (đủ cho ResearchPack + kịch bản + 3 lần viết lại) | |
| Số tin | Autopilot tối đa **3 tin/ngày**, chỉ mở tin mới khi còn đủ tiền cho một video | |

Sổ cái (`budget_ledger`) được ghi bằng session riêng và commit ngay, nên job lỗi hay rollback cũng không làm mất dấu tiền đã tiêu. Xem ở trang **Bộ não AI & Ngân sách**.

Cách tiết kiệm đã bật sẵn: Phòng Săn tin dùng **Claude Haiku 5.5** (0,10/0,50 USD mỗi 1 triệu token), Nghiên cứu và Biên kịch dùng **Sonnet 5.5** (2/10 USD); prompt caching cho system prompt dài (đọc cache chỉ 5% giá); bỏ qua tin không thuộc chủ đề xe điện trước khi gọi AI; câu hỏi lặp lại lấy từ bộ nhớ ($0).

**Ước tính** (bảng giá 11/2026, chưa đo với key thật): một video khoảng 0,25–0,35 USD (ResearchPack ~0,04 + kịch bản ~0,12 + trung bình một lần viết lại), tách claim ~0,001 USD/bài. 3 video/ngày × 30 ngày ≈ **25–32 USD/tháng**, dưới trần 50 USD.

### Bộ não phòng ban — học từ Claude/ChatGPT rồi tự viết
Mỗi phòng (Săn tin, Nghiên cứu, Biên kịch, Biên tập, Bài luận, Ban Đào tạo) là một bộ não độc lập: bộ nhớ riêng, bài học riêng, hồ sơ năng lực riêng, trần ngân sách riêng. Mỗi đề bài đi theo thứ tự:

1. **Bộ nhớ** — đề y hệt đã hỏi thầy → dùng lại, $0.
2. **Trò tự làm** — model mã nguồn mở chạy trên máy bạn qua [Ollama](https://ollama.com) (mặc định `qwen2.5:7b-instruct`), $0. Chỉ khi phòng đã **tốt nghiệp**; vẫn gửi thầy kiểm tra ngẫu nhiên 15% số việc.
3. **Thầy** — Claude (hoặc ChatGPT nếu bật, có thể luân phiên cả hai), tốn tiền, luôn qua Ban Tài chính. Hết ngân sách → nhờ trò; trò không làm được → dừng.
4. **Học** — câu trả lời của thầy được lưu. Trò làm thử cùng đề (miễn phí, chạy nền) và được chấm: đúng schema, qua QA nghiệp vụ, nội dung đủ giống thầy. Đạt ≥ 80% trong 20 lần gần nhất (tối thiểu 10) → tốt nghiệp. Trượt nhiều → tự hạ cấp.

Cấp bậc: Học việc → Tập sự → Thành thạo (tốt nghiệp) → Chuyên gia → **Bậc thầy** (≥ 40 lần đạt, tỷ lệ đạt ≥ 95% trên đủ 20 lần gần nhất). Ở cấp Bậc thầy phòng tự làm hoàn toàn: không gửi thầy kiểm tra ngẫu nhiên nữa (`agent_master_audit_rate`, mặc định 0); thầy chỉ được gọi khi bài của trò không qua QA. Đặt phòng ở *Chỉ trò tự làm* nếu muốn không bao giờ gọi thầy.

Nguồn học khác, không tốn tiền: kịch bản trượt Script QA (thành bài học, bản lỗi không được dùng lại), chủ kênh duyệt (bản duyệt thành ví dụ mẫu), chủ kênh yêu cầu sửa/loại (thành bài học), tốc độ đọc đo từ audio thật, claim đã xác minh (thành kho kiến thức). Mỗi Chủ nhật, Ban Đào tạo dùng Haiku đúc kết bài học thành **sổ tay văn phong** cho từng phòng.

**Kỳ vọng thực tế:** model 7B chạy trên máy viết kém Claude một bậc rõ rệt, nhất là kịch bản 10 phút. Hệ thống không "biến thành Claude"; nó giảm số lần phải gọi Claude ở những việc trò đã làm đạt chuẩn, và mọi kịch bản do trò viết vẫn phải qua Script QA và chủ kênh duyệt. Thường Phòng Săn tin tốt nghiệp trước, Biên kịch sau cùng (hoặc không). Máy cần khoảng 8 GB RAM trống cho model 7B; chạy CPU mất vài phút cho một kịch bản. Ứng dụng **không fine-tune** model từ câu trả lời của Claude/ChatGPT (điều khoản của cả hai hạn chế việc này); "học" là bộ nhớ + truy xuất + bài học + ví dụ mẫu đưa vào prompt.

Cài trò: cài Ollama → `ollama pull qwen2.5:7b-instruct` → **Thiết lập → Bộ não phòng ban → Địa chỉ Ollama** = `http://localhost:11434`. Mỗi phòng có thể đặt *Tự động*, *Chỉ nhờ thầy* hoặc *Chỉ trò tự làm* ở trang **Bộ não AI & Ngân sách**.

Dùng thêm ChatGPT: nhập OpenAI API key, tên model, và **bắt buộc** khai giá trong *Bảng giá bổ sung*, ví dụ `{"ten-model": [gia_vao, gia_ra]}` (USD/1 triệu token). Không biết giá thì Ban Tài chính từ chối gọi.

### Kênh mẫu — học từ kênh nhiều view, làm video mới cho kênh mình

Menu **Kênh mẫu**: dán **cả danh sách kênh**, mỗi dòng một link (`https://www.youtube.com/@tenkenh`, `/channel/UC…`, `/c/…` hoặc link một video của kênh; tối đa 50 kênh mỗi lần) → **Đọc & review các kênh**. App đọc và phân tích lần lượt từng kênh rồi **xếp hạng chung mọi chủ đề** ở bảng *⭐ Nội dung đáng làm nhất*. Điểm 0–100 gồm: video mẫu vượt mức bình thường của chính kênh đó bao nhiêu lần (40 điểm; kênh nhỏ có video bùng nổ không thua kênh lớn), Phòng Nghiên cứu chấm độ hợp kênh 1–10 (30), độ mới của video mẫu (15), số câu hỏi khán giả còn bỏ ngỏ (15), cộng 10 điểm cho mỗi kênh mẫu khác cũng hút view với chủ đề đó (tối đa 20). Autopilot làm theo thứ tự điểm này.
1. **Đọc** (chỉ đọc, YouTube Data API bằng kênh bạn đã kết nối): toàn bộ video công khai (tối đa `ref_videos_max`, mặc định 300) — tiêu đề, mô tả, tag, thời lượng, lượt xem/thích/bình luận — và bình luận nổi bật của 15 video nhiều view nhất. YouTube không cho đọc lời thoại/phụ đề video của kênh khác, và app cũng không cần.
2. **Phân tích** (Phòng Nghiên cứu): vì sao kênh nhiều view (chủ đề, kiểu tiêu đề, độ dài, khán giả) và **10–15 chủ đề mới** hợp với *Mô tả kênh của bạn*: góc nhìn khác, đào sâu hơn, trả lời câu hỏi người xem còn bỏ ngỏ. Chủ đề gần như chép tiêu đề video mẫu bị loại.
3. **Tự nghiên cứu**: mỗi chủ đề tìm tư liệu từ nguồn gốc (Wikipedia/SearXNG/Brave như Phòng Bài luận + tin báo đã quét), tách dữ kiện có trích nguồn rồi đi qua đúng quy trình video dài ≥ 10 phút → tải lên RIÊNG TƯ. Kịch bản được dặn không nhắc, không chép kênh mẫu. Không tìm được tư liệu → chủ đề "Thiếu tư liệu", không bịa video.
4. **Lịch mỗi ngày**: `hot_news_per_day` video **tin nóng** (mặc định 1), các suất còn lại của chỉ tiêu (mặc định 3 − 1 = 2) **theo kênh mẫu**, chủ đề điểm cao nhất làm trước. Chưa có kênh mẫu / hết chủ đề → làm tin nóng như cũ. Kênh mẫu tự đọc lại mỗi 7 ngày hoặc khi còn dưới 3 chủ đề. Mỗi chủ đề có nút **Làm video ngay** / **Bỏ qua**.

Vì sao không chép: YouTube coi video làm lại từ nội dung người khác là *nội dung dùng lại* (không cho kiếm tiền), và chủ kênh gốc có thể báo vi phạm bản quyền. Chủ đề và ý tưởng thì không ai giữ bản quyền.

### 🎯 Mục tiêu kênh — chỉ tiêu rõ ràng, đo bằng số liệu thật

Thẻ **🎯 Mục tiêu kênh** ở đầu Bảng điều khiển và trang Tăng trưởng & KPI:
- **Chỉ tiêu video**: hôm nay / 7 ngày / tháng (mặc định **3 video/ngày** = Thiết lập → Ngân sách AI → *Chỉ tiêu video mỗi ngày*). Video tính là **xong khi đã tải lên YouTube**, không phải khi mới bắt đầu. Có nhịp theo giờ (đủ chỉ tiêu trước 20:00), số video còn cần mỗi ngày để đủ chỉ tiêu tháng, biểu đồ 7 ngày.
- **Mục tiêu kênh theo KPI** (từ Ban Tăng trưởng): lượt xem/ngày cần có, doanh thu tháng + dự báo, người đăng ký và giờ xem cho YPP kèm tốc độ hiện tại và số ngày ước tính để đạt.
- **Điểm nghẽn** xếp từ nặng tới nhẹ, có nút sửa: Autopilot/lịch quét tắt, thiếu tin đủ điểm, ngân sách không đủ cho chỉ tiêu (kèm số tiền cần), trần video/tuần, máy dựng chậm (giờ máy mỗi video → tối đa bao nhiêu video/ngày), video chờ bạn xử lý, video riêng tư chờ công khai, YouTube khoá riêng tư (project chưa audit), chưa đặt KPI.
- Mỗi sáng gửi Telegram: hôm qua đạt bao nhiêu, chỉ tiêu hôm nay, điểm nghẽn.

Cách app giữ đúng chỉ tiêu:
- Chỉ tiêu của bạn là **sàn**: Ban Tăng trưởng chỉ được nâng (khi KPI cần nhiều video hơn), không hạ. Thiếu ngân sách thì báo rõ, không lặng lẽ làm ít đi.
- **Video hỏng hoặc phải chờ bạn không chiếm suất**: Autopilot mở tin khác để bù (tối đa gấp đôi chỉ tiêu mỗi ngày, vẫn trong trần ngân sách).
- **Bù mỗi 10 phút**: còn thiếu so với chỉ tiêu thì mở tin tiếp theo ngay, chạy nền (không đợi lượt quét 3 giờ), tối đa *Số job chạy song song*; hết tin thì quét lại (tối đa 1 lần/giờ); đang chậm thì lấy thêm tin từ ngưỡng shortlist. Nút **Bù chỉ tiêu ngay** làm việc này tức thì.

### Ban Tăng trưởng — theo dõi kênh và chạy theo KPI doanh thu tháng
Trang **Tăng trưởng & KPI**: nhập KPI doanh thu quảng cáo mỗi tháng (USD). Ban Tăng trưởng đọc **YouTube Analytics** của kênh qua OAuth chính thức (chỉ đọc), mỗi sáng 6:23 hoặc khi bấm **Đồng bộ & lập kế hoạch**:

1. **Đồng bộ** ($0): lượt xem, giờ xem, người đăng ký, doanh thu quảng cáo ước tính (`estimatedAdRevenue`) theo ngày ~62 ngày gần nhất; top 200 video trong 28 ngày; giờ xem 365 ngày.
2. **Tính KPI** ($0): đã kiếm trong tháng, dự báo cuối tháng (tốc độ 7 ngày gần nhất), còn thiếu, RPM 28 ngày, lượt xem/ngày cần có, lượt xem trung bình của một video mới.
3. **Tự chỉnh kế hoạch** ($0, khi bật *Ban Tăng trưởng tự áp dụng kế hoạch*): số video/ngày cho Autopilot (đang thiếu KPI thì không bao giờ giảm; vượt rõ thì có thể giảm để tiết kiệm), và ưu tiên trụ cột P1/P2/P3 theo doanh thu (hoặc lượt xem) mỗi video, mỗi trụ cột giữ tối thiểu 15% để tiếp tục thử. Luôn nằm trong: trần ngân sách AI, *Trần số video/ngày Ban Tăng trưởng được đặt* (mặc định 6) và *Tối đa video/tuần*. Ưu tiên trụ cột chỉ đổi thứ tự tin; ngưỡng điểm và kiểm chứng claim giữ nguyên.
4. **Việc chỉ chủ kênh làm được**: công khai video đang riêng tư (video riêng tư không có doanh thu), nâng trần đang chặn KPI (ghi rõ trần nào), bật Autopilot/lịch quét, kết nối lại kênh để cấp quyền Analytics.
5. **Bản ghi nhớ chiến lược** (tối đa 1 lần/tuần, Claude Haiku, phần ngân sách 2% ≈ 0,95 USD/tháng): chẩn đoán, hành động (agent/chủ kênh), thử nghiệm, rủi ro, và *định hướng cho Phòng Biên kịch*. Định hướng này được đưa vào kịch bản như ghi chú biên tập, không phải dữ kiện. Prompt cấm mọi cách vi phạm chính sách YouTube (mua lượt xem, sub4sub, nội dung lặp hàng loạt, tiêu đề sai sự thật).

**Kết nối:** kênh đã kết nối trước bản này cần bấm **Kết nối kênh YouTube** lại để cấp thêm quyền `yt-analytics.readonly` và `yt-analytics-monetary.readonly`. Doanh thu chỉ đọc được khi kênh đã vào YouTube Partner Program; nếu chưa, Ban Tăng trưởng đặt sản lượng ở mức cao nhất trong trần để tăng giờ xem và người đăng ký, và hiện tiến độ điều kiện YPP (1.000 người đăng ký + 4.000 giờ xem công khai/12 tháng; người đăng ký mới từ 01/02/2027 cần 8.000 giờ).

**Không làm:** không tự công khai video, không sửa tiêu đề/mô tả video trên kênh, không tự tăng trần chi tiêu. Riêng ảnh thumbnail do agent CTR đổi khi tỷ lệ nhấp dưới ngưỡng (xem mục *Tạo lại thumbnail và agent theo dõi CTR*). Mọi lần chạy được lưu ở *Lịch sử chạy* và audit log.

**Kỳ vọng thực tế:** KPI là mục tiêu để điều phối, không phải cam kết. Mô hình "cần bao nhiêu video/ngày" là ước tính thô từ số liệu 28 ngày; cuối tháng, video mới chưa kịp có nhiều lượt xem. Kênh dùng giọng AI cần mỗi video có giá trị phân tích riêng để giữ điều kiện kiếm tiền.

### Phòng Bài luận — tự research web và viết bài luận theo chủ đề
Trang **Bài luận**: nhập chủ đề, yêu cầu, kiểu bài (nghị luận, phân tích, thuyết minh, so sánh), số từ.

1. **Lập kế hoạch tìm kiếm** — tách chủ đề thành 4–6 truy vấn (trò gợi ý nếu có Ollama, không thì dùng khuôn), $0.
2. **Research** — Wikipedia (API chính thức, không cần key), thêm SearXNG tự cài hoặc Brave Search API (gói miễn phí) nếu cấu hình ở **Thiết lập → Phòng Bài luận**. Trang web được tải với robots.txt, giãn cách, giới hạn dung lượng, không vượt paywall, không gọi địa chỉ nội bộ. Các đoạn liên quan nhất (BM25) được gom thành **hồ sơ tư liệu** đánh số `S1, S2…`. Không gọi AI ở bước này, $0.
3. **Viết** — qua bộ não phòng ban. Thầy mặc định **luân phiên Claude và ChatGPT** để trò học cách viết của cả hai; thầy và trò nhận cùng một hồ sơ tư liệu. Trò được đưa một bài mẫu của mỗi thầy cho chủ đề gần nhất và “mục tiêu cấu trúc” là trung bình các bài của thầy (số phần, độ dài đoạn, mật độ trích dẫn, có phản biện). Trang Bộ não hiển thị bảng so sánh cách viết Claude / ChatGPT / trò.
4. **QA không dùng AI** — đúng cấu trúc và độ dài; mọi `[S…]` trỏ tới nguồn có thật trong hồ sơ; đủ số nguồn; mỗi đoạn thân bài có trích dẫn; đoạn văn bám nguồn (≥ 45% từ ngữ có trong nguồn được trích); **mọi con số phải có trong tư liệu**; không lời dẫn kiểu “dưới đây là”, không chèn link. Bài của trò trượt QA → thầy viết lại, trò bị trừ điểm.
5. **Chủ kênh** duyệt (hoặc sửa rồi duyệt → bản sửa thành bài mẫu tốt nhất), góp ý (thành bài học), loại (không dùng làm mẫu). Tải bài kèm danh mục nguồn dạng `.md`.

Chi phí: một bài 1.200 từ do Sonnet 5.5 viết khoảng 0,05–0,10 USD; phần ngân sách của phòng là 10% trần tháng (~4,75 USD ≈ 50–70 bài). Ở cấp Bậc thầy: $0. Chế độ DEMO dùng tư liệu giả lập `fixtures/research_demo.json` (bật *DEMO vẫn tìm trên mạng thật* để thử với Wikipedia); chưa có thầy lẫn trò thì ra bản nháp ghép trích đoạn gắn nhãn DEMO.

**Kỳ vọng thực tế:** bài luận dài do model 7B viết sẽ kém Claude/ChatGPT về lập luận và câu chữ; QA chỉ bảo đảm bài đúng khuôn và bám nguồn, không bảo đảm hay. Muốn lên Bậc thầy nhanh và chắc hơn, dùng model trò lớn hơn nếu máy đủ mạnh (ví dụ `qwen2.5:14b-instruct`, cần ~16 GB RAM) và duyệt/sửa bài thường xuyên.

## 4. Kiến trúc

```
backend/ev_studio/
  api/main.py            FastAPI — các route trong mục L (không có route publish)
  workers/jobs.py        13 job: FactCheck, Research, Script, TTS, Media, Storyboard, Render, SEO, MediaQA,
                         UploadPrivate, NotifyTelegram, RefreshStatus (+ NewsIngestion trong services/ingest.py)
  workers/orchestrator.py  idempotency key + checkpoint, retry exponential backoff, lease theo story
  workers/executor.py    thread pool (inline) hoặc Celery (JOB_EXECUTOR=celery)
  workers/schedules.py   APScheduler: quét tin mỗi 3h + Autopilot; RefreshStatus mỗi 6h (chỉ khi bật); Ban Tăng trưởng 6:23 hằng ngày
  state_machine.py       DISCOVERED → … → EDITOR_REVIEW → APPROVED_PRIVATE / REVISION_REQUESTED / REJECTED / PUBLISHED_MANUALLY_OBSERVED
  services/              sources, ranker, fact_checker, claude_writer, script_qa, tts/, media/, storyboard,
                         subtitles, renderer, thumbnail, seo, media_qa, youtube/, telegram/
  services/director/     Đạo diễn dựng phim: footage, semantic, grammar, rhythm, grade, audio, align, timeline (mục 3e)
prompts/youtube_script_10min.md   Mục III nguyên văn (Claude đọc từ file, không hard-code)
prompts/pillars/P1|P2|P3.md       hồ sơ trụ cột
prompts/reference/…               Mục IV nguyên văn (tham khảo văn phong)
frontend/                         Next.js 15 + TypeScript (xuất tĩnh → backend/ev_studio/web_dist, backend phục vụ)
migrations/                       Alembic
tests/                            335 test
run.py, start.bat, start.sh       chạy bằng một lệnh
backend/ev_studio/runtime_config.py  cấu hình API lưu mã hoá trong DB
backend/ev_studio/agents/            Ban Tài chính (budget, pricing) + bộ não phòng ban (brain, memory, teachers, learning, writer) + Ban Tăng trưởng (growth)
backend/ev_studio/error_log.py       Nhật ký lỗi: WARNING+ của ev_studio.* → bảng error_logs (che secret, gộp lỗi trùng)
```

**Ba loại duyệt được tách riêng:**
- (a) Xác minh tin và claim: chặn ngay từ khâu sản xuất.
- (b) Media QA (15 kiểm tra, gồm mức nhạc nền: codec, 1080p, 30fps, AAC 48k, thời lượng, không dưới 10 phút, đen hình, đứng hình, clipping, giấy phép, nguồn, thumbnail, font, SHA-256…): chặn upload.
- (c) Chủ kênh duyệt video cuối trên Telegram hoặc dashboard: **không** kích hoạt công khai.

## 5. Vận hành
- **Backup:** dump Postgres (`pg_dump`) và thư mục artifacts (volume `artifacts`). Artifact là immutable, có checksum, và được ghi qua file tạm rồi đổi tên nguyên tử.
- **Gia hạn token:** client Google tự refresh rồi ghi đè token đã mã hoá. Nếu refresh thất bại, story chuyển `NEEDS_REVIEW` với lý do `BLOCKED_BY_CREDENTIALS`, và chủ kênh cần kết nối lại kênh.
- **Mất mạng:** retry theo backoff. Upload dùng resumable. Sau mỗi lần insert, video id được lưu ngay. Trước khi upload lại, hệ thống tìm video theo tag `evcs-<hash>` để không đăng trùng. Bấm **Chạy tiếp / thử lại** sẽ resume từ checkpoint.
- **Nhật ký lỗi** (menu bên trái): mọi cảnh báo và lỗi của tool — quét tin, Claude, giọng đọc, tư liệu, dựng video, YouTube, Telegram, lịch chạy, API — được ghi lại kèm thời gian, số lần lặp, video và job liên quan, traceback và **gợi ý xử lý** bằng tiếng Việt. Lọc theo mức độ, nguồn, thời gian hoặc tìm kiếm. Bấm **Đã xử lý** khi đã khắc phục (nếu lỗi tái phát sẽ mở nhóm mới). **Sao chép báo cáo lỗi** để gửi cho người hỗ trợ. Key và token luôn được che trước khi lưu. Bảng giữ tối đa 5.000 nhóm lỗi gần nhất; nút **Xoá lỗi đã xử lý** chỉ xoá lỗi đã đánh dấu. Bảng điều khiển hiện cảnh báo khi còn lỗi chưa xử lý, và trang video có đường dẫn tới lỗi của riêng video đó.
- **Kiểm tra định kỳ:** `PYTHONPATH=backend python3 scripts/check_privacy.py` (sẽ fail nếu có video nào không private mà chưa được ghi nhận là chủ kênh tự công khai).
- **Chi phí** (ước tính, tham khảo):
  - Claude/ChatGPT: xem mục 3b. Trần cứng theo tháng/ngày/phòng ban/video; sổ cái ở `/api/budget`, bảng giá ở `agents/pricing.py` (bổ sung qua `model_prices_json`).
  - VieNeu: chạy CPU, khoảng 1–3 lần thời gian thực cho 10 phút audio (tuỳ CPU). Có GPU thì nhanh hơn nhiều.
  - Render: khoảng 3–6 phút CPU cho mỗi video 10 phút 1080p (preset veryfast).
  - YouTube: quota `videos.insert` dùng bucket riêng từ 11/2026, xem số hiện hành trong Google Cloud Console.

## 6. Giới hạn đã biết (trung thực)
- Chưa chạy với credential thật (Anthropic, Google OAuth, Telegram, Pixabay, Pexels) và chưa có model weights VieNeu. Các adapter thật đã được viết đúng API và test bằng mock HTTP, nhưng nghiệm thu thật vẫn là **BLOCKED_BY_CREDENTIALS**.
- Giọng riêng (LoRA): chưa huấn luyện thật ở máy build (không có GPU, không tải được model từ Hugging Face). Đã kiểm tra: tải bộ công cụ VieNeu `v3.8.6` thật, tham số dòng lệnh khớp script gốc, đường dẫn qua được `safe_path` gốc, ghi âm trong trình duyệt (micro giả lập) → chấm clip; toàn bộ luồng prepare → train → make_voice → kích hoạt chạy với script giả lập in đúng định dạng log của VieNeu. Lượt huấn luyện đầu trên máy có GPU nên xem kỹ nhật ký.
- Phụ đề khớp từng từ (stable-ts) chỉ chạy khi đã cài phần AI của bộ Đạo diễn; chưa thử với giọng VieNeu thật. Không cài thì phụ đề căn theo mốc thời gian thật của từng segment TTS.
- Chọn khoảnh khắc đẹp nhất / chỉnh màu / chuẩn âm lượng đã test trên clip tổng hợp; chưa chạy với tư liệu Pixabay thật. OpenCLIP chưa chạy thật ở máy build (không tải được model).
- Chưa có vision tự kiểm tra mẫu xe trong ảnh. Ảnh gắn mẫu xe khác chủ đề tự động bị dán nhãn "minh họa"; ảnh không ghi mẫu xe cũng bị coi là minh họa.
- Dashboard dùng CSS thuần thay cho Tailwind, để giảm phụ thuộc build.
- `run.py` đã được chạy thử trên Linux từ thư mục sạch (tạo `.venv`, cài thư viện, migrate, phục vụ giao diện). Chưa thử trên máy Windows thật; đường dẫn FFmpeg, font và venv đã được viết để chạy được trên Windows.
