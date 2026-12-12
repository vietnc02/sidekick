"""Lõi của Sidekick, không phụ thuộc giao diện.

Giọng nói, bàn phím/ô chat và camera chạy ở các luồng riêng, cùng đẩy sự kiện vào một hàng đợi.
Một luồng xử lý lần lượt từng sự kiện. Cử chỉ (hoặc nút Dừng) có thể ngắt lời ngay lập tức.
Mọi thứ cần hiển thị đều báo qua đối tượng `ui` (xem lớp UI bên dưới).
"""

from __future__ import annotations

import queue
import threading
import time

import numpy as np

from .config import Settings

EXIT_WORDS = {"thoát", "tạm biệt", "exit", "quit", "bye"}
RESET_WORDS = {"làm mới", "reset", "chủ đề mới"}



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
    def clear(self) -> None: ...  # xóa các tin nhắn đang hiện (làm mới / chủ đề mới)
    def schedule_changed(self) -> None: ...  # lịch hẹn / lời nhắc vừa thêm, xóa hoặc chạy xong
    def error(self, text: str) -> None: ...
    def frame(self, image_bgr, candidate: str | None, progress: float) -> None: ...
    def mic_changed(self, on: bool) -> None: ...
    def camera_changed(self, on: bool) -> None: ...
    def exit(self) -> None: ...


