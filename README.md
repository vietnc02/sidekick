# Sidekick 🎙️✋

**Sidekick** là AI agent trợ lý cá nhân chạy ngay trên máy bạn: nói chuyện bằng giọng (tiếng Việt, xen tiếng Anh) hoặc nhắn tin, điều khiển bằng cử chỉ ngón tay. Nó làm việc giúp bạn (mở app/web, nhắc việc, hẹn giờ, ghi chú, tra web, thời tiết, đọc tài liệu) và trả lời mọi câu hỏi.

> *"Bật YouTube giúp tôi"* → mở ngay (lệnh quen thuộc được xử lý trực tiếp, không cần chờ mô hình ngôn ngữ).
> *"Nhắc mình gọi mẹ lúc 8 giờ tối"* → đặt lời nhắc, tới giờ thì kêu và đọc to.

## Sidekick hoạt động như thế nào?

Chatbot thông thường chỉ dừng ở việc trả lời. Sidekick là một **AI agent**: ngoài trò chuyện, nó còn tự quyết định cần làm gì, gọi đúng tool để làm việc đó, đọc kết quả rồi báo lại cho bạn. Bạn bảo "mở Zalo", nó mở Zalo. Bạn hỏi "giá vàng hôm nay", nó tự search web rồi tóm tắt lại.

Điểm đáng chú ý là toàn bộ "bộ não" chạy local ngay trên máy bạn. Speech-to-Text, LLM, kho tài liệu và nhận diện cử chỉ đều không cần cloud. Chỉ khi bạn nhờ search web hay xem thời tiết thì Sidekick mới gửi câu tìm kiếm ra Internet.

### Hành trình của một câu nói

```
 🎤 Mic ──► VAD ──► STT (Whisper) ──► sửa từ nghe nhầm
                                         │
 ⌨️ Chat box ───────────────────────────►│
                                         ▼
                                  Rule-based router
                          ┌──────────────┴──────────────┐
                    lệnh quen thuộc               câu hỏi tự do
                          │                             │
                          ▼                             ▼
                     chạy tool ngay            RAG ──► LLM (Qwen 2.5 7B)
                          │                             │  ↺ tool calling
                          └──────────────┬──────────────┘
                                         ▼
                                    TTS (Piper) ──► 🔊

 📷 Webcam ──► MediaPipe ──► 🖐️ 👍 ✊ 🤙  (ngắt lời bất cứ lúc nào)
```

Giả sử bạn đang lướt web, giữ phím Ctrl phải và nói: *"lên lịch 11h45 mở YouTube tìm bomman"*.

Trong lúc bạn nói, Sidekick thu âm qua mic và dùng **VAD** (Voice Activity Detection) để biết khi nào bạn thật sự nói xong. Khoảng lặng ngắn giữa câu không bị tính là hết câu, và nếu câu đang dừng ở một từ nối như "và" hay "rồi", nó còn chờ thêm một chút cho bạn nói tiếp.

Đoạn âm thanh sau đó đi vào **Whisper** để chuyển thành chữ. Người Việt hay nói xen tiếng Anh nên Whisper được "mồi" trước bằng một đoạn văn đúng kiểu đó (deadline, chill, feedback…). Những từ vẫn bị nghe nhầm, ví dụ "du túp", sẽ được sửa lại thành "YouTube" ở bước sau.

Tiếp theo, câu nói đi qua **rule-based router**: một bộ regex nhận diện các lệnh quen thuộc. Câu trên khớp ngay với lệnh lên lịch, nên Sidekick tạo lịch hẹn và trả lời trong chưa đầy nửa giây mà không cần đánh thức LLM. Ở đây có một quyết định thiết kế quan trọng: model 7B chạy local khá hay hiểu sai hoặc gọi nhầm tool. Vì vậy việc gì làm được bằng rule thì giao cho rule, vừa nhanh vừa chắc.

Nếu bạn hỏi điều gì đó tự do hơn, như *"tài liệu mình gửi hôm qua nói gì về deadline?"*, câu hỏi sẽ được chuyển cho **LLM**. Trước đó, **RAG** tìm trong kho tài liệu của bạn những đoạn liên quan nhất và gửi kèm, để model trả lời dựa trên nội dung thật thay vì đoán. Khi cần, model tự gọi tool (search web, đặt nhắc việc, ghi chú…), đọc kết quả rồi viết tiếp câu trả lời.

