"""Đọc câu trả lời thành tiếng bằng Piper, kèm từ điển phát âm cho từ tiếng Anh."""

from __future__ import annotations

import queue
import re
import threading
from pathlib import Path

import numpy as np
import sounddevice as sd
from piper_tts import PiperVoice
from piper_tts.config import SynthesisConfig

from .config import Settings

# Cách đọc chữ cái tiếng Anh theo kiểu người Việt, dùng để đánh vần từ viết tắt (API, CPU...).
LETTERS = {
    "A": "ây", "B": "bi", "C": "xi", "D": "đi", "E": "i", "F": "ép", "G": "gi",
    "H": "ết", "I": "ai", "J": "giây", "K": "cây", "L": "eo", "M": "em", "N": "en",
    "O": "âu", "P": "pi", "Q": "kiu", "R": "a", "S": "ét", "T": "ti", "U": "diu",
    "V": "vi", "W": "đáp bờ liu", "X": "ích", "Y": "quai", "Z": "dét",
}
ACRONYM = re.compile(r"\b[A-Z]{2,6}s?\b")
MARKDOWN = re.compile(r"[*_#>`|~]+")


class Lexicon:
    """Thay từ tiếng Anh bằng cách đọc phiên âm tiếng Việt trước khi đưa vào TTS."""

    def __init__(self, path: Path):
        self.readings: dict[str, str] = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "\t" not in line:
                    continue
                term, reading = line.split("\t", 1)
                self.readings[term.strip().lower()] = reading.strip()
        terms = sorted(self.readings, key=len, reverse=True)
        self.pattern = (
            re.compile(r"(?<!\w)(" + "|".join(map(re.escape, terms)) + r")(?!\w)", re.IGNORECASE)
            if terms
            else None
        )

    def apply(self, text: str) -> str:
        text = MARKDOWN.sub(" ", text)
        if self.pattern:
            text = self.pattern.sub(lambda m: self.readings[m.group(0).lower()], text)
        return ACRONYM.sub(self._spell, text)

    @staticmethod
    def _spell(match: re.Match) -> str:
        word = match.group(0)
        if word.endswith("s") and word[:-1].isupper():
            word = word[:-1]
        return " ".join(LETTERS[c] for c in word)


class Speaker:
    """Phát giọng nói ở luồng riêng để LLM vừa sinh chữ vừa đọc được."""

    def __init__(self, settings: Settings):
        model = settings.piper_dir / f"{settings.piper_voice}.onnx"
        if not model.exists():
            raise FileNotFoundError(f"Không thấy giọng Piper: {model}. Chạy 'uv run sidekick-setup'.")
        self.voice = PiperVoice.load(model)
        self.syn_config = SynthesisConfig(length_scale=settings.tts_length_scale)
        self.lexicon = Lexicon(settings.lexicon_file)
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._stopped = threading.Event()
        self._paused = threading.Event()
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()

    def say(self, text: str) -> None:
        self._stopped.clear()
        self._queue.put(text)

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def pause(self) -> None:
        """Tạm dừng ngay giữa câu; các câu sau vẫn được giữ lại để đọc tiếp."""
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def wait(self) -> None:
        self._queue.join()

    @property
    def busy(self) -> bool:
        """Đang đọc hoặc còn câu chờ đọc."""
        return self._queue.unfinished_tasks > 0

    def stop(self) -> None:
        """Dừng hẳn: bỏ các câu đang chờ và dừng phát ngay."""
        self._stopped.set()
        self._paused.clear()
        while True:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break

    def _run(self) -> None:
        while True:
            text = self._queue.get()
            try:
                if text and not self._stopped.is_set():
                    self._speak(text)
            finally:
                self._queue.task_done()

    def _speak(self, text: str) -> None:
        spoken = self.lexicon.apply(text).strip()
        if not spoken:
            return
        chunks = list(self.voice.synthesize(spoken, self.syn_config))
        if not chunks or self._stopped.is_set():
            return
        audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
        self._play(audio, chunks[0].sample_rate)

    def _play(self, audio: np.ndarray, sample_rate: int) -> None:
        """Phát qua luồng âm thanh có thể tạm dừng giữa câu (phát im lặng khi đang tạm dừng) hoặc dừng hẳn."""
        pos = 0
        done = threading.Event()

        def callback(outdata, frames, _time, _status):
            nonlocal pos
            if self._stopped.is_set():
                outdata.fill(0)
                raise sd.CallbackStop
            if self._paused.is_set():
                outdata.fill(0)
                return
            chunk = audio[pos : pos + frames]
            outdata[: len(chunk), 0] = chunk
            outdata[len(chunk) :, 0] = 0
            pos += len(chunk)
            if pos >= len(audio):
                raise sd.CallbackStop

        with sd.OutputStream(samplerate=sample_rate, channels=1, dtype="float32", callback=callback,
                             finished_callback=done.set):
            done.wait()
