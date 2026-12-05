"""Thu âm từ micro (cắt câu bằng VAD) và chuyển giọng nói thành chữ bằng faster-whisper."""

from __future__ import annotations

import collections
import glob
import os
import queue
import re
from collections.abc import Callable
from pathlib import Path

import numpy as np
import sounddevice as sd
import webrtcvad
from faster_whisper import WhisperModel

from .config import Settings

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000
FRAME_BYTES = FRAME_SAMPLES * 2  # int16

# "Mồi" ngữ cảnh cho Whisper để nhận đúng chính tả tên riêng / từ tiếng Anh hay gặp.
ASR_PROMPT = (
    # Câu nói pha tiếng Anh kiểu giới trẻ: Whisper bắt chước cách viết trong câu mồi, nên viết luôn "deadline",
    # "chill" thay vì phiên âm "đét lai", "chiu". Đặt ĐẦU câu mồi: câu mồi quá dài thì Whisper cắt bỏ phần đầu,
    # mất phần này còn hơn mất câu lệnh mẫu và tên app ở sau.
    "Deadline gấp quá, check mail rồi gửi feedback cho team nhé. Tối nay chill, xem livestream của idol, "
    "đăng story, review outfit. Đơn có freeship, voucher không? Đừng overthinking, toxic là red flag. "
    # Đo trên giọng người dùng: không có câu mồi kiểu lệnh, "Mở bài hát..." hay bị nghe thành "Mà/Màu bài hát...".
    "Mở YouTube. Mở bài hát trên YouTube. Bật nhạc. Mở Zalo. Tìm trên Google. Hẹn giờ 10 phút. "
    "Nhắc tôi lúc 8 giờ tối. Thời tiết hôm nay thế nào?"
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
        self.gain = float(settings.mic_gain)
        self.vad = webrtcvad.Vad(settings.vad_aggressiveness)
        self.silence_frames = settings.silence_ms // FRAME_MS
        self.min_speech_frames = min_speech_ms // FRAME_MS
        self.max_frames = max_utterance_s * 1000 // FRAME_MS

    def listen(
        self,
        should_abort: Callable[[], bool] = lambda: False,
        start_timeout_s: float | None = None,
        should_stop: Callable[[], bool] = lambda: False,
        immediate: bool = False,
        end_on_silence: bool = True,
    ) -> np.ndarray | None:
        """Thu một câu nói.

        should_abort(): True thì bỏ đoạn đang thu, trả None (ví dụ khi trợ lý bắt đầu nói).
        should_stop(): True thì dừng và trả phần đã thu (người dùng bấm mic lần nữa để gửi).
        start_timeout_s: chừng ấy giây mà người dùng chưa nói gì thì trả None.
        immediate: thu ngay từ đầu (người dùng vừa bấm mic), không đợi phát hiện lời nói mới bắt đầu ghi.
        end_on_silence: False khi người dùng đang GIỮ phím nói: chỉ dừng khi thả phím (should_stop).
        """
        frames: queue.Queue[bytes] = queue.Queue()
        waited = 0

        def callback(indata, _frames, _time, _status):
            frames.put(bytes(indata))

        ring: collections.deque[tuple[bytes, bool]] = collections.deque(maxlen=10)  # 300 ms
        voiced: list[bytes] = []
        triggered = immediate
        silent = 0
        speech = 0
        if immediate and start_timeout_s is None:
            start_timeout_s = 8.0  # bấm mic mà 8 giây không nói gì thì thôi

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
                if should_stop():
                    break
                frame = frames.get()
                if len(frame) != FRAME_BYTES:
                    continue
                if self.gain != 1.0:  # micro thu nhỏ: khuếch đại trước khi phát hiện lời nói
                    amplified = np.frombuffer(frame, dtype=np.int16).astype(np.float32) * self.gain
                    frame = np.clip(amplified, -32768, 32767).astype(np.int16).tobytes()
                is_speech = self.vad.is_speech(frame, SAMPLE_RATE)
                if not triggered:
                    waited += 1
                    if start_timeout_s is not None and waited * FRAME_MS > start_timeout_s * 1000:
                        return None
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
                if not end_on_silence:
                    silent = 0  # đang giữ phím: im lặng giữa câu không kết thúc
                elif immediate and speech < self.min_speech_frames:
                    # vừa bấm mic, chưa nói: chưa tính im lặng, chỉ chờ tối đa start_timeout_s
                    silent = 0
                    if len(voiced) * FRAME_MS > start_timeout_s * 1000:
                        return None
                if silent >= self.silence_frames or len(voiced) >= self.max_frames:
                    break

        if speech < self.min_speech_frames:
            return None
        pcm = np.frombuffer(b"".join(voiced), dtype=np.int16)
        return pcm.astype(np.float32) / 32768.0


# Cách đọc trùng với từ tiếng Việt thật -> không tự đổi ngược (vd "bờ ranh" = ranh giới, không phải "branch").
VIETNAMESE_WORDS = {"bờ ranh", "mít tinh", "ai đồ"}


class TermFixer:
    """Đổi từ tiếng Anh bị nhận dạng thành phiên âm tiếng Việt về lại tiếng Anh ("du túp" -> "YouTube").

    Dùng chiều ngược của từ điển phát âm (chỉ các cách đọc từ 2 âm tiết trở lên, để tránh đổi nhầm
    từ tiếng Việt thường), cộng thêm data/asr_fixes.tsv cho các biến thể hay gặp.
    """

    def __init__(self, lexicon_file: Path, *fixes_files: Path):
        mapping: dict[str, str] = {}
        for path, min_words in ((lexicon_file, 2), *((f, 1) for f in fixes_files)):
            if not path.exists():
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip() or line.startswith("#") or "\t" not in line:
                    continue
                left, right = (x.strip() for x in line.split("\t", 1))
                # pronunciation.tsv: từ<TAB>cách đọc ; asr_fixes.tsv: cách nghe nhầm<TAB>từ đúng
                heard, term = (right, left) if path == lexicon_file else (left, right)
                if len(heard.split()) >= min_words and heard.lower() not in VIETNAMESE_WORDS:
                    mapping[heard.lower()] = term
        self.mapping = mapping
        keys = sorted(mapping, key=len, reverse=True)
        self.pattern = (
            re.compile(r"(?<!\w)(" + "|".join(map(re.escape, keys)) + r")(?!\w)", re.IGNORECASE) if keys else None
        )

    def apply(self, text: str) -> str:
        if not self.pattern:
            return text
        return self.pattern.sub(lambda m: self.mapping[m.group(0).lower()], text)


def _enable_cuda_dlls() -> None:
    """Thư viện CUDA (cuBLAS, cuDNN) cài qua pip nằm trong site-packages/nvidia/*/bin; cho Windows tìm thấy."""
    try:
        import nvidia
    except ImportError:
        return
    for base in nvidia.__path__:
        for d in glob.glob(os.path.join(base, "*", "bin")):
            os.add_dll_directory(d)
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


class Transcriber:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.language = settings.whisper_language or None
        name = settings.whisper_model
        # PhoWhisper (VinAI, tinh chỉnh cho tiếng Việt) được chuyển sẵn sang CTranslate2 bởi sidekick-setup.
        self.is_pho = name.lower().startswith("phowhisper")
        self.model_path = str(settings.whisper_dir / f"{name}-ct2") if self.is_pho else name
        self.device = self._load(settings.whisper_device)
        self.vocabulary = ""
        self.reload_fixes()

    def reload_fixes(self) -> None:
        """Nạp lại bảng sửa từ (gọi sau khi người dùng dạy thêm từ mới)."""
        s = self.settings
        self.fixer = TermFixer(s.lexicon_file, s.lexicon_file.with_name("asr_fixes.tsv"), s.learned_words_file)

    def _load(self, device: str) -> str:
        """Nạp model lên GPU nếu có (nhanh gấp ~7 lần), không được thì về CPU. Trả thiết bị đang dùng."""
        if device in ("auto", "cuda"):
            _enable_cuda_dlls()
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                compute = self.settings.whisper_compute_type
                try:
                    self.model = WhisperModel(
                        self.model_path,
                        device="cuda",
                        compute_type="int8_float16" if compute == "auto" else compute,
                        download_root=str(self.settings.whisper_dir),
                    )
                    return "cuda"
                except Exception as e:
                    if device == "cuda":
                        raise
                    print(f"[stt] Không dùng được GPU ({e}), chuyển sang CPU")
        compute = self.settings.whisper_compute_type
        self.model = WhisperModel(
            self.model_path,
            device="cpu",
            compute_type="int8" if compute in ("auto", "int8_float16") else compute,
            download_root=str(self.settings.whisper_dir),
        )
        return "cpu"

    @property
    def prompt(self) -> str:
        return ASR_PROMPT + (f" Ứng dụng trên máy: {self.vocabulary}." if self.vocabulary else "")

    def set_vocabulary(self, names: str) -> None:
        """Tên app trên máy (Teams, Discord...) để Whisper nghe đúng tên tiếng Anh thay vì phiên âm ("Tim")."""
        self.vocabulary = names

    def transcribe(self, audio: np.ndarray) -> str:
        # Micro thu nhỏ (đo thực tế: webcam chỉ đạt đỉnh 0.04): chuẩn hóa âm lượng để model nghe rõ.
        peak = float(np.abs(audio).max()) if len(audio) else 0.0
        if 0 < peak < 0.5:
            audio = audio * min(0.5 / peak, 20.0)
        try:
            return self._transcribe(audio)
        except RuntimeError as e:
            if self.device != "cuda" or "memory" not in str(e).lower():
                raise
            print("[stt] GPU hết bộ nhớ, chuyển nhận dạng giọng nói sang CPU")
            self.device = self._load("cpu")
            return self._transcribe(audio)

    def _transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.model.transcribe(
            audio,
            language=self.language,
            # PhoWhisper được huấn luyện không có câu mồi; mồi vào lại làm nó nhận sai.
            initial_prompt=None if self.is_pho else self.prompt,
            beam_size=1,
            # Mặc định Whisper thử lại tới 6 lần khi không chắc (có lúc mất ~20 giây); chỉ cho thử lại 1 lần.
            temperature=(0.0, 0.4),
            repetition_penalty=1.1,  # chống lặp vô hạn ("..........")
            max_new_tokens=min(int(len(audio) / SAMPLE_RATE * 25) + 24, 440),
            condition_on_previous_text=False,
            vad_filter=True,  # cắt đoạn không có tiếng người (tránh Whisper "bịa" thêm câu ở phần im lặng/ồn)
            vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 200},
        )
        # Bỏ đoạn Whisper không chắc (thường là tiếng ồn, nhạc, tiếng video phát từ loa).
        parts = [s.text.strip() for s in segments if s.no_speech_prob < 0.6 and s.avg_logprob > -1.0]
        text = " ".join(parts).strip()
        if any(h in text.lower() for h in HALLUCINATIONS) or text.lower().strip(" .") in {"", "unk"}:
            return ""
        return clean_transcript(self.fixer.apply(text))