Câu trả lời được **streaming**: model viết xong câu nào thì **Piper** đọc ngay câu đó, không đợi cả đoạn. Nhờ vậy bạn nghe được phản hồi gần như ngay lập tức. Trong lúc đó, webcam vẫn có thể theo dõi tay bạn: xòe bàn tay là Sidekick im ngay giữa câu.

### Bên trong từng phần

**Nghe: VAD và Speech-to-Text.** Sidekick dùng `webrtcvad` để tách tiếng nói khỏi tiếng ồn, và `faster-whisper` với model **large-v3-turbo** để nhận dạng. Model chạy trên GPU ở dạng quantized `int8_float16`, mất khoảng một giây cho mỗi câu, và tự fallback sang CPU nếu máy không có GPU. Lựa chọn này không đến từ benchmark trên mạng mà từ việc thử trực tiếp trên giọng thật của người dùng: Whisper small và PhoWhisper, dù trông tốt trên giấy, lại nghe sai nhiều hơn hẳn. Danh sách từ hay bị nghe nhầm nằm trong `data/asr_fixes.tsv`, và bạn có thể dạy thêm chỉ bằng một câu như *"sửa từ đét lai thành deadline"*.

**Hiểu và quyết định: router và LLM.** Phần lớn lệnh hằng ngày (mở app, phát nhạc, chỉnh volume, lên lịch, nhắn tin) được router xử lý thẳng. Phần còn lại thuộc về **Qwen 2.5 7B** chạy qua **Ollama**. Model này được chọn vì nói tiếng Việt khá tự nhiên, hỗ trợ tool calling và vừa với GPU 6GB. Để giữ latency thấp, prompt luôn được giữ ngắn, câu trả lời giới hạn trong vài câu (đủ để đọc thành tiếng), và model được giữ sẵn trong VRAM để không phải load lại.

Model chạy với **temperature 0.4**. Temperature quyết định LLM "liều" đến đâu khi chọn từ tiếp theo. Gần 0 thì nó gần như luôn chọn từ chắc chắn nhất, nên câu trả lời ổn định và ít bịa. Càng cao thì nó càng dám chọn những từ ít khả năng hơn: sáng tạo hơn, nhưng cũng dễ nói linh tinh hơn. Một trợ lý cần đúng hơn là bay bổng, nên 0.4 là mức cân bằng hợp lý. Bạn có thể chỉnh bằng `llm_temperature` trong `config.toml`.

Qwen đôi khi bị *language drift*, đang viết tiếng Việt thì trượt sang chữ Hán. Sidekick phát hiện chuyện này ngay trong lúc stream, cắt phần lỗi và cho model viết tiếp bằng tiếng Việt từ đúng chỗ đang dở, nên người dùng gần như không nhận ra.

**Nhớ: RAG.** Khi bạn kéo-thả một file PDF, Word hay text vào cửa sổ (hoặc bấm 📎 để chọn), Sidekick chia nó thành các chunk khoảng 800 ký tự, chuyển mỗi chunk thành embedding bằng **bge-m3** (một embedding model multilingual chạy trên CPU) rồi lưu vào **LanceDB**. Từ lúc đó, câu hỏi tự do được ưu tiên tra trong file vừa gửi, nên bạn cứ hỏi thẳng *"ai là trưởng dự án?"* mà không cần nói "trong tài liệu". Hỏi sang tài liệu cũ hơn thì vẫn tìm ra.

Tìm kiếm là **hybrid search**: vector search lấy 8 chunk gần nghĩa nhất, sau đó chấm thêm bằng keyword (bỏ dấu, bỏ từ để hỏi) để bắt được tên riêng, con số và chữ viết tắt mà embedding hay bỏ lỡ. Câu hỏi không liên quan (như *"Python là gì"*, *"mấy giờ rồi"*) sẽ không bị kéo tài liệu vào. Hỏi chung chung kiểu *"tài liệu này nói gì"* thì Sidekick lấy các đoạn rải từ đầu tới cuối file, không chỉ đoạn mở đầu. Nói *"làm mới"* để thôi ưu tiên file vừa gửi.