class Core:
    def __init__(
        self,
        settings: Settings,
        ui: UI,
        *,
        voice: bool = True,
        tts: bool = True,
        show_camera: bool = False,
        push_to_talk: bool = False,
    ):
        self.settings = settings
        self.ui = ui
        self.use_voice = voice
        self.use_tts = tts
        self.show_camera = show_camera
        # push_to_talk: chỉ thu âm khi người dùng bấm nút mic / giữ phím; không thì luôn nghe.
        self.push_to_talk = push_to_talk
        self.listen_request = threading.Event()  # bấm mic / nhấn phím: bắt đầu nghe
        self.stop_request = threading.Event()  # bấm mic lần nữa / thả phím: gửi ngay
        self.listen_hold = False  # True khi đang giữ phím (không tự kết thúc khi im lặng)
        self.cancel_request = threading.Event()  # bỏ câu đang thu (vd người dùng đang bấm tổ hợp phím)
        self.listening = False

        self.events: queue.Queue[tuple] = queue.Queue()
        self.thinking = threading.Event()  # đang sinh câu trả lời
        self.cancel = threading.Event()  # yêu cầu dừng câu trả lời hiện tại
        self.stopping = threading.Event()
        self.mic_on = threading.Event()
        self._state = ""

        self.agent = None
        self.kb = None
        self.reminders = None
        self.toolbox = None
        self.speaker = None
        self.listener = self.transcriber = None
        self.watcher = None
        self._last_volume_pill: tuple[str, float] = ("", 0.0)  # (cử chỉ âm lượng gần nhất, lúc hiện dòng báo)

    # ---------- khởi động ----------

    def load(self) -> None:
        """Nạp model (mất ~10-20 giây). Báo tiến độ qua ui.status('loading', ...)."""
        from .llm import Sidekick
        from .rag import KnowledgeBase
        from .tools import Reminders, Toolbox

        s = self.settings
        self._set_status("loading", "Đang mở kho kiến thức...")
        self.kb = kb = KnowledgeBase(s)
        self.reminders = Reminders(s.reminders_file, on_due=lambda r: self.events.put(("reminder", r)),
                                   on_change=self.ui.schedule_changed)
        self.toolbox = Toolbox(s, self.reminders, kb, on_contacts_changed=self._refresh_vocabulary,
                               on_words_changed=self._on_words_learned,
                               on_notice=lambda icon, text, speech: self.events.put(("notice", icon, text, speech)),
                               # chưa đếm ngược gửi tin khi đang nói / đang nghe / đang nghe lại câu người dùng nói
                               hold_send=lambda: self.busy() or self.listening or self._state == "thinking")
        self.agent = Sidekick(s, kb, self.toolbox)
        # Nạp sẵn embedding model ở nền (lần đầu mất ~2.4 giây; không thì câu hỏi đầu tiên phải chờ).
        if not kb.is_empty():
            threading.Thread(target=kb.warmup, daemon=True).start()

        # Giọng đọc (CPU) nạp song song với nhận dạng giọng nói (GPU).
        speaker_error: list[BaseException] = []
        speaker_thread = None
        if self.use_tts:
            from .tts import Speaker

            def load_speaker():
                try:
                    self.speaker = Speaker(s)
                except BaseException as e:  # báo lại ở luồng chính
                    speaker_error.append(e)

            speaker_thread = threading.Thread(target=load_speaker, daemon=True)
            speaker_thread.start()

        if self.use_voice:
            self._set_status("loading", "Đang nạp nhận dạng giọng nói...")
            from .stt import MicListener, Transcriber

            self.listener = MicListener(s)
            self.transcriber = Transcriber(s)
            # Quét tên app trên máy ("Teams" thay vì "Tim") ở luồng nền: đỡ ~1.5 giây lúc khởi động.
            threading.Thread(target=self._refresh_vocabulary, daemon=True).start()

        # LLM nạp SAU Whisper: Ollama chia model GPU/CPU theo VRAM còn trống lúc nạp, nạp cùng lúc thì
        # Whisper có thể hết VRAM và rơi xuống CPU (chậm ~8 lần).
        self._set_status("loading", "Đang nạp mô hình ngôn ngữ...")
        self.agent.warmup()
        if speaker_thread is not None:
            speaker_thread.join()
            if speaker_error:
                raise speaker_error[0]

    def _refresh_vocabulary(self) -> None:
        """Mồi cho nhận dạng giọng nói tên app trên máy và tên trong danh bạ ("Minh Thư" thay vì "minh thu")."""
        if self.transcriber is None:
            return
        from .tools import vocabulary_hint

        from .tools import load_learned_words

        names = ", ".join(self.toolbox.contacts.names())
        # Từ bạn đã dạy (mới nhất trước): mồi cho Whisper viết đúng ngay từ đầu.
        learned = list(dict.fromkeys(w for _, w in reversed(load_learned_words(self.settings.learned_words_file))))[:12]
        self.transcriber.set_vocabulary(
            vocabulary_hint()
            + (f". Danh bạ: {names}" if names else "")
            + (f". Từ hay dùng: {', '.join(learned)}" if learned else "")
        )

    def _on_words_learned(self) -> None:
        if self.transcriber is not None:
            self.transcriber.reload_fixes()
        self._refresh_vocabulary()

    def start(self) -> None:
        self.reminders.start(self.stopping)
        if self.use_voice:
            self.mic_on.set()
            self.ui.mic_changed(True)
            loop = self._push_to_talk_loop if self.push_to_talk else self._voice_loop
            threading.Thread(target=loop, daemon=True).start()
        if self.settings.gestures_enabled:
            self.set_camera(True)
        self._set_status("idle")

    # ---------- điều khiển từ giao diện (gọi từ bất kỳ luồng nào) ----------

    def submit_text(self, text: str) -> None:
        if text.strip():
            self.events.put(("say", text.strip(), False, None))

    def trigger_gesture(self, name: str) -> None:
        """Nút trên giao diện (⏸ ▶ ⏹) hoặc cử chỉ giả lập."""
        from .gestures import BUTTONS, GESTURES

        if found := BUTTONS.get(name) or GESTURES.get(name):
            self._on_gesture(found)

    def stop_speaking(self) -> None:
        self._interrupt()
        if self.toolbox:
            self.toolbox.cancel_send()  # nút dừng cũng hủy tin nhắn đang chờ gửi

    def reset(self) -> None:
        if self.busy():
            self._interrupt()  # đang trả lời thì dừng ngay, không đợi nói xong mới làm mới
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
            self.ui.action("📚", f"Đã đọc xong {p.name} ({n} đoạn). Giờ hỏi gì mình cũng tra trong tài liệu này; "
                                 f"nói \"làm mới\" khi muốn chuyển sang chuyện khác.")

        threading.Thread(target=work, daemon=True).start()

    def mic_click(self) -> None:
        """Nút mic: chế độ bấm-để-nói thì bắt đầu nghe / gửi ngay; chế độ luôn nghe thì bật/tắt micro."""
        if not self.use_voice:
            return
        if not self.push_to_talk:
            self.set_mic(not self.mic_on.is_set())
        elif self.listening:
            self.stop_request.set()
        else:
            self.start_listening(hold=False)

    def start_listening(self, hold: bool) -> None:
        """Bắt đầu nghe một câu. hold=True: đang giữ phím, chỉ dừng khi gọi stop_listening()."""
        if not (self.use_voice and self.push_to_talk) or self.listening:
            return
        if self.busy():
            self._interrupt()  # đang nói thì dừng lại để nghe người dùng
        self.listen_hold = hold
        self.stop_request.clear()
        self.cancel_request.clear()
        self.listen_request.set()

    def stop_listening(self) -> None:
        self.stop_request.set()

    def cancel_listening(self) -> None:
        """Dừng nghe và bỏ luôn câu vừa thu, không gửi đi."""
        self.cancel_request.set()
        self.stop_request.set()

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
        """Cử chỉ (hoặc nút tương ứng) được xử lý NGAY, kể cả khi Sidekick đang bận nói."""
        if gesture.name in {"volume_up", "volume_down"}:
            from . import system

            step = max(2, int(self.settings.gesture_volume_step))
            system.volume_change(step if gesture.name == "volume_up" else -step)
            # Kéo ngón đổi nhiều nấc liên tục: chỉ hiện một dòng mỗi lúc, không làm đầy khung chat
            now = time.monotonic()
            if gesture.name != self._last_volume_pill[0] or now - self._last_volume_pill[1] > 2.0:
                self.ui.gesture(gesture.icon, gesture.label)
            self._last_volume_pill = (gesture.name, now)
            return
        self.ui.gesture(gesture.icon, gesture.label)
        if gesture.name == "pause":
            if self.speaker and (self.speaker.busy or self.thinking.is_set()):
                self.speaker.pause()
                self._set_status("paused")
        elif gesture.name == "resume":
            if self.speaker and self.speaker.paused:
                self.speaker.resume()
                self._set_status("speaking" if self.speaker.busy else "idle")
        elif gesture.name == "stop":
            self._interrupt()
            if self.toolbox:
                self.toolbox.cancel_send()
            self._set_status("idle")
        elif gesture.name == "quit":
            self._interrupt()
            self.events.put(("exit",))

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
            self._record_utterance(audio, text, SAMPLE_RATE)
            if text:
                self.events.put(("say", text, True, time.perf_counter() - t0))
            else:
                self._set_status("listening")

    def _push_to_talk_loop(self) -> None:
        """Chỉ thu âm khi người dùng bấm nút mic hoặc giữ phím; lúc khác micro không mở."""
        from .stt import SAMPLE_RATE, looks_unfinished

        while not self.stopping.is_set():
            if not self.listen_request.wait(0.2):
                continue
            self.listen_request.clear()
            hold = self.listen_hold
            self.listening = True
            self.ui.mic_changed(True)
            hint = "thả phím để gửi" if hold else "nói xong mình tự gửi"
            self._set_status("listening", f"Đang nghe... {hint}")
            try:
                audio = self.listener.listen(
                    should_abort=self.stopping.is_set,
                    should_stop=self.stop_request.is_set,
                    immediate=True,
                    end_on_silence=not hold,
                )
                stopped_by_user = self.stop_request.is_set()
            finally:
                self.listening = False
            if audio is None or self.cancel_request.is_set():
                self._set_status("idle")
                continue
            self._set_status("thinking", "Đang nghe lại câu bạn nói...")
            t0 = time.perf_counter()
            text = self.transcriber.transcribe(audio)
            # Tự kết thúc vì im lặng mà câu còn dở ("... và", "... rồi"): chờ nói tiếp. Bấm/thả phím thì gửi luôn.
            while text and not stopped_by_user and looks_unfinished(text):
                self._set_status("listening", "Mình đang nghe, bạn nói tiếp đi...")
                self.listening = True
                try:
                    more = self.listener.listen(
                        should_abort=self.stopping.is_set,
                        should_stop=self.stop_request.is_set,
                        start_timeout_s=self.settings.continue_window_s,
                    )
                    stopped_by_user = self.stop_request.is_set()
                finally:
                    self.listening = False
                if more is None:
                    break
                self._set_status("thinking", "Đang nghe lại câu bạn nói...")
                audio = np.concatenate([audio, np.zeros(int(0.3 * SAMPLE_RATE), dtype=np.float32), more])
                text = self.transcriber.transcribe(audio)
            self._record_utterance(audio, text, SAMPLE_RATE)
            if text:
                self.events.put(("say", text, True, time.perf_counter() - t0))
            else:
                self.ui.info("Mình chưa nghe rõ, bạn bấm 🎤 nói lại nhé.")
                self._set_status("idle")

    def _record_utterance(self, audio: np.ndarray, text: str, sample_rate: int) -> None:
        """Ghi lại chữ nghe được (vào log) và âm thanh (nếu bật save_utterances) để chẩn đoán khi nghe sai."""
        print(f"[nghe] {time.strftime('%H:%M:%S')} {len(audio) / sample_rate:.1f}s -> {text!r}")
        if not self.settings.save_utterances:
            return
        import wave

        folder = self.settings.recordings_dir
        folder.mkdir(parents=True, exist_ok=True)
        name = f"utt_{time.strftime('%Y%m%d_%H%M%S')}.wav"
        with wave.open(str(folder / name), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
        with (folder / "utterances.txt").open("a", encoding="utf-8") as f:
            f.write(f"{name} | {text}\n")
        for old in sorted(folder.glob("utt_*.wav"))[:-30]:  # chỉ giữ 30 câu gần nhất
            old.unlink(missing_ok=True)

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
                    print(f"[làm] {sentence.summary}")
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

    def _handle_text(self, text: str, voice: bool, stt_seconds: float | None) -> bool:
        """Trả False nếu người dùng muốn thoát."""
        if not voice:
            print(f"[nhắn] {time.strftime('%H:%M:%S')} {text!r}")
        self.ui.user(text, voice, stt_seconds)
        normalized = text.lower().strip(" .!?")
        if self.toolbox and self.toolbox.send_pending:
            from .tools import CANCEL_SEND_RE

            if CANCEL_SEND_RE.match(normalized) and self.toolbox.cancel_send():
                self._speak_line("Ừ, mình không gửi nữa.")
                return True
        if normalized in EXIT_WORDS:
            return False
        if normalized in RESET_WORDS:
            self._reset()
            return True
        self._answer(text)
        return True

    def _reset(self) -> None:
        self.agent.reset()
        self.ui.clear()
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
                if kind == "reset":
                    self._reset()
                if kind == "notice":  # kết quả việc chạy nền (vd đã gửi tin nhắn)
                    _, icon, text, speech = event
                    print(f"[làm] {text}")
                    self.ui.action(icon, text)
                    if speech:
                        self._speak_line(speech)
                if kind == "reminder":
                    item = event[1]
                    message = item["message"]
                    if item.get("action"):  # lệnh đã hẹn giờ: tự làm luôn
                        self.ui.reminder(f"Đến giờ hẹn: {message}")
                        result = self.toolbox.run_scheduled(item)
                        self.ui.action(result.icon, result.summary)
                        print(f"[hẹn] {item['action']} -> {result.summary}")
                        if result.announce and result.reply:
                            self._speak_line(result.reply)
                        continue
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
