# Sidekick 🎙️✋

**Sidekick** là AI agent trợ lý cá nhân chạy ngay trên máy bạn: nói chuyện bằng giọng (tiếng Việt, xen tiếng Anh) hoặc nhắn tin, điều khiển bằng cử chỉ ngón tay. Nó làm việc giúp bạn (mở app/web, nhắc việc, hẹn giờ, ghi chú, tra web, thời tiết, đọc tài liệu) và trả lời mọi câu hỏi.

> *"Bật YouTube giúp tôi"* → mở ngay (lệnh quen thuộc được xử lý trực tiếp, không cần chờ mô hình ngôn ngữ).
> *"Nhắc mình gọi mẹ lúc 8 giờ tối"* → đặt lời nhắc, tới giờ thì kêu và đọc to.

## Kiến trúc

```
🎤 Micro → VAD (webrtcvad) → STT (faster-whisper) ─┐
                                                   ├→ RAG (bge-m3 + LanceDB) → LLM (Ollama) → TTS (Piper) → 🔊
📷 Camera → MediaPipe Hands → cử chỉ ngón tay ─────┘          ▲ cử chỉ có thể ngắt lời ngay
```

Giọng nói (hoặc bàn phím) và camera chạy ở các luồng riêng, cùng đẩy sự kiện vào một hàng đợi; luồng chính xử lý lần lượt. Trong lúc Sidekick đang nói, micro tạm ngừng nghe để không tự nghe lại chính mình.

| Thành phần | Công nghệ |
|---|---|
| Nhận dạng giọng nói | Whisper large-v3-turbo (faster-whisper, chạy trên GPU), tự sửa từ tiếng Anh bị phiên âm ("du túp" → YouTube) |
| Phát hiện lời nói | webrtcvad |
| LLM | Qwen 2.5 qua Ollama |
| Kho kiến thức | bge-m3 (đa ngôn ngữ) + LanceDB |
| Tổng hợp giọng nói | Piper, kèm từ điển phát âm từ tiếng Anh |
| Cử chỉ tay | MediaPipe Hand Landmarker |

## Yêu cầu

