"""Ứng dụng cửa sổ chat kiểu Messenger (lệnh `sidekick-app`, không có cửa sổ console).

Giao diện là HTML/CSS (ui/index.html) hiển thị bằng WebView2 qua pywebview.
Lõi (core.Core) chạy ở luồng nền và báo sự kiện cho WebUI, WebUI đẩy sang JavaScript.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
import time
import traceback
import urllib.request
from pathlib import Path

from .config import PROJECT_ROOT
from .console import acquire_single_instance, setup_console
from .core import Core, UI

UI_HTML = Path(__file__).parent / "ui" / "index.html"
ICON_ICO = PROJECT_ROOT / "assets" / "sidekick.ico"
ICON_PNG = PROJECT_ROOT / "assets" / "sidekick.png"
LOG_FILE = PROJECT_ROOT / "data" / "sidekick.log"
# Trùng với AppUserModelID gắn trên shortcut (scripts/create-shortcuts.ps1) để taskbar gộp đúng icon.
APP_ID = "vietnc02.Sidekick"
OLLAMA_URL = "http://127.0.0.1:11434/api/version"


class WebUI(UI):
    def __init__(self) -> None:
        self.window = None
        self.page_ready = threading.Event()
        self._frame_lock = threading.Lock()

    def _js(self, fn: str, *args) -> None:
        if not self.page_ready.wait(30) or self.window is None:
            return
        params = ", ".join(json.dumps(a, ensure_ascii=False) for a in args)
        try:
            self.window.run_js(f"ui.{fn}({params})")
        except Exception:
            pass  # cửa sổ đang đóng

    def status(self, state, detail=""):
        self._js("status", state, detail)

    def user(self, text, voice, stt_seconds):
        self._js("user", text, voice, stt_seconds)

    def bot_start(self):
        self._js("botStart")

    def bot_sentence(self, text):
        self._js("botSentence", text)

    def bot_end(self, sources, first_seconds, cancelled):
        self._js("botEnd", sources, first_seconds, cancelled)

    def bot_line(self, text):
        self._js("botLine", text)

    def gesture(self, icon, label):
        self._js("gesture", icon, label)

    def info(self, text):
        self._js("info", text)

    def action(self, icon, text):
        self._js("action", icon, text)

    def reminder(self, text):
        # Kéo cửa sổ lên trước và kêu "ting" để không bỏ lỡ lời nhắc.
        self._js("reminder", text)
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass
        if self.window is not None:
            try:
                self.window.restore()
                self.window.on_top = True
                time.sleep(0.5)
                self.window.on_top = False
            except Exception:
                pass

    def error(self, text):
        print(f"[error] {text}")
        self._js("error", text)

    def mic_changed(self, on):
        self._js("mic", on)

    def camera_changed(self, on):
        self._js("camera", on)

    def frame(self, image_bgr, candidate, progress):
        # Bỏ khung nếu khung trước chưa gửi xong, để camera không bị chậm theo giao diện.
        if not self._frame_lock.acquire(blocking=False):
            return
        try:
            import cv2

            small = cv2.resize(image_bgr, (176, 132))
            ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 60])
            if ok:
                data = "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()
                self._js("frame", data, candidate, progress)
        finally:
            self._frame_lock.release()

    def exit(self):
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:
                pass


class Api:
    """Các hàm JavaScript gọi được qua window.pywebview.api.* (thuộc tính bắt đầu bằng _ bị ẩn)."""

    def __init__(self, ui: WebUI, push_to_talk: bool) -> None:
        self._ui = ui
        self._core: Core | None = None
        self._push_to_talk = push_to_talk

    def ready(self):
        self._ui.page_ready.set()
        return {"push_to_talk": self._push_to_talk}

    # ---------- bảng Danh bạ ----------
    def _contacts(self) -> list[dict]:
        if not self._core or not self._core.toolbox:
            return []
        book = self._core.toolbox.contacts
        return [{"name": n, "url": book.items[n]} for n in book.names()]

    def contacts_list(self):
        return self._contacts()

    def contact_add(self, name, url):
        from .tools import CHAT_URL_RE

        if not self._core or not self._core.toolbox:
            return {"ok": False, "message": "Sidekick chưa khởi động xong, thử lại sau vài giây.", "contacts": []}
        name, url = (name or "").strip(), (url or "").strip()
        if not name:
            return {"ok": False, "message": "Bạn nhập tên người đó trước nhé.", "contacts": self._contacts()}
        if not url:
            return {"ok": False, "message": "Bạn dán link cuộc trò chuyện vào ô Link nhé.", "contacts": self._contacts()}
        if not url.startswith(("http", "tel:", "zalo:", "msteams:")) and CHAT_URL_RE.search(url):
            url = "https://" + url
        result = self._core.toolbox.run("save_contact", {"name": name, "url": url})
        if result.ok:
            self._ui.action(result.icon, result.summary)
        message = result.summary if result.ok else "Link chưa đúng: hãy copy link trên thanh địa chỉ khi đang mở cuộc trò chuyện."
        return {"ok": result.ok, "message": message, "contacts": self._contacts()}

    def contact_delete(self, name):
        if self._core and self._core.toolbox:
            self._core.toolbox.run("delete_contact", {"name": name})
        return self._contacts()

    def contact_open(self, name):
        if self._core and self._core.toolbox:
            result = self._core.toolbox.run("open_chat", {"name": name})
            self._ui.action(result.icon, result.summary)

    def clipboard_chat_link(self):
        """Nếu bạn vừa copy một link chat (Messenger, Zalo...) thì điền sẵn vào ô Link."""
        from .tools import CHAT_URL_RE, read_clipboard

        m = CHAT_URL_RE.search(read_clipboard())
        if not m:
            return ""
        url = m.group(0)
        return url if url.startswith("http") else "https://" + url

    def mic_click(self):
        if self._core:
            self._core.mic_click()

    def ptt_press(self):
        """Giữ phím G: bắt đầu nghe, không tự dừng khi im lặng."""
        if self._core:
            self._core.start_listening(hold=True)

    def ptt_release(self):
        if self._core:
            self._core.stop_listening()

    def send(self, text):
        if self._core:
            self._core.submit_text(text)

    def gesture(self, name):
        if self._core:
            self._core.trigger_gesture(name)

    def stop(self):
        if self._core:
            self._core.stop_speaking()

    def reset(self):
        if self._core:
            self._core.reset()

    def set_mic(self, on):
        if self._core:
            self._core.set_mic(bool(on))

    def set_camera(self, on):
        if self._core:
            threading.Thread(target=self._core.set_camera, args=(bool(on),), daemon=True).start()

    def attach(self):
        """Mở hộp thoại chọn tài liệu (PDF, Word, TXT, MD) để đưa vào kho kiến thức."""
        if not self._core or self._ui.window is None:
            return
        import webview

        paths = self._ui.window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=True,
            file_types=("Tài liệu (*.pdf;*.docx;*.txt;*.md)", "Tất cả (*.*)"),
        )
        for p in paths or []:
            self._core.ingest_file(p)


def ensure_ollama(ui: WebUI) -> bool:
    def alive() -> bool:
        try:
            urllib.request.urlopen(OLLAMA_URL, timeout=2)
            return True
        except Exception:
            return False

    if alive():
        return True
    ui.status("loading", "Đang bật Ollama...")
    try:
        subprocess.Popen(
            ["ollama", "serve"],
            cwd=str(Path.home()),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        ui.error("Không tìm thấy Ollama. Cài Ollama từ https://ollama.com rồi mở lại Sidekick.")
        return False
    for _ in range(30):
        time.sleep(0.5)
        if alive():
            return True
    ui.error("Ollama không khởi động được. Thử mở app Ollama thủ công rồi mở lại Sidekick.")
    return False


def _background(ui: WebUI, api: Api, settings) -> None:
    try:
        _set_window_icon()
        if not ensure_ollama(ui):
            return
        core = Core(settings, ui, voice=True, tts=True, push_to_talk=settings.voice_mode == "push")
        core.load()
        api._core = core
        core.start()
        if demo := os.environ.get("SIDEKICK_DEMO"):  # dùng khi phát triển: tự gửi sẵn câu hỏi
            for line in demo.split("|"):
                core.submit_text(line)
        core.run()
    except Exception as e:
        traceback.print_exc()
        ui.error(f"Không khởi động được: {e}")


def _set_window_icon(timeout: float = 10) -> None:
    """Đặt icon Sidekick cho cửa sổ (thanh tiêu đề, Alt+Tab, taskbar)."""
    if os.name != "nt" or not ICON_ICO.exists():
        return
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    pid = os.getpid()
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    deadline = time.monotonic() + timeout
    while not found and time.monotonic() < deadline:
        user32.EnumWindows(enum, 0)
        if not found:
            time.sleep(0.2)
    IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON = 1, 0x10, 0x80
    big = user32.LoadImageW(None, str(ICON_ICO), IMAGE_ICON, 256, 256, LR_LOADFROMFILE)
    small = user32.LoadImageW(None, str(ICON_ICO), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
    for hwnd in found:
        user32.SendMessageW(hwnd, WM_SETICON, 1, big)
        user32.SendMessageW(hwnd, WM_SETICON, 0, small)


def _message_box(text: str) -> None:
    if os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, "Sidekick", 0x40)


def main() -> None:
    setup_console(log_file=LOG_FILE)
    print(f"=== Sidekick khởi động {time.strftime('%Y-%m-%d %H:%M:%S')} ===")
    if not acquire_single_instance():
        _message_box("Sidekick đang chạy rồi. Hãy tìm cửa sổ Sidekick trên taskbar.")
        return
    if os.name == "nt":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)

    import webview

    from .config import load_settings

    settings = load_settings()
    ui = WebUI()
    api = Api(ui, push_to_talk=settings.voice_mode == "push")
    icon_url = "data:image/png;base64," + base64.b64encode(ICON_PNG.read_bytes()).decode()
    html = UI_HTML.read_text(encoding="utf-8").replace("{{ICON}}", icon_url)
    ui.window = webview.create_window(
        "Sidekick", html=html, js_api=api, width=440, height=760, min_size=(360, 520)
    )
    webview.start(_background, (ui, api, settings), icon=str(ICON_ICO))

    # Cửa sổ đã đóng: dừng micro/camera/giọng đọc rồi thoát hẳn (các luồng nền là daemon).
    if api._core:
        api._core.shutdown()
    os._exit(0)


if __name__ == "__main__":
    main()
