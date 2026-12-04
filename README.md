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
| Nhận dạng giọng nói | faster-whisper (mồi thuật ngữ IT để nhận đúng từ tiếng Anh) |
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

**Trên Windows, cách nhanh nhất:** bấm đúp `Sidekick.bat` (tự bật Ollama nếu chưa chạy) hoặc `Thu-cu-chi.bat` (chỉ thử cử chỉ).

Muốn có icon như app (Desktop + Start Menu, ghim được lên taskbar), chạy một lần:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\create-shortcuts.ps1
```

Hoặc dùng dòng lệnh:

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

Giơ tay trước webcam và **giữ khoảng nửa giây**:

| Cử chỉ | Tác dụng |
|---|---|
| ☝️ 1 ngón (trỏ) | Giải thích lại đơn giản hơn |
| ✌️ 2 ngón (trỏ + giữa) | Cho ví dụ thực tế |
| 🤟 3 ngón (trỏ + giữa + áp út) | So sánh với khái niệm liên quan |
| 🖐️ Xòe cả bàn tay | Dừng nói ngay |
| ✊ Nắm tay | Nói lại câu trả lời vừa rồi |
| 👍 Ngón cái chỉ lên | Đã hiểu: lưu khái niệm vào `data/learned.jsonl` |

Cử chỉ hỏi tiếp (☝️ ✌️ 🤟) luôn áp dụng cho **khái niệm bạn hỏi gần nhất**. Nếu nhận sai, chạy `uv run sidekick-gestures` để xem trực tiếp và chỉnh ngưỡng trong `src/sidekick/gestures.py`.

## Tùy biến

- **Thêm kiến thức:** thả file `.md`/`.txt` vào `knowledge/` (mỗi mục `## Tiêu đề` thành một đoạn), rồi chạy lại `uv run sidekick-ingest`.
- **Sửa cách đọc thuật ngữ:** thêm dòng vào `data/pronunciation.tsv` (`thuật ngữ<TAB>cách đọc`). Từ viết tắt viết hoa như `API` được tự đánh vần.

## Lộ trình

- [x] Vòng lặp giọng nói: nghe → hiểu → trả lời → đọc
- [x] RAG trên kho kiến thức IT
- [x] Cử chỉ ngón tay: ☝️ đơn giản hơn · ✌️ ví dụ · 🤟 so sánh · 🖐️ dừng · 👍 hiểu rồi · ✊ nói lại
- [x] Ngắt lời bằng cử chỉ khi đang nói
- [ ] Ôn tập ngắt quãng các khái niệm đã học
- [ ] Ngắt lời bằng giọng nói

## Phát triển

```bash
uv run pytest      # test bộ phân loại cử chỉ, cắt câu, từ điển phát âm
```
