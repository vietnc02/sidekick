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
    """Đọc thành tiếng ở luồng nền để LLM vừa sinh chữ vừa đọc được.

    Hai luồng nối nhau: một luồng tổng hợp giọng (Piper), một luồng phát. Câu sau được tổng hợp sẵn trong lúc
    câu trước đang phát, nên giữa các câu không còn khoảng lặng chờ tổng hợp (~0.3 giây với câu dài).
    """

    def __init__(self, settings: Settings):
        model = settings.piper_dir / f"{settings.piper_voice}.onnx"
        if not model.exists():
            raise FileNotFoundError(f"Không thấy giọng Piper: {model}. Chạy 'uv run sidekick-setup'.")
        self.voice = PiperVoice.load(model)
        self.syn_config = SynthesisConfig(length_scale=settings.tts_length_scale)
        self.lexicon = Lexicon(settings.lexicon_file)
        # _texts đếm câu cho tới khi phát xong (busy/wait dựa vào nó); _audio chỉ giữ tối đa 2 câu đã tổng hợp.
        self._texts: queue.Queue[tuple[int, str]] = queue.Queue()
        self._audio: queue.Queue[tuple[int, np.ndarray, int]] = queue.Queue(maxsize=2)
        self._gen = 0  # tăng mỗi lần stop(): câu thuộc lượt cũ bị bỏ ở mọi khâu
        self._paused = threading.Event()
        threading.Thread(target=self._synth_loop, daemon=True).start()
        threading.Thread(target=self._play_loop, daemon=True).start()

    def say(self, text: str) -> None:
        self._texts.put((self._gen, text))

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def pause(self) -> None:
        """Tạm dừng ngay giữa câu; các câu sau vẫn được giữ lại để đọc tiếp."""
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def wait(self) -> None:
        self._texts.join()

    @property
    def busy(self) -> bool:
        """Đang đọc hoặc còn câu chờ đọc."""
        return self._texts.unfinished_tasks > 0

    def stop(self) -> None:
        """Dừng hẳn: bỏ các câu đang chờ (kể cả câu đã tổng hợp sẵn) và dừng phát ngay."""
        self._gen += 1
        self._paused.clear()
        for q in (self._texts, self._audio):
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
                self._texts.task_done()

    def _synth_loop(self) -> None:
        while True:
            gen, text = self._texts.get()
            audio = self._synthesize(text) if gen == self._gen else None
            if audio is None or gen != self._gen:
                self._texts.task_done()  # câu rỗng hoặc đã bị dừng: coi như đọc xong
                continue
            self._audio.put((gen, *audio))

    def _play_loop(self) -> None:
        while True:
            gen, audio, sample_rate = self._audio.get()
            try:
                if gen == self._gen:
                    self._play(audio, sample_rate, gen)
            finally:
                self._texts.task_done()

    def _synthesize(self, text: str) -> tuple[np.ndarray, int] | None:
        spoken = self.lexicon.apply(text).strip()
        if not spoken:
            return None
        chunks = list(self.voice.synthesize(spoken, self.syn_config))
        if not chunks:
            return None
        return np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32), chunks[0].sample_rate

    def _play(self, audio: np.ndarray, sample_rate: int, gen: int) -> None:
        """Phát qua luồng âm thanh có thể tạm dừng giữa câu (phát im lặng khi đang tạm dừng) hoặc dừng hẳn."""
        pos = 0
        done = threading.Event()

        def callback(outdata, frames, _time, _status):
            nonlocal pos
            if gen != self._gen:  # stop() vừa được gọi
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