Có một bài học thú vị ở phần này. Lúc đầu Sidekick lọc tài liệu bằng một ngưỡng khoảng cách cố định, và kết quả là gần như không bao giờ tìm thấy gì. Đo thực tế mới thấy khoảng cách tuyệt đối của embedding không phân biệt được đoạn liên quan với đoạn lạc đề: đoạn đúng có khi xa tới 0.65, trong khi một câu chẳng liên quan như "kể chuyện cười" lại chỉ 0.57. Thứ hạng thì ngược lại, rất đáng tin: đoạn đúng gần như luôn đứng đầu. Vì vậy Sidekick dựa vào *ngữ cảnh* (bạn vừa gửi file, hoặc đang nhắc tới tài liệu) để quyết định có tra tài liệu hay không, rồi lấy hai đoạn đứng đầu. Câu trả lời từ tài liệu dùng temperature thấp (0.1) để model bám sát văn bản thay vì tự thêm chi tiết. Context window cũng được nâng lên 4096 token, vì riêng system prompt và các tool đã chiếm khoảng 1400 token, thêm tài liệu vào là tràn. Trên bộ câu hỏi thử, Sidekick trả lời đúng 17/17 câu.

**Nói: Text-to-Speech.** **Piper** là engine TTS nhẹ, chạy nhanh trên CPU và có sẵn voice tiếng Việt (`vi_VN-vais1000-medium`). Voice tiếng Việt đọc từ tiếng Anh khá ngọng, nên trước khi đọc, Sidekick đổi các từ như "deadline" sang cách đọc kiểu Việt theo lexicon trong `data/pronunciation.tsv`. Các acronym viết hoa như "AI" thì được đánh vần. Việc tổng hợp giọng và việc phát chạy trên hai thread nối nhau: trong lúc câu này đang phát, câu sau đã được tổng hợp sẵn, nên các câu nối liền mạch, không có khoảng lặng chờ.

**Nhìn: gesture recognition.** **MediaPipe Hand Landmarker** trả về 21 điểm khớp của bàn tay. Từ đó Sidekick tính ngón nào đang duỗi để nhận ra cử chỉ: 🤏 chụm ngón cái với ngón trỏ rồi kéo ra xa hay chụm lại để chỉnh âm lượng, 🖐️ xòe cả bàn tay giữ 2 giây để tắt app. Âm lượng đổi theo *khoảng cách hai đầu ngón chia cho cỡ lòng bàn tay*, nên đứng gần hay xa camera đều như nhau, và giữ yên tay thì âm lượng không đổi. Để tránh nhận nhầm khi bạn đang gõ phím, cử chỉ chỉ được tính khi tay giơ ngang mặt. Vì không cần bắt từng chuyển động nhỏ, Sidekick chỉ đưa khoảng 15 khung hình mỗi giây vào MediaPipe thay vì cả 30, tiết kiệm một nửa CPU mà không chậm đi chút nào. Camera mặc định tắt cho nhẹ máy.

**Giao diện và điều khiển.** Cửa sổ chat được dựng bằng **pywebview** (WebView2) với HTML/CSS/JS, có một robot SVG đổi nét mặt theo trạng thái nghe, nghĩ hay nói. Một **low-level keyboard hook** của Windows cho phép giữ Ctrl phải để nói từ bất kỳ app nào mà không cần click vào cửa sổ. Các thao tác với máy như phím media, volume, chụp màn hình và khóa máy đều gọi thẳng Win32 API.

Tất cả các phần trên chạy trên những thread riêng và giao tiếp với nhau qua một **event queue** chung. Nhờ vậy mic, webcam, hotkey và lịch hẹn có thể hoạt động song song mà không giẫm chân nhau.

### Tech stack

| Thành phần | Công nghệ |
|---|---|
| LLM | Qwen 2.5 7B · Ollama |
| Speech-to-Text | faster-whisper (large-v3-turbo) · webrtcvad |
| Text-to-Speech | Piper (`vi_VN-vais1000-medium`) |
| RAG | bge-m3 · LanceDB · pypdf · python-docx |
| Gesture recognition | MediaPipe Hand Landmarker · OpenCV |
| UI | pywebview (WebView2) · HTML/CSS/JS |
| Web search · Weather | DuckDuckGo (ddgs) · wttr.in |
| System control | Win32 API qua `ctypes` · Pillow |
| Runtime | Python 3.12 · uv |

