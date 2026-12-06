"""Tải mọi model cần thiết: LLM + embedding (Ollama), Whisper, giọng Piper, MediaPipe."""

from __future__ import annotations

import subprocess
import sys
import urllib.request

import ollama

from .config import load_settings

HAND_LANDMARKER_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
    "hand_landmarker/float16/latest/hand_landmarker.task"
)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    s = load_settings()
    print(f"Thư mục model: {s.models_dir}")

    for model in (s.llm_model, s.embed_model):
        print(f"[ollama] pull {model} ...")
        ollama.pull(model)

    print(f"[whisper] {s.whisper_model} ...")
    s.whisper_dir.mkdir(parents=True, exist_ok=True)
    from faster_whisper import WhisperModel

    WhisperModel(s.whisper_model, device="cpu", compute_type="int8", download_root=str(s.whisper_dir))

    print(f"[piper] {s.piper_voice} ...")
    s.piper_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, "-m", "piper_tts.download_voices", s.piper_voice, "--download-dir", str(s.piper_dir)],
        check=True,
    )

    target = s.mediapipe_dir / "hand_landmarker.task"
    if not target.exists():
        print("[mediapipe] hand_landmarker.task ...")
        s.mediapipe_dir.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(HAND_LANDMARKER_URL, target)

    print("Xong!")


if __name__ == "__main__":
    main()
