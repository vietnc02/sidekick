"""Lõi của Sidekick, không phụ thuộc giao diện.

Giọng nói, bàn phím/ô chat và camera chạy ở các luồng riêng, cùng đẩy sự kiện vào một hàng đợi.
Một luồng xử lý lần lượt từng sự kiện. Cử chỉ (hoặc nút Dừng) có thể ngắt lời ngay lập tức.
Mọi thứ cần hiển thị đều báo qua đối tượng `ui` (xem lớp UI bên dưới).
"""

from __future__ import annotations

import json
import queue
import threading
import time
from datetime import datetime

import numpy as np

from .config import Settings

EXIT_WORDS = {"thoát", "tạm biệt", "exit", "quit", "bye"}
RESET_WORDS = {"làm mới", "reset", "chủ đề mới"}

# Cử chỉ -> câu yêu cầu gửi cho LLM về chủ đề vừa hỏi
FOLLOW_UPS = {
    "simpler": "Giải thích lại ý vừa rồi đơn giản hơn nữa, như nói với người hoàn toàn không biết IT, dùng một ví von đời thường.",
    "example": "Cho một ví dụ thực tế, cụ thể về cách nó được dùng trong đời sống hoặc trong công ty.",
    "compare": "So sánh nó với một khái niệm liên quan mà người ta hay nhầm lẫn nhất, nêu điểm giống và khác chính.",
}


class UI:
    """Giao diện nhận sự kiện từ lõi. Các lớp con ghi đè những gì cần hiển thị.

    status: "loading" | "idle" | "listening" | "thinking" | "speaking"
    """

    def status(self, state: str, detail: str = "") -> None: ...
    def user(self, text: str, voice: bool, stt_seconds: float | None) -> None: ...
    def bot_start(self) -> None: ...
    def bot_sentence(self, text: str) -> None: ...
    def bot_end(self, sources: list[str], first_seconds: float | None, cancelled: bool) -> None: ...
    def bot_line(self, text: str) -> None: ...
    def gesture(self, icon: str, label: str) -> None: ...
    def action(self, icon: str, text: str) -> None: ...  # Sidekick vừa dùng một công cụ
    def reminder(self, text: str) -> None: ...  # tới giờ nhắc
    def info(self, text: str) -> None: ...
    def error(self, text: str) -> None: ...
    def frame(self, image_bgr, candidate: str | None, progress: float) -> None: ...
    def mic_changed(self, on: bool) -> None: ...
    def camera_changed(self, on: bool) -> None: ...
    def exit(self) -> None: ...