### Tools của agent

Sidekick có hai nhóm tool. Nhóm thứ nhất được giao cho LLM, để model tự quyết định khi nào dùng:

- **Reminder:** đặt, xem và hủy lời nhắc. Lời nhắc vẫn còn sau khi tắt mở lại app.
- **Mở app, website, folder:** app được tìm qua Start Menu. Link video do model tự nghĩ ra sẽ bị chặn, để tránh hallucination kiểu mở nhầm một video chẳng liên quan.
- **Ghi chú:** lưu vào `data/notes.md`, sau này hỏi lại là Sidekick tìm được.
- **Search web và thời tiết.**

Nhóm thứ hai chỉ chạy qua router, vì đây là những việc cần chính xác tuyệt đối hoặc có tác động thật lên máy:

- **Phát YouTube:** lấy đúng video ID từ trang kết quả, không đoán.
- **Lên lịch hành động:** đến giờ, Sidekick tự mở app, phát video, chụp màn hình…
- **Gửi tin nhắn:** qua link trong danh bạ hoặc qua bất kỳ app chat nào bạn nói tên ("trên Zalo", "qua Telegram"); không nói app mà người đó chưa có trong danh bạ thì Sidekick hỏi lại chứ không tự chọn Messenger. Nó mở đúng cuộc trò chuyện, tìm ô soạn tin qua UI Automation của Windows, dán rồi đọc lại xem ô có đúng nội dung không. Chỉ khi mọi thứ khớp, Sidekick mới đếm ngược 3 giây rồi bấm Enter. Trong lúc đó bạn nói "hủy" là dừng. Nếu ô chat đang có bản nháp, bạn vừa chuyển sang cửa sổ khác hoặc không đọc lại được ô, nó dừng ở bước dán sẵn và để bạn tự gửi, chứ không gửi "nhắm mắt".
- **Điều khiển máy:** nhạc, volume, screenshot, khóa máy, hẹn shutdown (luôn chừa ít nhất một phút để kịp hủy).
- **Dạy từ mới** cho phần nhận dạng giọng nói.

### Security & privacy

Mọi thứ của bạn, gồm giọng nói, tài liệu, ghi chú, danh bạ và lịch hẹn, đều ở lại trên máy. Các file cá nhân nằm trong `.gitignore` nên không bao giờ bị đẩy lên GitHub. Sidekick chỉ được mở app, folder và link web. Nó không chạy shell command tùy ý và không xóa hay sửa file. Tin nhắn chỉ được gửi tới người có trong danh bạ, sau khi đã kiểm tra nội dung và cho bạn vài giây để hủy (muốn tự bấm Enter thì đặt `auto_send_message = false`). Nếu muốn hoàn toàn offline, đặt `allow_internet = false` để tắt search web và thời tiết.

### Source map

| File | Vai trò |
|---|---|
| `core.py` | Orchestrator: event queue, các thread, vòng nghe → nghĩ → nói |
| `llm.py` | Agent loop: gọi LLM, tool calling, ghép RAG context, streaming |
| `tools.py` | Router, parse giờ tiếng Việt, toàn bộ tools và lịch hẹn |
| `stt.py` · `tts.py` | Nghe và nói |
| `rag.py` | Ingest tài liệu và tìm kiếm trong LanceDB |
| `gestures.py` | Nhận diện cử chỉ |
| `app.py` · `ui/index.html` | Cửa sổ chat |
| `hotkey.py` · `system.py` | Phím tắt toàn cục và điều khiển Windows |
| `chat_send.py` | Tìm ô soạn tin trong trình duyệt, dán, kiểm tra rồi gửi tin nhắn |
| `config.py` | Toàn bộ settings, override trong `config.toml` |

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

