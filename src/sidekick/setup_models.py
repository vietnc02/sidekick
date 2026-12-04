"""Tải mọi model cần thiết: LLM + embedding (Ollama), Whisper, giọng Piper, MediaPipe."""

from __future__ import annotations

import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import ollama

from .config import load_settings

HAND_LANDMARKER_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
    "hand_landmarker/float16/latest/hand_landmarker.task"
)


def convert_phowhisper(name: str, out_dir: Path) -> None:
    """Chuyển model gốc vinai/PhoWhisper-* (BSD-3) sang CTranslate2 int8 cho faster-whisper.

    Bộ chuyển đổi cần torch + transformers nên chạy trong môi trường tạm của `uv tool run`,
    không cài vào project.
    """
    if (out_dir / "model.bin").exists():
        print(f"  đã có {out_dir}")
        return
    uv = shutil.which("uv")
    if uv is None:
        sys.exit("Cần 'uv' trong PATH để chuyển đổi PhoWhisper (https://docs.astral.sh/uv/).")
    size = name.split("-", 1)[1]  # phowhisper-small -> small
    subprocess.run(
        [
            uv, "tool", "run", "--python", "3.12", "--from", "ctranslate2",
            "--with", "transformers", "--with", "torch",
            "ct2-transformers-converter", "--model", f"vinai/PhoWhisper-{size}",
            "--output_dir", str(out_dir), "--copy_files", "tokenizer.json", "preprocessor_config.json",
            "--quantization", "int8",
        ],
        check=True,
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
    if s.whisper_model.lower().startswith("phowhisper"):
        convert_phowhisper(s.whisper_model, s.whisper_dir / f"{s.whisper_model}-ct2")
    else:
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
