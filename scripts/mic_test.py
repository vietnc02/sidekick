"""Thử micro: ghi âm giọng bạn trên từng micro, đo âm lượng, cho các model nhận dạng nghe thử.

Chạy:  .venv\\Scripts\\python scripts\\mic_test.py
File ghi âm lưu ở data/recordings/ (không đưa lên GitHub) để so sánh model sau.
"""

from __future__ import annotations

import sys
import time
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.stdout.reconfigure(encoding="utf-8")

from sidekick.config import PROJECT_ROOT, load_settings  # noqa: E402

SENTENCE = "Giải thích cho mình Docker là gì, rồi chi tiết hơn đi"
SECONDS = 6
SR = 16000
OUT = PROJECT_ROOT / "data" / "recordings"


def mics() -> list[tuple[int, str]]:
    found = []
    for i, d in enumerate(sd.query_devices()):
        name = d["name"]
        if d["max_input_channels"] > 0 and d["hostapi"] == 0 and "Steam" not in name and "Mapper" not in name:
            found.append((i, name))
    return found


def record(device: int) -> np.ndarray:
    for n in (3, 2, 1):
        print(f"   {n}...", end=" ", flush=True)
        time.sleep(1)
    print(">>> NÓI ĐI! <<<", flush=True)
    audio = sd.rec(SECONDS * SR, samplerate=SR, channels=1, dtype="float32", device=device)
    for s in range(SECONDS, 0, -1):
        print(f"   (còn {s} giây)", flush=True)
        time.sleep(1)
    sd.wait()
    print("   Đã ghi xong, đang cho máy nghe thử...", flush=True)
    return audio[:, 0].copy()


def save(audio: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


def main() -> None:
    settings = load_settings()
    print("Đang nạp model nhận dạng...")
    from faster_whisper import WhisperModel

    from sidekick.stt import Transcriber

    pho = Transcriber(settings)
    small = WhisperModel("small", device="cpu", compute_type="int8", download_root=str(settings.whisper_dir))

    print(f'\nMỗi micro ghi {SECONDS} giây. Khi thấy ">>> NÓI ĐI! <<<", hãy nói rõ ràng câu:\n   "{SENTENCE}"\n')
    for idx, name in mics():
        input(f"=> Micro [{idx}] {name} - nhấn Enter khi sẵn sàng...")
        audio = record(idx)
        peak = float(np.max(np.abs(audio)))
        rms_db = 20 * np.log10(float(np.sqrt(np.mean(audio**2))) + 1e-9)
        path = OUT / f"mic{idx}_{time.strftime('%H%M%S')}.wav"
        save(audio, path)
        verdict = "QUÁ NHỎ" if peak < 0.05 else ("BỊ RÈ/VỠ" if peak > 0.98 else "ổn")
        print(f"   Âm lượng: đỉnh {peak:.2f}, trung bình {rms_db:.0f} dB  -> {verdict}")
        heard_pho = pho.transcribe(audio)
        print(f"   PhoWhisper nghe: {heard_pho or '(không nhận được gì)'}")
        segs, _ = small.transcribe(audio, language="vi", beam_size=1)
        heard_small = " ".join(s.text.strip() for s in segs)
        print(f"   Whisper small nghe: {heard_small or '(không nhận được gì)'}")
        print(f"   Đã lưu {path}\n")
        with (OUT / "results.txt").open("a", encoding="utf-8") as f:
            f.write(
                f"{path.name} | mic [{idx}] {name} | đỉnh {peak:.2f} | {rms_db:.0f} dB | {verdict}\n"
                f"   pho: {heard_pho}\n   small: {heard_small}\n"
            )
    print("Xong! Quay lại Claude Code và nhắn 'xong' để mình phân tích.")


if __name__ == "__main__":
    main()
