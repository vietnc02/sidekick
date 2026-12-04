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
    llm_num_ctx: int = 2048
    llm_temperature: float = 0.4
    llm_num_gpu: int | None = None  # None = Ollama tự chia; 99 = ép toàn bộ lên GPU (cần dư VRAM)
    history_turns: int = 6

    # RAG
    embed_model: str = "bge-m3"
    embed_on_cpu: bool = True  # giữ VRAM cho LLM
    rag_top_k: int = 3
    # cosine distance, càng nhỏ càng giống. Đo thực tế: câu hỏi IT thật <= 0.32, câu chào hỏi >= 0.53
    rag_max_distance: float = 0.45
    rag_relative_margin: float = 0.1  # bỏ đoạn kém đoạn tốt nhất quá mức này

    # Nhận dạng giọng nói (faster-whisper)
    # Đo trên giọng thật của người dùng (micro webcam rất nhỏ): large-v3-turbo nghe đúng hoàn toàn,
    # PhoWhisper-small / Whisper small nghe sai thuật ngữ ("nốt cơ", "động cơ" thay vì Docker).
    # Trên GPU (GTX 1660 Ti, int8_float16, ~0.5GB VRAM) mất ~1.1s/câu; trên CPU ~8s.
    # Máy yếu không có GPU có thể dùng "phowhisper-small" (nhanh trên CPU, kém hơn với thuật ngữ tiếng Anh).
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

    # Camera & cử chỉ
    gestures_enabled: bool = True
    camera_index: int = 0
    gesture_hold_ms: int = 800  # giữ cử chỉ bao lâu mới tính
    gesture_cooldown_ms: int = 1500  # tránh phát lặp cùng một cử chỉ

    # Lịch sử học: các khái niệm bạn đã giơ 👍 "hiểu rồi"
    learned_file: Path = PROJECT_ROOT / "data" / "learned.jsonl"

    # Trợ lý cá nhân: công cụ
    allow_internet: bool = True  # cho phép tìm web / xem thời tiết (câu tìm kiếm sẽ gửi ra Internet)
    reminders_file: Path = PROJECT_ROOT / "data" / "reminders.json"
    notes_file: Path = PROJECT_ROOT / "data" / "notes.md"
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