class Core:
    def __init__(self, settings: Settings, ui: UI, *, voice: bool = True, tts: bool = True, show_camera: bool = False):
        self.settings = settings
        self.ui = ui
        self.use_voice = voice
        self.use_tts = tts
        self.show_camera = show_camera

        self.events: queue.Queue[tuple] = queue.Queue()
        self.thinking = threading.Event()  # đang sinh câu trả lời
        self.cancel = threading.Event()  # yêu cầu dừng câu trả lời hiện tại
        self.stopping = threading.Event()
        self.mic_on = threading.Event()
        self._state = ""

        self.agent = None
        self.kb = None
        self.reminders = None
        self.speaker = None
        self.listener = self.transcriber = None
        self.watcher = None

    # ---------- khởi động ----------

    def load(self) -> None:
        """Nạp model (mất ~10-20 giây). Báo tiến độ qua ui.status('loading', ...)."""
        from .llm import Sidekick
        from .rag import KnowledgeBase
        from .tools import Reminders, Toolbox

        s = self.settings
        self._set_status("loading", "Đang mở kho kiến thức...")
        self.kb = kb = KnowledgeBase(s)
        if kb.is_empty():
            self.ui.info("Kho kiến thức trống. Chạy 'uv run sidekick-ingest' để nạp thư mục knowledge/.")
        self.reminders = Reminders(s.reminders_file, on_due=lambda r: self.events.put(("reminder", r)))
        self.agent = Sidekick(s, kb, Toolbox(s, self.reminders, kb))

        if self.use_tts:
            self._set_status("loading", "Đang nạp giọng đọc...")
            from .tts import Speaker

            self.speaker = Speaker(s)

        if self.use_voice:
            self._set_status("loading", "Đang nạp nhận dạng giọng nói...")
            from .stt import MicListener, Transcriber

            self.listener = MicListener(s)
            self.transcriber = Transcriber(s)

        self._set_status("loading", "Đang nạp mô hình ngôn ngữ...")
        self.agent.warmup()

    def start(self) -> None:
        self.reminders.start(self.stopping)
        if self.use_voice:
            self.mic_on.set()
            self.ui.mic_changed(True)
            threading.Thread(target=self._voice_loop, daemon=True).start()
        if self.settings.gestures_enabled:
            self.set_camera(True)
        self._set_status("idle")

    # ---------- điều khiển từ giao diện (gọi từ bất kỳ luồng nào) ----------

    def submit_text(self, text: str) -> None:
        if text.strip():
            self.events.put(("say", text.strip(), False, None))

    def trigger_gesture(self, name: str) -> None:
        from .gestures import GESTURES

        if name in GESTURES:
            self._on_gesture(GESTURES[name])

    def stop_speaking(self) -> None:
        self._interrupt()

    def reset(self) -> None:
        self.events.put(("reset",))

    def request_exit(self) -> None:
        self.events.put(("exit",))

    def ingest_file(self, path) -> None:
        """Đưa một tài liệu (PDF, Word, TXT, MD) vào kho kiến thức để hỏi đáp. Chạy ở luồng nền."""
        from pathlib import Path

        def work():
            p = Path(path)
            self.ui.action("📄", f"Đang đọc {p.name}...")
            try:
                _, n = self.kb.ingest_file(p)
            except Exception as e:
                self.ui.error(f"Không đọc được {p.name}: {e}")
                return
            self.ui.action("📚", f"Đã đọc xong {p.name} ({n} đoạn). Giờ bạn hỏi về nội dung tài liệu này được rồi.")

        threading.Thread(target=work, daemon=True).start()

    def set_mic(self, on: bool) -> None:
        if not self.use_voice:
            return
        (self.mic_on.set if on else self.mic_on.clear)()
        self.ui.mic_changed(on)
        if not on and self._state == "listening":
            self._set_status("idle")

    def set_camera(self, on: bool) -> None:
        if on and not (self.watcher and self.watcher.running):
            from .gestures import GestureWatcher

            try:
                self.watcher = GestureWatcher(
                    self.settings,
                    self._on_gesture,
                    show_window=self.show_camera,
                    on_frame=self.ui.frame,
                    on_error=self._on_camera_error,
                )
            except FileNotFoundError as e:
                self.ui.error(str(e))
                self.ui.camera_changed(False)
                return
            self.watcher.start()
            self.ui.camera_changed(True)
        elif not on and self.watcher:
            self.watcher.stop()
            self.watcher = None
            self.ui.camera_changed(False)

    # ---------- trạng thái ----------

    def busy(self) -> bool:
        return self.thinking.is_set() or bool(self.speaker and self.speaker.busy)

    def _set_status(self, state: str, detail: str = "") -> None:
        if state != self._state or detail:
            self._state = state
            self.ui.status(state, detail)

    def _interrupt(self) -> None:
        self.cancel.set()
        if self.speaker:
            self.speaker.stop()

    def _on_camera_error(self, message: str) -> None:
        self.ui.error(message)
        self.ui.camera_changed(False)

    # ---------- nguồn sự kiện ----------

    def _on_gesture(self, gesture) -> None:
        # Gọi từ luồng camera hoặc giao diện: ngắt lời ngay, rồi để luồng xử lý làm tiếp.
        if self.busy():
            self._interrupt()
        self.events.put(("gesture", gesture))

    def _voice_loop(self) -> None:
        from .stt import SAMPLE_RATE, looks_unfinished

        while not self.stopping.is_set():
            # Không nghe khi đang nói để khỏi tự nghe lại chính mình; chờ thêm chút cho hết dư âm.
            if self.busy() or not self.mic_on.is_set():
                time.sleep(0.1)
                continue
            time.sleep(0.3)
            if self.busy() or not self.mic_on.is_set():
                continue
            self._set_status("listening")
            audio = self.listener.listen(
                should_abort=lambda: self.busy() or self.stopping.is_set() or not self.mic_on.is_set()
            )
            if audio is None:
                continue
            self._set_status("thinking", "Đang nghe lại câu bạn nói...")
            t0 = time.perf_counter()
            text = self.transcriber.transcribe(audio)
            # Câu dừng ở từ nối ("... là gì, rồi", "... và") -> bạn chỉ đang ngập ngừng: chờ nói tiếp rồi ghép lại.
            while text and looks_unfinished(text) and not self.busy():
                self._set_status("listening", "Mình đang nghe, bạn nói tiếp đi...")
                more = self.listener.listen(
                    should_abort=lambda: self.busy() or self.stopping.is_set() or not self.mic_on.is_set(),
                    start_timeout_s=self.settings.continue_window_s,
                )
                if more is None:
                    break
                self._set_status("thinking", "Đang nghe lại câu bạn nói...")
                gap = np.zeros(int(0.3 * SAMPLE_RATE), dtype=np.float32)
                audio = np.concatenate([audio, gap, more])
                text = self.transcriber.transcribe(audio)
            if text:
                self.events.put(("say", text, True, time.perf_counter() - t0))
            else:
                self._set_status("listening")

    # ---------- xử lý ----------

    def _wait_speech(self) -> None:
        while self.speaker and self.speaker.busy and not self.cancel.is_set():
            time.sleep(0.05)

    def _speak_line(self, text: str) -> None:
        self.ui.bot_line(text)
        if self.speaker:
            self.cancel.clear()
            self._set_status("speaking")
            self.speaker.say(text)
            self._wait_speech()
        self._set_status("idle")

    def _answer(self, prompt: str, follow_up: bool = False) -> None:
        self.thinking.set()
        self.cancel.clear()
        self._set_status("thinking")
        t0 = time.perf_counter()
        first = None
        self.ui.bot_start()
        try:
            from .tools import ToolResult

            gen = self.agent.ask(prompt, follow_up=follow_up)
            for sentence in gen:
                if self.cancel.is_set():
                    break
                if isinstance(sentence, ToolResult):  # Sidekick vừa dùng một công cụ
                    self.ui.action(sentence.icon, sentence.summary)
                    continue
                if first is None:
                    first = time.perf_counter() - t0
                    self._set_status("speaking" if self.speaker else "thinking")
                self.ui.bot_sentence(sentence)
                if self.speaker and not self.cancel.is_set():
                    self.speaker.say(sentence)
            gen.close()
        except Exception as e:
            self.ui.error(f"Lỗi khi hỏi mô hình ngôn ngữ: {e}. Kiểm tra Ollama đang chạy chưa.")
        finally:
            self.thinking.clear()
        self._wait_speech()
        self.ui.bot_end(self.agent.last_sources, first, self.cancel.is_set())
        self._set_status("idle")

    def _repeat(self) -> None:
        from .llm import pop_sentences

        if not self.agent.last_answer:
            self._speak_line("Mình chưa nói gì để nhắc lại cả.")
            return
        self.ui.bot_line(self.agent.last_answer)
        if self.speaker:
            self.cancel.clear()
            self._set_status("speaking")
            sentences, rest = pop_sentences(self.agent.last_answer + "\n")
            for sentence in [*sentences, rest]:
                if sentence.strip():
                    self.speaker.say(sentence)
            self._wait_speech()
        self._set_status("idle")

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
        self.ui.gesture(gesture.icon, gesture.label)
        if gesture.name == "stop":
            self._set_status("idle")
        elif gesture.name == "repeat":
            self._repeat()
        elif gesture.name == "understood":
            self._log_learned()
        elif gesture.name in FOLLOW_UPS:
            if not self.agent.last_topic:
                self._speak_line("Bạn hỏi mình một khái niệm trước, rồi dùng cử chỉ để hỏi thêm nhé.")
                return
            self._answer(FOLLOW_UPS[gesture.name], follow_up=True)

    def _handle_text(self, text: str, voice: bool, stt_seconds: float | None) -> bool:
        """Trả False nếu người dùng muốn thoát."""
        self.ui.user(text, voice, stt_seconds)
        normalized = text.lower().strip(" .!?")
        if normalized in EXIT_WORDS:
            return False
        if normalized in RESET_WORDS:
            self._reset()
            return True
        self._answer(text)
        return True

    def _reset(self) -> None:
        self.agent.reset()
        self.ui.info("Đã xóa lịch sử hội thoại. Bắt đầu chủ đề mới nhé!")

    def run(self) -> None:
        """Vòng xử lý sự kiện. Chặn cho tới khi thoát."""
        try:
            while True:
                try:
                    event = self.events.get(timeout=0.5)  # có timeout để Ctrl+C hoạt động trên Windows
                except queue.Empty:
                    continue
                kind = event[0]
                if kind == "exit":
                    break
                if kind == "say" and not self._handle_text(*event[1:]):
                    break
                if kind == "gesture":
                    self._handle_gesture(event[1])
                if kind == "reset":
                    self._reset()
                if kind == "reminder":
                    message = event[1]["message"]
                    self.ui.reminder(message)
                    self._speak_line(f"Nhắc bạn nè: {message}")
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()
            self.ui.exit()

    def shutdown(self) -> None:
        self.stopping.set()
        self._interrupt()
        if self.watcher:
            self.watcher.stop()