# Rác Whisper hay sinh ra sau khi câu đã kết thúc: "... là gì vậy. a.c. a.c. a" (chữ thường Latin không dấu, rất ngắn).
JUNK_TAIL = re.compile(r"(?<=[.!?])(?:\s+[a-z]{1,3}(?:\.[a-z]{0,3})*\.?)+\s*$")
# Chữ cái lẻ dính ở đầu câu do tiếng ồn: "H hôm nay..." / "P hôm nay..."
JUNK_HEAD = re.compile(r"^[a-zA-Z]\s+(?=\w{2,})")


# Câu kết thúc bằng những từ này thì gần như chắc chắn người dùng chỉ đang ngập ngừng, chưa nói xong.
CONNECTORS = {
    "và", "rồi", "là", "thì", "mà", "nhưng", "của", "với", "để", "cho", "về", "như", "hoặc", "hay", "nếu",
    "vì", "nên", "khi", "còn", "tức", "kiểu", "ờ", "ừm", "giống", "so", "sánh", "giữa", "các", "những",
}
# "rồi" sau những từ này là câu đã xong ("hiểu rồi", "xong rồi"), không phải đang nối ý.
DONE_BEFORE_ROI = {"hiểu", "xong", "được", "biết", "nhớ", "thôi", "ổn", "đủ", "hết"}


def looks_unfinished(text: str) -> bool:
    words = re.sub(r"[^\w\s]", " ", text.lower()).split()
    if not words or words[-1] not in CONNECTORS:
        return False
    if words[-1] == "rồi" and len(words) >= 2 and words[-2] in DONE_BEFORE_ROI:
        return False
    return True


def clean_transcript(text: str) -> str:
    text = re.sub(r"([.,!?…])\1+", r"\1", text)
    text = JUNK_TAIL.sub("", text)
    text = JUNK_HEAD.sub("", text).strip()
    return text[:1].upper() + text[1:]