- Python 3.12 và [uv](https://docs.astral.sh/uv/)
- [Ollama](https://ollama.com)
- Micro (và webcam cho phần cử chỉ)
- Khuyến nghị GPU NVIDIA ≥ 6GB VRAM (chạy được trên CPU nhưng chậm)

## Cài đặt

```bash
git clone <repo-url> && cd sidekick
uv sync
cp config.example.toml config.toml   # sửa đường dẫn model, micro... nếu cần
uv run sidekick-setup                # tải LLM, embedding, Whisper, giọng Piper
uv run sidekick-ingest               # nạp thư mục knowledge/ vào kho kiến thức
```

## Sử dụng

### App cửa sổ chat (kiểu Messenger)

```bash
uv run sidekick-app
```

**Nói chuyện:** bấm nút 🎤 rồi nói (nói xong tự gửi, hoặc bấm lần nữa để gửi ngay), hoặc **giữ phím G** để nói và thả ra để gửi. 

**Không cần bấm vào cửa sổ:** đang dùng app nào cũng được, **giữ phím Ctrl phải** để nói, thả ra để gửi (cửa sổ bạn đang dùng vẫn giữ nguyên); **nhấn nhanh Ctrl phải** để nhảy vào ô chat gõ chữ. Bấm Ctrl phải kèm phím khác (Ctrl+C...) thì Sidekick bỏ qua. Đổi phím bằng `global_hotkey` trong `config.toml` (`right_alt`, `caps_lock`, `scroll_lock`, `pause`, `f8`...; `""` để tắt).

Micro chỉ thu âm lúc đó, không nghe lén tiếng nhạc/video xung quanh (đổi `voice_mode = "always"` nếu muốn luôn nghe).

Sidekick là một **chú robot** 🤖 trong cửa sổ chat nhỏ gọn, đổi nét mặt theo trạng thái: chớp mắt khi chờ, đèn ăng-ten đỏ khi nghe, mắt đảo qua lại khi suy nghĩ, miệng mấp máy khi nói. Cửa sổ lần đầu mở ở **góc phải dưới màn hình và luôn nổi trên các cửa sổ khác**; kéo đi chỗ khác thì lần sau mở lại đúng chỗ đó (vị trí lưu ở `data/window.json`, xóa file để về lại góc). (tắt bằng `always_on_top = false` / `window_bottom_right = false`, đổi cỡ bằng `window_width` / `window_height` trong `config.toml`). Cửa sổ chat có bong bóng hội thoại, trạng thái *đang nghe / đang suy nghĩ / đang nói*, nút bật/tắt micro và camera, khung xem camera nhỏ, các nút thay cho cử chỉ (⏸ Tạm dừng, ▶ Tiếp tục, ⏹ Dừng hẳn). Tự bật Ollama nếu chưa chạy. Log ghi ở `data/sidekick.log`.

Trên Windows, chạy một lần để có icon **Sidekick** trên Desktop và Start Menu (ghim được lên taskbar):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\create-shortcuts.ps1
```

### Dòng lệnh

Bấm đúp `Sidekick.bat` / `Thu-cu-chi.bat`, hoặc:

```bash
uv run sidekick                # nói chuyện bằng giọng nói
uv run sidekick --text         # gõ câu hỏi (tiện để thử)
uv run sidekick --list-mics    # xem danh sách micro
uv run sidekick --mic 1        # chọn micro
uv run sidekick --show-camera  # hiện cửa sổ camera để xem tay được nhận thế nào
uv run sidekick --no-camera    # chỉ dùng giọng nói
uv run sidekick-gestures       # chỉ thử cử chỉ (không cần LLM)
```

Nói **"thoát"** để dừng, **"làm mới"** để xóa lịch sử và đổi chủ đề.

### Cử chỉ ngón tay

Giơ tay **lên ngang mặt, gần camera** và **giữ khoảng 1 giây** (tay đang gõ phím hay để dưới bàn sẽ được bỏ qua):

| Cử chỉ | Tác dụng |
|---|---|
| 🖐️ Xòe cả bàn tay | Tạm dừng (ngừng nói ngay giữa câu) |
| 👍 Ngón cái chỉ lên | Tiếp tục nói từ chỗ vừa dừng |
| ✊ Nắm tay | Dừng hẳn |
| 🤙 Ngón cái + ngón út, giữ 2 giây | Tắt app |

Camera mặc định tắt cho nhẹ máy; bấm nút 📹 hoặc **phím C** (khi cửa sổ Sidekick đang được chọn và không gõ trong ô chat) để bật, bấm lần nữa để tắt. Nếu nhận sai, chạy `uv run sidekick-gestures` để xem trực tiếp và chỉnh ngưỡng trong `src/sidekick/gestures.py`.

## Trợ lý cá nhân: nhờ Sidekick làm việc

Cứ nói tự nhiên hoặc nhắn tin:

| Ví dụ | Sidekick làm gì |
|---|---|
| "Nhắc mình họp lúc 3 giờ chiều", "hẹn giờ 25 phút" | ⏰ Đặt lời nhắc (lưu ở `data/reminders.json`, còn nguyên khi tắt mở lại). Tới giờ: kêu "ting", hiện thẻ nhắc và đọc to |
| "Xem lịch hẹn", "mình có lịch gì không", "hủy nhắc họp" | 🗓️ Xem / hủy việc đã lên lịch và lời nhắc. Hoặc bấm nút 🗓️ trên cùng cửa sổ: bảng Lịch hẹn liệt kê giờ chạy, còn bao lâu, bấm 🗑 để hủy |
| "Mở VS Code", "mở Zalo", "mở máy tính" | 🚀 Mở ứng dụng có trong Start Menu |
| "Mở YouTube", "mở github.com" | 🌐 Mở trang web |
| "Mở thư mục Downloads" | 📂 Mở thư mục |
| "Tìm giúp mình giá vàng hôm nay", "tin tức công nghệ mới nhất" | 🔎 Tìm trên web (DuckDuckGo) và tóm tắt, kèm nguồn |
| "Thời tiết Hà Nội thế nào?" | 🌤️ Thời tiết hiện tại và trong ngày (wttr.in) |
| "Nhắn Minh Thư là tối nay 8 giờ họp" | ✉️ Mở chat với Minh Thư và dán sẵn tin nhắn; bạn xem lại rồi tự bấm Enter để gửi |
| "Bài tiếp theo", "bài trước", "dừng nhạc", "phát tiếp nhạc" | ⏯️ Điều khiển YouTube, Spotify... đang phát (như phím media) |
| "Tăng/giảm âm lượng", "âm lượng 50%", "tắt tiếng" | 🔊 Chỉnh âm lượng máy |
| "Chụp màn hình", "khóa máy" | 📸 Lưu ảnh vào Ảnh/Screenshots · 🔒 khóa máy |
| "Tắt máy sau 30 phút", "khởi động lại máy", "hủy tắt máy" | ⏻ Hẹn giờ tắt/khởi động lại (luôn chừa ít nhất 1 phút để kịp hủy) |
| "Lên lịch 11h45 mở YouTube tìm bomman", "mở Zalo lúc 9 giờ", "sau 10 phút chụp màn hình" | 🗓️ Hẹn giờ để Sidekick tự làm việc đó (mở app/web, tìm kiếm, phát nhạc, âm lượng, chụp màn hình, khóa máy). Xem/hủy như lời nhắc. Sidekick phải đang chạy lúc tới giờ |
| "Sửa từ đét lai thành deadline", "dạy từ chiu là chill" | 🧠 Dạy Sidekick nghe đúng một từ nó hay nghe nhầm (lưu ở `data/learned_words.tsv`) |
| "Mở chat với Minh Thư", "nhắn tin cho Minh Thư" | 💬 Mở thẳng cuộc trò chuyện (Messenger, Zalo web, Teams...) từ danh bạ |
| Copy link cuộc trò chuyện rồi nói "lưu liên hệ Minh Thư" | 📇 Lưu vào danh bạ `data/contacts.tsv` (một lần cho mỗi người) |
| "Ghi chú giúp mình: mật khẩu wifi phòng họp là ..." | 📝 Lưu vào `data/notes.md`, sau này hỏi lại được |
| Bấm 📎 chọn file PDF / Word / TXT | 📚 Đọc tài liệu vào kho kiến thức để hỏi đáp về nội dung |

Tìm web và thời tiết là hai việc duy nhất gửi dữ liệu (câu tìm kiếm, tên địa điểm) ra Internet; tắt bằng `allow_internet = false` trong `config.toml`. Sidekick chỉ mở shortcut/ứng dụng có sẵn và URL http(s), không chạy lệnh tùy ý hay xóa/sửa file.

## Tùy biến

- **Thêm kiến thức:** thả file `.md`/`.txt` vào `knowledge/` (mỗi mục `## Tiêu đề` thành một đoạn), rồi chạy lại `uv run sidekick-ingest`.
- **Sửa từ bị nghe nhầm:** nói/gõ *"sửa từ X thành Y"*, hoặc thêm dòng vào `data/asr_fixes.tsv` (`cách máy nghe nhầm<TAB>từ đúng`). Sidekick đã biết sẵn ~80 từ tiếng Anh giới trẻ hay dùng (deadline, chill, crush, feedback, outfit, freeship, red flag...).
- **Đổi icon:** sửa rồi chạy `uv run python scripts/make_icon.py`.
- **Sửa cách đọc từ tiếng Anh:** thêm dòng vào `data/pronunciation.tsv` (`từ<TAB>cách đọc`). Từ viết tắt viết hoa như `AI` được tự đánh vần.

## Lộ trình

- [x] Vòng lặp giọng nói: nghe → hiểu → trả lời → đọc
- [x] Hỏi đáp trên ghi chú và tài liệu của bạn (RAG)
- [x] Cử chỉ tay: 🖐️ tạm dừng · 👍 tiếp tục · ✊ dừng hẳn · 🤙 tắt app
- [x] Ngắt lời bằng cử chỉ khi đang nói
- [x] Trợ lý cá nhân: nhắc việc, mở app/web, tìm web, thời tiết, ghi chú, hỏi đáp tài liệu
- [ ] Ôn tập ngắt quãng các khái niệm đã học
- [ ] Ngắt lời bằng giọng nói

## Phát triển

```bash
uv run pytest      # test bộ phân loại cử chỉ, cắt câu, từ điển phát âm
```