Sidekick là một **chú robot** 🤖 trong cửa sổ chat nhỏ gọn, đổi nét mặt theo trạng thái: chớp mắt khi chờ, đèn ăng-ten đỏ khi nghe, mắt đảo qua lại khi suy nghĩ, miệng mấp máy khi nói. Cửa sổ lần đầu mở ở **góc phải dưới màn hình và luôn nổi trên các cửa sổ khác**; kéo đi chỗ khác thì lần sau mở lại đúng chỗ đó (vị trí lưu ở `data/window.json`, xóa file để về lại góc). (tắt bằng `always_on_top = false` / `window_bottom_right = false`, đổi cỡ bằng `window_width` / `window_height` trong `config.toml`). Cửa sổ chat có bong bóng hội thoại, trạng thái *đang nghe / đang suy nghĩ / đang nói*, nút bật/tắt micro và camera, khung xem camera nhỏ, các nút ⏸ Tạm dừng, ▶ Tiếp tục, ⏹ Dừng hẳn hiện ra khi Sidekick đang nói. Tự bật Ollama nếu chưa chạy. Log ghi ở `data/sidekick.log`.

Trên Windows, chạy một lần để có icon **Sidekick** trên Desktop và Start Menu (ghim được lên taskbar):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\create-shortcuts.ps1
```

### Dòng lệnh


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

Giơ tay **lên ngang mặt, gần camera** (tay đang gõ phím hay để dưới bàn sẽ được bỏ qua). Khung camera nhỏ hiện tên cử chỉ đang nhận và thanh tiến độ:

| Cử chỉ | Tác dụng |
|---|---|
| 🤏 Chụm ngón cái + ngón trỏ (3 ngón kia gập), rồi kéo hai ngón ra xa | Tăng âm lượng, mỗi nấc 4% (đổi bằng `gesture_volume_step`) |
| 🤏 Như trên nhưng chụm hai ngón lại gần | Giảm âm lượng |
| 🖐️ Xòe cả bàn tay, giữ 2 giây | Tắt app |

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
| "Lên YouTube tìm bomman rồi mở video mới nhất", "bomman có video mới không", "video nhiều view nhất của Sơn Tùng", "mở video thứ 3 về nấu phở", "bomman đang live, mở xem", "vào kênh bomman" | ▶️ Chọn đúng video trên YouTube: mới nhất (của kênh trùng tên), nhiều lượt xem nhất, thứ N, đang live (không live thì mở video mới nhất), trang kênh. Sidekick tách tên kênh hoặc từ khóa ra khỏi câu, nói kiểu nào cũng được |
| "Mở Zalo rồi tăng âm lượng 50%", "chụp màn hình xong khóa máy" | ⛓️ Làm lần lượt nhiều việc trong một câu. Riêng nội dung tin nhắn thì không bị tách thành nhiều lệnh |
| "Tìm giúp mình giá vàng hôm nay", "tin tức công nghệ mới nhất" | 🔎 Tìm trên web (DuckDuckGo) và tóm tắt, kèm nguồn |
| "Thời tiết Hà Nội thế nào?" | 🌤️ Thời tiết hiện tại và trong ngày (wttr.in) |
| "Nhắn Minh Thư là tối nay 8 giờ họp", 'nhắn tin cho Minh Thư trên messenger "ngủ ngon"' | ✉️ Mở chat, dán, kiểm tra rồi tự gửi sau 3 giây. Nói "hủy" hoặc bấm dừng để không gửi |
| "Bài tiếp theo", "bài trước", "dừng nhạc", "phát tiếp nhạc" | ⏯️ Điều khiển YouTube, Spotify... đang phát (như phím media) |
| "Tăng/giảm âm lượng", "âm lượng 50%", "tắt tiếng" | 🔊 Chỉnh âm lượng máy |
| "Chụp màn hình", "khóa máy" | 📸 Lưu ảnh vào Ảnh/Screenshots · 🔒 khóa máy |
| "Tắt máy sau 30 phút", "khởi động lại máy", "hủy tắt máy" | ⏻ Hẹn giờ tắt/khởi động lại (luôn chừa ít nhất 1 phút để kịp hủy) |
| "Lên lịch 11h45 mở YouTube tìm bomman", "mở Zalo lúc 9 giờ", "2 phút nữa nhắn Minh Thư là ngủ ngon" | 🗓️ Hẹn giờ để Sidekick tự làm việc đó (mở app/web, tìm kiếm, phát nhạc, âm lượng, chụp màn hình, khóa máy, gửi tin nhắn). Xem/hủy như lời nhắc. Sidekick phải đang chạy lúc tới giờ |
| "10h tối hàng ngày mở YouTube xem bomman", "mỗi sáng 7h mở Zalo", "nhắc tôi uống thuốc 9 giờ tối hàng ngày" | 🔁 Việc lặp lại hằng ngày: làm xong tự dời sang hôm sau. Nếu lúc tới giờ máy đang tắt thì bỏ lượt đó, không làm bù. Xóa bằng nút 🗑 trong bảng lịch hẹn |
| "Sửa từ đét lai thành deadline", "dạy từ chiu là chill" | 🧠 Dạy Sidekick nghe đúng một từ nó hay nghe nhầm (lưu ở `data/learned_words.tsv`) |
| "Mở chat với Minh Thư", "nhắn tin cho Minh Thư" | 💬 Mở thẳng cuộc trò chuyện (Messenger, Zalo web, Teams...) từ danh bạ |
| "Nhắn Lan trên Zalo là tối nay đi ăn", "mở Telegram tìm tin nhắn với Nam", "chat với Nam trên Discord" | 📱 Nhắn qua app bất kỳ (Zalo, Telegram, Discord, Teams, WhatsApp... hoặc app chat nào đã cài): mở app, tìm tên người trong ô tìm kiếm của app, kiểm tra tên trên đầu khung chat rồi mới dán và gửi. Tên chỉ khớp một phần hoặc có nhiều người trùng tên thì không tự gửi |
| Copy link cuộc trò chuyện rồi nói "lưu liên hệ Minh Thư" | 📇 Lưu vào danh bạ `data/contacts.tsv` (một lần cho mỗi người) |
| "Ghi chú giúp mình: mật khẩu wifi phòng họp là ..." | 📝 Lưu vào `data/notes.md`, sau này hỏi lại được |
| Kéo-thả file PDF / Word / TXT / MD vào cửa sổ (hoặc bấm 📎) | 📚 Đọc tài liệu vào kho kiến thức để hỏi đáp về nội dung |

Tìm web và thời tiết là hai việc duy nhất gửi dữ liệu (câu tìm kiếm, tên địa điểm) ra Internet; tắt bằng `allow_internet = false` trong `config.toml`. Sidekick chỉ mở shortcut/ứng dụng có sẵn và URL http(s), không chạy lệnh tùy ý hay xóa/sửa file.

## Tùy biến

- **Thêm kiến thức:** thả file `.md`/`.txt` vào `knowledge/` (mỗi mục `## Tiêu đề` thành một đoạn), rồi chạy lại `uv run sidekick-ingest`.
- **Sửa từ bị nghe nhầm:** nói/gõ *"sửa từ X thành Y"*, hoặc thêm dòng vào `data/asr_fixes.tsv` (`cách máy nghe nhầm<TAB>từ đúng`). Sidekick đã biết sẵn ~80 từ tiếng Anh giới trẻ hay dùng (deadline, chill, crush, feedback, outfit, freeship, red flag...).
- **Đổi icon:** sửa rồi chạy `uv run python scripts/make_icon.py`.
- **Sửa cách đọc từ tiếng Anh:** thêm dòng vào `data/pronunciation.tsv` (`từ<TAB>cách đọc`). Từ viết tắt viết hoa như `AI` được tự đánh vần.

## Lộ trình

- [x] Vòng lặp giọng nói: nghe → hiểu → trả lời → đọc
- [x] Hỏi đáp trên ghi chú và tài liệu của bạn (RAG)
- [x] Cử chỉ tay: 🤏 kéo ra / chụm lại để chỉnh âm lượng · 🖐️ xòe tay giữ 2 giây để tắt app
- [x] Ngắt lời bằng nút ⏸ ▶ ⏹ khi đang nói
- [x] Trợ lý cá nhân: nhắc việc, mở app/web, tìm web, thời tiết, ghi chú, hỏi đáp tài liệu
- [x] Lên lịch để Sidekick tự làm việc (mở app/web, phát video...) + bảng Lịch hẹn
- [x] Dùng từ bất kỳ app nào: giữ Ctrl phải để nói, cửa sổ luôn nổi
- [x] Hiểu tiếng Anh giới trẻ, tự dạy thêm từ hay nghe nhầm
- [ ] Ôn tập ngắt quãng các khái niệm đã học
- [ ] Ngắt lời bằng giọng nói

## Phát triển

```bash
uv run pytest      # test bộ phân loại lệnh, đọc giờ, lịch hẹn, cử chỉ, cắt câu, từ điển phát âm
```
