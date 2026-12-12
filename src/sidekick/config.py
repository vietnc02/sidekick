"""Cấu hình: giá trị mặc định + ghi đè từ config.toml (không commit, xem config.example.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_FILE = PROJECT_ROOT / "config.toml"


@dataclass
class Settings:
    # Đường dẫn
    models_dir: Path = PROJECT_ROOT / "models"
    knowledge_dir: Path = PROJECT_ROOT / "knowledge"
    db_dir: Path = PROJECT_ROOT / "data" / "lancedb"
    lexicon_file: Path = PROJECT_ROOT / "data" / "pronunciation.tsv"

    # LLM (Ollama)
    llm_model: str = "qwen2.5:7b"
    llm_num_ctx: int = 4096  # system prompt + tools đã ~1400 token: 2048 thì thêm tài liệu/lịch sử là tràn, mất system prompt
    llm_max_tokens: int = 220  # giới hạn độ dài câu trả lời (đọc thành tiếng, 1-3 câu là đủ)
    llm_keep_alive: str = "2h"  # giữ model trong GPU, không phải nạp lại sau một lúc không dùng
    llm_temperature: float = 0.4
    llm_num_gpu: int | None = None  # None = Ollama tự chia; 99 = ép toàn bộ lên GPU (cần dư VRAM)
    history_turns: int = 6

    # RAG
    embed_model: str = "bge-m3"
    embed_on_cpu: bool = True  # giữ VRAM cho LLM
    rag_top_k: int = 3  # số đoạn tài liệu đưa vào prompt (câu hỏi cần ghép thông tin từ nhiều đoạn)
    rag_temperature: float = 0.1  # trả lời từ tài liệu: bám sát văn bản, không bịa thêm chi tiết
    rag_max_chars: int = 900  # cắt ngắn mỗi đoạn tài liệu đưa vào model (prompt dài = trả lời chậm)
    # cosine distance, càng nhỏ càng giống. Đo thực tế: câu hỏi đúng chủ đề <= 0.32, câu chào hỏi >= 0.53
    rag_max_distance: float = 0.5  # câu hỏi thường: chỉ lấy đoạn thật sự sát nghĩa (cosine distance)
    rag_focus_max_distance: float = 0.72  # đang hỏi về tài liệu: nới ra, để model tự bỏ qua nếu không liên quan

    # Nhận dạng giọng nói (faster-whisper)
    # Đo trên giọng thật của người dùng (micro webcam rất nhỏ): large-v3-turbo nghe đúng hoàn toàn,
    # PhoWhisper-small / Whisper small nghe sai nhiều từ tiếng Anh xen trong câu.
    # Trên GPU (GTX 1660 Ti, int8_float16, ~0.5GB VRAM) mất ~1.1s/câu; trên CPU ~8s.
    # Máy không có GPU: dùng "small" cho nhanh (nghe kém hơn với từ tiếng Anh xen trong câu).
    whisper_model: str = "large-v3-turbo"
    whisper_device: str = "auto"  # "auto" = GPU nếu có, không thì CPU; hoặc "cuda" / "cpu"
    whisper_compute_type: str = "auto"  # auto = int8_float16 trên GPU, int8 trên CPU
    whisper_language: str = "vi"

    # Tổng hợp giọng nói (Piper)
    piper_voice: str = "vi_VN-vais1000-medium"
    tts_length_scale: float = 1.0  # >1 chậm hơn, <1 nhanh hơn

    # Micro
    mic_device: int | None = None  # None = thiết bị mặc định
    vad_aggressiveness: int = 2  # 0..3
    # Im lặng bao lâu thì coi là nói xong. Đo trên giọng người dùng: ngập ngừng giữa câu dài tới ~1 giây.
    silence_ms: int = 1500
    continue_window_s: float = 2.5  # câu dừng ở từ nối ("và", "rồi"...) thì chờ nói tiếp tối đa chừng này giây
    mic_gain: float = 1.0  # khuếch đại micro bằng phần mềm (micro thu nhỏ thì tăng lên, vd 8)
    # App cửa sổ: "push" = chỉ thu âm khi bấm nút 🎤 hoặc giữ phím G; "always" = luôn nghe.
    voice_mode: str = "push"
    save_utterances: bool = False  # lưu âm thanh mỗi câu nói (30 câu gần nhất) vào recordings_dir để chẩn đoán
    recordings_dir: Path = PROJECT_ROOT / "data" / "recordings"

    # Camera & cử chỉ
    gestures_enabled: bool = False  # camera tốn ~6% CPU liên tục: mặc định tắt, bấm nút 📹 để bật
    camera_index: int = 0
    gesture_hold_ms: int = 800  # giữ cử chỉ bao lâu mới tính
    gesture_cooldown_ms: int = 1500  # tránh phát lặp cùng một cử chỉ
    gesture_volume_step: int = 4  # 🤏 mỗi nấc kéo/chụm ngón đổi âm lượng bao nhiêu % (bội số của 2)

    # Cửa sổ app
    always_on_top: bool = True  # luôn nổi trên các cửa sổ khác
    window_bottom_right: bool = True  # mở ra ở góc phải dưới màn hình, ngay trên taskbar
    window_width: int = 340
    window_height: int = 540
    # Phím tắt dùng ở mọi nơi (không cần bấm vào cửa sổ): giữ để nói, nhấn nhanh để gõ chữ.
    # "right_ctrl" (Ctrl phải), "right_alt", "caps_lock", "scroll_lock", "pause", "f8"... ; "" = tắt
    global_hotkey: str = "right_ctrl"

    # Trợ lý cá nhân: công cụ
    allow_internet: bool = True  # cho phép tìm web / xem thời tiết (câu tìm kiếm sẽ gửi ra Internet)
    reminders_file: Path = PROJECT_ROOT / "data" / "reminders.json"
    notes_file: Path = PROJECT_ROOT / "data" / "notes.md"
    contacts_file: Path = PROJECT_ROOT / "data" / "contacts.tsv"
    learned_words_file: Path = PROJECT_ROOT / "data" / "learned_words.tsv"  # từ bạn dạy: nghe nhầm -> từ đúng
    # Soạn tin hộ: mở chat, dán vào ô soạn tin (có kiểm tra lại nội dung), rồi tự gửi sau vài giây nếu bật auto_send.
    auto_paste_message: bool = True
    auto_send_message: bool = True  # false: chỉ dán sẵn, bạn tự bấm Enter
    send_countdown_s: float = 3.0  # chờ bao lâu trước khi gửi (nói "hủy" trong lúc này để dừng)
    chat_load_timeout_s: float = 20.0  # chờ trang chat tải xong tối đa bao lâu
    documents_dir: Path = PROJECT_ROOT / "knowledge" / "documents"  # tài liệu bạn đưa vào để hỏi đáp

    @property
    def whisper_dir(self) -> Path:
        return self.models_dir / "whisper"

    @property
    def piper_dir(self) -> Path:
        return self.models_dir / "piper"

    @property
    def mediapipe_dir(self) -> Path:
        return self.models_dir / "mediapipe"


def load_settings(path: Path = CONFIG_FILE) -> Settings:
    settings = Settings()
    if not path.exists():
        return settings
    with path.open("rb") as f:
        data = tomllib.load(f)
    known = {f.name for f in fields(Settings)}
    for key, value in data.items():
        if key not in known:
            raise ValueError(f"config.toml: khóa không hợp lệ '{key}'")
        if isinstance(getattr(settings, key), Path):
            value = Path(value)
            if not value.is_absolute():
                value = PROJECT_ROOT / value
        setattr(settings, key, value)
    return settings
