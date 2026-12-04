"""Thu âm từ micro (cắt câu bằng VAD) và chuyển giọng nói thành chữ bằng faster-whisper."""

from __future__ import annotations

import collections
import queue
from collections.abc import Callable

import numpy as np
import sounddevice as sd
import webrtcvad
from faster_whisper import WhisperModel

from .config import Settings

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000
FRAME_BYTES = FRAME_SAMPLES * 2  # int16

# "Mồi" cho Whisper biết ngữ cảnh IT để nhận đúng chính tả thuật ngữ tiếng Anh.
IT_PROMPT = (
    "Cuộc trò chuyện về công nghệ thông tin, có trộn thuật ngữ tiếng Anh như "
    "API, REST, Docker, Kubernetes, container, database, cache, cloud, DevOps, "
    "CI/CD, OAuth, Git, microservices, load balancer, Python, JavaScript."
)

# Câu Whisper hay "ảo giác" ra khi chỉ có tiếng ồn.
HALLUCINATIONS = (
    "subscribe",
    "đăng ký kênh",
    "ghiền mì gõ",
    "cảm ơn các bạn đã theo dõi",
    "hẹn gặp lại các bạn",
)


class MicListener:
    """Chặn cho tới khi người dùng nói xong một câu, trả về audio float32 16 kHz."""

    def __init__(self, settings: Settings, min_speech_ms: int = 300, max_utterance_s: int = 30):
        self.device = settings.mic_device
        self.vad = webrtcvad.Vad(settings.vad_aggressiveness)
        self.silence_frames = settings.silence_ms // FRAME_MS
        self.min_speech_frames = min_speech_ms // FRAME_MS
        self.max_frames = max_utterance_s * 1000 // FRAME_MS

    def listen(self, should_abort: Callable[[], bool] = lambda: False) -> np.ndarray | None:
        """should_abort() trả True (ví dụ khi trợ lý bắt đầu nói) thì bỏ đoạn đang thu và trả None."""
        frames: queue.Queue[bytes] = queue.Queue()

        def callback(indata, _frames, _time, _status):
            frames.put(bytes(indata))

        ring: collections.deque[tuple[bytes, bool]] = collections.deque(maxlen=10)  # 300 ms
        voiced: list[bytes] = []
        triggered = False
        silent = 0
        speech = 0

        with sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=FRAME_SAMPLES,
            dtype="int16",
            channels=1,
            device=self.device,
            callback=callback,
        ):
            while True:
                if should_abort():
                    return None
                frame = frames.get()
                if len(frame) != FRAME_BYTES:
                    continue
                is_speech = self.vad.is_speech(frame, SAMPLE_RATE)
                if not triggered:
                    ring.append((frame, is_speech))
                    if sum(s for _, s in ring) >= 0.7 * ring.maxlen:
                        triggered = True
                        voiced = [f for f, _ in ring]  # giữ cả đoạn đầu câu
                        speech = len(voiced)
                    continue
                voiced.append(frame)
                if is_speech:
                    silent = 0
                    speech += 1
                else:
                    silent += 1
                if silent >= self.silence_frames or len(voiced) >= self.max_frames:
                    break

        if speech < self.min_speech_frames:
            return None
        pcm = np.frombuffer(b"".join(voiced), dtype=np.int16)
        return pcm.astype(np.float32) / 32768.0


class Transcriber:
    def __init__(self, settings: Settings):
        self.language = settings.whisper_language or None
        self.model = WhisperModel(
            settings.whisper_model,
            device=settings.whisper_device,
            compute_type=settings.whisper_compute_type,
            download_root=str(settings.whisper_dir),
        )

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.model.transcribe(
            audio,
            language=self.language,
            initial_prompt=IT_PROMPT,
            beam_size=1,
            condition_on_previous_text=False,
            vad_filter=False,
        )
        # Bỏ đoạn Whisper không chắc (thường là tiếng ồn, nhạc, tiếng video phát từ loa).
        parts = [s.text.strip() for s in segments if s.no_speech_prob < 0.6 and s.avg_logprob > -1.0]
        text = " ".join(parts).strip()
        if any(h in text.lower() for h in HALLUCINATIONS):
            return ""
        return text
