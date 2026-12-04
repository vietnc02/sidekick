# Sidekick 🎙️✋

**Sidekick** là AI agent cá nhân, người phụ tá luôn bên cạnh bạn. Nó giải thích **thuật ngữ, khái niệm và ứng dụng công nghệ thông tin** bằng giọng nói, chạy **hoàn toàn local** trên máy cá nhân. Hiểu câu hỏi trộn tiếng Việt và tiếng Anh, tra cứu kho kiến thức riêng (RAG) trước khi trả lời để hạn chế bịa đặt.

> Hỏi: *"Kubernetes là gì?"* → Sidekick giải thích ngắn gọn kèm ví von đời thường, đọc thành tiếng ngay khi câu đầu tiên được sinh ra.

## Kiến trúc

```
🎤 Micro → VAD (webrtcvad) → STT (faster-whisper) ─┐
                                                   ├→ RAG (bge-m3 + LanceDB) → LLM (Ollama) → TTS (Piper) → 🔊
📷 Camera → MediaPipe Hands → cử chỉ ngón tay ─────┘          ▲ cử chỉ có thể ngắt lời ngay
```

Giọng nói (hoặc bàn phím) và camera chạy ở các luồng riêng, cùng đẩy sự kiện vào một hàng đợi; luồng chính xử lý lần lượt. Trong lúc Sidekick đang nói, micro tạm ngừng nghe để không tự nghe lại chính mình.

| Thành phần | Công nghệ |
|---|---|
| Nhận dạng giọng nói | [PhoWhisper](https://github.com/VinAIResearch/PhoWhisper) (VinAI) qua faster-whisper, tự sửa thuật ngữ bị phiên âm ("đốc cơ" → Docker) |
| Phát hiện lời nói | webrtcvad |
| LLM | Qwen 2.5 qua Ollama |
| Kho kiến thức | bge-m3 (đa ngôn ngữ) + LanceDB |
| Tổng hợp giọng nói | Piper, kèm từ điển phát âm thuật ngữ tiếng Anh |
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

Cửa sổ chat có bong bóng hội thoại, trạng thái *đang nghe / đang suy nghĩ / đang nói*, nút bật/tắt micro và camera, khung xem camera nhỏ, các nút thay cho cử chỉ (☝️ ✌️ 🤟 🤙, ⏹ Dừng) và nút 👍 "hiểu rồi". Tự bật Ollama nếu chưa chạy. Log ghi ở `data/sidekick.log`.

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
| ☝️ 1 ngón (trỏ) | Giải thích lại đơn giản hơn |
| ✌️ 2 ngón (trỏ + giữa) | Cho ví dụ thực tế |
| 🤟 3 ngón (trỏ + giữa + áp út) | So sánh với khái niệm liên quan |
| 🖐️ Xòe cả bàn tay | Dừng nói ngay |
| 🤙 Ngón cái + ngón út | Nói lại câu trả lời vừa rồi |
| 👍 Ngón cái chỉ lên | Đã hiểu: lưu khái niệm vào `data/learned.jsonl` |

Cử chỉ hỏi tiếp (☝️ ✌️ 🤟) luôn áp dụng cho **khái niệm bạn hỏi gần nhất**. Nếu nhận sai, chạy `uv run sidekick-gestures` để xem trực tiếp và chỉnh ngưỡng trong `src/sidekick/gestures.py`.

## Trợ lý cá nhân: nhờ Sidekick làm việc

Ngoài giải thích IT, cứ nói tự nhiên hoặc nhắn tin:

| Ví dụ | Sidekick làm gì |
|---|---|
| "Nhắc mình họp lúc 3 giờ chiều", "hẹn giờ 25 phút" | ⏰ Đặt lời nhắc (lưu ở `data/reminders.json`, còn nguyên khi tắt mở lại). Tới giờ: kêu "ting", hiện thẻ nhắc và đọc to |
| "Mình đang có lời nhắc nào?", "hủy nhắc họp" | Xem / hủy lời nhắc |
| "Mở VS Code", "mở Zalo", "mở máy tính" | 🚀 Mở ứng dụng có trong Start Menu |
| "Mở YouTube", "mở github.com" | 🌐 Mở trang web |
| "Mở thư mục Downloads" | 📂 Mở thư mục |
| "Tìm giúp mình giá vàng hôm nay", "tin tức công nghệ mới nhất" | 🔎 Tìm trên web (DuckDuckGo) và tóm tắt, kèm nguồn |
| "Thời tiết Hà Nội thế nào?" | 🌤️ Thời tiết hiện tại và trong ngày (wttr.in) |
| "Ghi chú giúp mình: mật khẩu wifi phòng họp là ..." | 📝 Lưu vào `data/notes.md`, sau này hỏi lại được |
| Bấm 📎 chọn file PDF / Word / TXT | 📚 Đọc tài liệu vào kho kiến thức để hỏi đáp về nội dung |

Tìm web và thời tiết là hai việc duy nhất gửi dữ liệu (câu tìm kiếm, tên địa điểm) ra Internet; tắt bằng `allow_internet = false` trong `config.toml`. Sidekick chỉ mở shortcut/ứng dụng có sẵn và URL http(s), không chạy lệnh tùy ý hay xóa/sửa file.

## Tùy biến

- **Thêm kiến thức:** thả file `.md`/`.txt` vào `knowledge/` (mỗi mục `## Tiêu đề` thành một đoạn), rồi chạy lại `uv run sidekick-ingest`.
- **Sửa thuật ngữ bị nghe nhầm:** thêm dòng vào `data/asr_fixes.tsv` (`cách máy nghe nhầm<TAB>thuật ngữ đúng`).
- **Sửa cách đọc thuật ngữ:** thêm dòng vào `data/pronunciation.tsv` (`thuật ngữ<TAB>cách đọc`). Từ viết tắt viết hoa như `API` được tự đánh vần.

## Lộ trình

- [x] Vòng lặp giọng nói: nghe → hiểu → trả lời → đọc
- [x] RAG trên kho kiến thức IT
- [x] Cử chỉ ngón tay: ☝️ đơn giản hơn · ✌️ ví dụ · 🤟 so sánh · 🖐️ dừng · 👍 hiểu rồi · 🤙 nói lại
- [x] Ngắt lời bằng cử chỉ khi đang nói
- [x] Trợ lý cá nhân: nhắc việc, mở app/web, tìm web, thời tiết, ghi chú, hỏi đáp tài liệu
- [ ] Ôn tập ngắt quãng các khái niệm đã học
- [ ] Ngắt lời bằng giọng nói

## Phát triển

```bash
uv run pytest      # test bộ phân loại cử chỉ, cắt câu, từ điển phát âm
```
