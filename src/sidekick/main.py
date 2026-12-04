"""Vòng lặp chính: giọng nói / bàn phím / cử chỉ → hàng đợi sự kiện → tra cứu → trả lời → đọc.

Mỗi nguồn đầu vào chạy ở luồng riêng và đẩy sự kiện vào một hàng đợi chung.
Luồng chính xử lý lần lượt từng sự kiện. Cử chỉ có thể ngắt lời ngay lập tức.
"""

from __future__ import annotations

import argparse
import json
import queue
import threading
import time
from datetime import datetime

from .config import load_settings

EXIT_WORDS = {"thoát", "tạm biệt", "exit", "quit", "bye"}
RESET_WORDS = {"làm mới", "reset", "chủ đề mới"}

# Cử chỉ -> câu yêu cầu gửi cho LLM về chủ đề vừa hỏi
FOLLOW_UPS = {
    "simpler": "Giải thích lại ý vừa rồi đơn giản hơn nữa, như nói với người hoàn toàn không biết IT, dùng một ví von đời thường.",
    "example": "Cho một ví dụ thực tế, cụ thể về cách nó được dùng trong đời sống hoặc trong công ty.",
    "compare": "So sánh nó với một khái niệm liên quan mà người ta hay nhầm lẫn nhất, nêu điểm giống và khác chính.",
}


def list_mics() -> None:
    import sounddevice as sd

    default_in = sd.default.device[0]
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and d["hostapi"] == 0:
            mark = "*" if i == default_in else " "
            print(f"{mark} {i}: {d['name']}")


