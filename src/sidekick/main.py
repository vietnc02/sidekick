"""Giao diện dòng lệnh của Sidekick (lệnh `sidekick`). Giao diện cửa sổ chat ở app.py."""

from __future__ import annotations

import argparse
import threading

from .core import Core, UI


class ConsoleUI(UI):
    def status(self, state: str, detail: str = "") -> None:
        if state == "loading":
            print(f"⏳ {detail}")
        elif state == "listening":
            print("🎤 Đang nghe...", end="\r", flush=True)

    def user(self, text: str, voice: bool, stt_seconds: float | None) -> None:
        if voice:
            print(f"Bạn: {text}   [{stt_seconds:.1f}s]")

    def bot_start(self) -> None:
        print("Sidekick: ", end="", flush=True)

    def bot_sentence(self, text: str) -> None:
        print(text, end=" ", flush=True)

    def bot_end(self, sources: list[str], first_seconds: float | None, cancelled: bool) -> None:
        print()
        meta = f"câu đầu sau {first_seconds or 0:.1f}s"
        if sources:
            meta += " · nguồn: " + "; ".join(sources)
        print(f"  [{meta}]" + ("  (đã dừng)" if cancelled else "") + "\n")

    def bot_line(self, text: str) -> None:
        print(f"Sidekick: {text}\n")

    def gesture(self, icon: str, label: str) -> None:
        print(f"\n{icon}  {label}")

    def action(self, icon: str, text: str) -> None:
        print(f"\n   {icon} {text}")

    def reminder(self, text: str) -> None:
        print("\n⏰ ĐẾN GIỜ NHẮC!\a")

    def info(self, text: str) -> None:
        print(f"({text})\n")

    def error(self, text: str) -> None:
        print(f"\n[!] {text}\n")

    def camera_changed(self, on: bool) -> None:
        if on:
            from .gestures import GESTURES

            print("Cử chỉ: " + "  ".join(f"{g.icon} {g.label.lower()}" for g in GESTURES.values()))

    def exit(self) -> None:
        print("\nTạm biệt!")


def list_mics() -> None:
    import sounddevice as sd

    default_in = sd.default.device[0]
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and d["hostapi"] == 0:
            mark = "*" if i == default_in else " "
            print(f"{mark} {i}: {d['name']}")


def main() -> None:
    from .console import acquire_single_instance, setup_console

    setup_console()
    parser = argparse.ArgumentParser(description="Sidekick - AI agent cá nhân giải thích kiến thức IT, chạy local.")
    parser.add_argument("--text", action="store_true", help="gõ câu hỏi thay vì nói")
    parser.add_argument("--mute", action="store_true", help="không đọc câu trả lời thành tiếng")
    parser.add_argument("--mic", type=int, help="chỉ số micro (xem --list-mics)")
    parser.add_argument("--list-mics", action="store_true", help="liệt kê micro rồi thoát")
    parser.add_argument("--no-camera", action="store_true", help="tắt nhận diện cử chỉ")
    parser.add_argument("--camera", type=int, help="chỉ số webcam (mặc định 0)")
    parser.add_argument("--show-camera", action="store_true", help="hiện cửa sổ camera để xem nhận diện tay")
    args = parser.parse_args()

    if args.list_mics:
        list_mics()
        return
    if not acquire_single_instance():
        print("Sidekick đang chạy ở một cửa sổ khác rồi. Đóng cửa sổ đó trước khi mở lại.")
        return

    from .config import load_settings

    settings = load_settings()
    if args.mic is not None:
        settings.mic_device = args.mic
    if args.camera is not None:
        settings.camera_index = args.camera
    if args.no_camera:
        settings.gestures_enabled = False

    core = Core(settings, ConsoleUI(), voice=not args.text, tts=not args.mute, show_camera=args.show_camera)
    core.load()
    print("Sẵn sàng! Hỏi về bất kỳ khái niệm IT nào. Nói 'thoát' để dừng, 'làm mới' để đổi chủ đề.")
    core.start()
    if args.text:
        print("(Chế độ gõ phím: gõ câu hỏi rồi Enter)\n")
        threading.Thread(target=_read_keyboard, args=(core,), daemon=True).start()
    core.run()


def _read_keyboard(core: Core) -> None:
    while True:
        try:
            text = input()
        except (EOFError, KeyboardInterrupt):
            core.request_exit()
            return
        core.submit_text(text)


if __name__ == "__main__":
    main()