class App:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.settings = s = load_settings()
        if args.mic is not None:
            s.mic_device = args.mic
        if args.camera is not None:
            s.camera_index = args.camera
        if args.no_camera:
            s.gestures_enabled = False

        self.events: queue.Queue[tuple] = queue.Queue()
        self.thinking = threading.Event()  # đang sinh câu trả lời
        self.cancel = threading.Event()  # yêu cầu dừng câu trả lời hiện tại
        self.stopping = threading.Event()

        from .llm import Sidekick
        from .rag import KnowledgeBase

        print("Đang khởi động...")
        kb = KnowledgeBase(s)
        if kb.is_empty():
            print("  (Kho kiến thức trống - chạy 'uv run sidekick-ingest' để nạp thư mục knowledge/)")
        self.agent = Sidekick(s, kb)

        self.speaker = None
        if not args.mute:
            from .tts import Speaker

            self.speaker = Speaker(s)

        self.listener = self.transcriber = None
        if not args.text:
            from .stt import MicListener, Transcriber

            self.listener = MicListener(s)
            self.transcriber = Transcriber(s)

        self.watcher = None
        if s.gestures_enabled:
            from .gestures import GESTURES, GestureWatcher

            self.watcher = GestureWatcher(s, self._on_gesture, show_window=args.show_camera)
            self.gesture_help = "  ".join(f"{g.icon} {g.label.lower()}" for g in GESTURES.values())

        self.agent.warmup()

    # ---------- trạng thái ----------

    def busy(self) -> bool:
        return self.thinking.is_set() or bool(self.speaker and self.speaker.busy)

    def _interrupt(self) -> None:
        self.cancel.set()
        if self.speaker:
            self.speaker.stop()

    # ---------- nguồn sự kiện (chạy ở luồng riêng) ----------

    def _on_gesture(self, gesture) -> None:
        # Gọi từ luồng camera: ngắt lời ngay, rồi để luồng chính xử lý tiếp.
        if self.busy():
            self._interrupt()
        self.events.put(("gesture", gesture))

    def _voice_loop(self) -> None:
        while not self.stopping.is_set():
            # Không nghe khi đang nói để khỏi tự nghe lại chính mình; chờ thêm chút cho hết dư âm.
            if self.busy():
                time.sleep(0.1)
                continue
            time.sleep(0.3)
            if self.busy():
                continue
            print("🎤 Đang nghe...", end="\r", flush=True)
            audio = self.listener.listen(should_abort=lambda: self.busy() or self.stopping.is_set())
            if audio is None:
                continue
            t0 = time.perf_counter()
            text = self.transcriber.transcribe(audio)
            if text:
                self.events.put(("say", text, time.perf_counter() - t0))

    def _text_loop(self) -> None:
        while not self.stopping.is_set():
            try:
                text = input()
            except (EOFError, KeyboardInterrupt):
                self.events.put(("exit",))
                return
            if text.strip():
                self.events.put(("say", text.strip(), None))

    # ---------- xử lý ----------

    def _speak_line(self, text: str) -> None:
        print(f"Sidekick: {text}\n")
        if self.speaker:
            self.speaker.say(text)

    def _answer(self, prompt: str, follow_up: bool = False) -> None:
        self.thinking.set()
        self.cancel.clear()
        t0 = time.perf_counter()
        first = None
        try:
            print("Sidekick: ", end="", flush=True)
            gen = self.agent.ask(prompt, follow_up=follow_up)
            for sentence in gen:
                if self.cancel.is_set():
                    break
                if first is None:
                    first = time.perf_counter() - t0
                print(sentence, end=" ", flush=True)
                if self.speaker and not self.cancel.is_set():
                    self.speaker.say(sentence)
            gen.close()
            print()
            meta = f"câu đầu sau {first or 0:.1f}s"
            if self.agent.last_sources:
                meta += " · nguồn: " + "; ".join(self.agent.last_sources)
            print(f"  [{meta}]\n")
        finally:
            self.thinking.clear()
        while self.speaker and self.speaker.busy and not self.cancel.is_set():
            time.sleep(0.05)
        if self.cancel.is_set():
            print("  (đã dừng)\n")

    def _repeat(self) -> None:
        from .llm import pop_sentences

        if not self.agent.last_answer:
            self._speak_line("Mình chưa nói gì để nhắc lại cả.")
            return
        print(f"Sidekick (nhắc lại): {self.agent.last_answer}\n")
        if self.speaker:
            self.cancel.clear()
            sentences, rest = pop_sentences(self.agent.last_answer + "\n")
            for sentence in [*sentences, rest]:
                if sentence.strip():
                    self.speaker.say(sentence)

    def _log_learned(self) -> None:
        topic = self.agent.last_topic
        if not topic:
            self._speak_line("Bạn hỏi mình một khái niệm trước nhé.")
            return
        path = self.settings.learned_file
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            record = {"topic": topic, "answer": self.agent.last_answer, "at": datetime.now().isoformat(timespec="seconds")}
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._speak_line("Tuyệt! Mình đã ghi nhớ. Bạn muốn tìm hiểu gì tiếp?")

    def _handle_gesture(self, gesture) -> None:
        print(f"\n{gesture.icon}  {gesture.label}")
        if gesture.name == "stop":
            return
        if gesture.name == "repeat":
            self._repeat()
        elif gesture.name == "understood":
            self._log_learned()
        elif gesture.name in FOLLOW_UPS:
            if not self.agent.last_topic:
                self._speak_line("Bạn hỏi mình một khái niệm trước, rồi dùng cử chỉ để hỏi thêm nhé.")
                return
            self._answer(FOLLOW_UPS[gesture.name], follow_up=True)

    def _handle_text(self, text: str, stt_seconds: float | None) -> bool:
        """Trả False nếu người dùng muốn thoát."""
        if stt_seconds is not None:
            print(f"Bạn: {text}   [{stt_seconds:.1f}s]")
        normalized = text.lower().strip(" .!?")
        if normalized in EXIT_WORDS:
            return False
        if normalized in RESET_WORDS:
            self.agent.reset()
            print("(Đã xóa lịch sử hội thoại)\n")
            return True
        self._answer(text)
        return True

    def run(self) -> None:
        print("Sẵn sàng! Hỏi về bất kỳ khái niệm IT nào. Nói 'thoát' để dừng, 'làm mới' để đổi chủ đề.")
        if self.watcher:
            print("Cử chỉ: " + self.gesture_help)
            self.watcher.start()
        if self.args.text:
            print("(Chế độ gõ phím: gõ câu hỏi rồi Enter)")
        print()

        source = self._text_loop if self.args.text else self._voice_loop
        threading.Thread(target=source, daemon=True).start()

        try:
            while True:
                try:
                    event = self.events.get(timeout=0.5)  # có timeout để Ctrl+C hoạt động trên Windows
                except queue.Empty:
                    continue
                kind = event[0]
                if kind == "exit":
                    break
                if kind == "say" and not self._handle_text(event[1], event[2]):
                    break
                if kind == "gesture":
                    self._handle_gesture(event[1])
        except KeyboardInterrupt:
            pass
        finally:
            self.stopping.set()
            self._interrupt()
            if self.watcher:
                self.watcher.stop()
            print("\nTạm biệt!")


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
    App(args).run()


if __name__ == "__main__":
    main()
