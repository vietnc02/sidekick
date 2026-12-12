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
WINDOW_STATE = PROJECT_ROOT / "data" / "window.json"  # vị trí cửa sổ người dùng kéo tới, để lần sau mở lại đúng chỗ
LOG_FILE = PROJECT_ROOT / "data" / "sidekick.log"
# Trùng với AppUserModelID gắn trên shortcut (scripts/create-shortcuts.ps1) để taskbar gộp đúng icon.
APP_ID = "vietnc02.Sidekick"
OLLAMA_URL = "http://127.0.0.1:11434/api/version"


class WebUI(UI):
    def __init__(self) -> None:
        self.window = None
        self.always_on_top = False
        self.dock_on_start = True  # False khi mở lại ở vị trí người dùng đã kéo tới
        self.hwnds: list[int] = []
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
                if not self.always_on_top:
                    self.window.on_top = True
                    time.sleep(0.5)
                    self.window.on_top = False
            except Exception:
                pass

    def error(self, text):
        print(f"[error] {text}")
        self._js("error", text)

    def clear(self):
        self._js("clear")

    def schedule_changed(self):
        threading.Thread(target=self._js, args=("scheduleChanged",), daemon=True).start()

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

    def __init__(self, ui: WebUI, push_to_talk: bool, hotkey: str = "") -> None:
        self._ui = ui
        self._core: Core | None = None
        self._push_to_talk = push_to_talk
        self._hotkey = hotkey  # tên phím tắt toàn hệ thống để hiện gợi ý, "" = không có

    def ready(self):
        self._ui.page_ready.set()
        return {"push_to_talk": self._push_to_talk, "hotkey": self._hotkey}

    # ---------- bảng Danh bạ ----------
    def _contacts(self) -> list[dict]:
        if not self._core or not self._core.toolbox:
            return []
        book = self._core.toolbox.contacts
        return [{"name": n, "url": book.items[n]} for n in book.names()]

    def contacts_list(self):
        return self._contacts()

    # ---------- bảng Lịch hẹn ----------
    def schedule_list(self):
        """Việc đã lên lịch và lời nhắc đang chờ, sớm nhất trước."""
        if not self._core or not self._core.reminders:
            return []
        return [{"id": r["id"], "message": r["message"], "due": r["due"], "action": bool(r.get("action")),
                 "repeat": r.get("repeat", "")}
                for r in self._core.reminders.pending()]

    def schedule_delete(self, item_id):
        if self._core and self._core.reminders:
            removed = self._core.reminders.cancel_id(item_id)
            if removed:
                self._ui.action("🗑️", f"Đã hủy: {removed['message']}")
        return self.schedule_list()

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

    def drop_files(self, paths: list[str]) -> None:
        """Kéo-thả file vào cửa sổ: như bấm 📎 rồi chọn các file đó."""
        if not paths:
            self._ui.error("Không lấy được đường dẫn file vừa thả. Bạn bấm nút 📎 để chọn file nhé.")
            return
        if not self._core:
            self._ui.error("Sidekick còn đang khởi động, đợi chút rồi thả file lại nhé.")
            return
        for p in paths:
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


def _enable_file_drop(ui: WebUI, api: Api) -> None:
    """Nhận file kéo-thả vào cửa sổ. pywebview chỉ cho biết đường dẫn thật (pywebviewFullPath) khi bắt sự kiện
    drop ở phía Python; chặn hành vi mặc định để trình duyệt không mở file ra thay cho trang chat."""
    from webview.dom import DOMEventHandler

    def on_drag(_event):
        pass

    def on_drop(event):
        files = (event.get("dataTransfer") or {}).get("files") or []
        api.drop_files([f["pywebviewFullPath"] for f in files if f.get("pywebviewFullPath")])

    events = ui.window.dom.document.events
    events.dragenter += DOMEventHandler(on_drag, True, True)
    events.dragover += DOMEventHandler(on_drag, True, True, debounce=500)
    events.drop += DOMEventHandler(on_drop, True, True)


def _background(ui: WebUI, api: Api, settings) -> None:
    try:
        ui.page_ready.wait(15)
        try:
            _enable_file_drop(ui, api)
        except Exception as e:  # không có kéo-thả thì vẫn dùng được nút 📎
            print(f"[app] không bật được kéo-thả file: {e}")
        if os.name == "nt":
            windows = _find_windows()
            ui.hwnds = windows
            _set_window_icon(windows)
            if settings.window_bottom_right and ui.dock_on_start:
                # Đợi trang tải xong: trước đó WinForms còn tự xếp lại vị trí cửa sổ.
                ui.page_ready.wait(15)
                _dock_bottom_right(windows, settings.always_on_top)
        if not ensure_ollama(ui):
            return
        core = Core(settings, ui, voice=True, tts=True, push_to_talk=settings.voice_mode == "push")
        core.load()
        api._core = core
        core.start()
        _start_hotkey(ui, core, settings)
        if demo := os.environ.get("SIDEKICK_DEMO"):  # dùng khi phát triển: tự gửi sẵn câu hỏi
            for line in demo.split("|"):
                core.submit_text(line)
        core.run()
    except Exception as e:
        traceback.print_exc()
        ui.error(f"Không khởi động được: {e}")


def _start_hotkey(ui: WebUI, core: Core, settings) -> None:
    """Phím tắt dùng được cả khi đang ở app khác: giữ để nói, nhấn nhanh để mở ô chat."""
    if os.name != "nt" or not settings.global_hotkey or not core.push_to_talk:
        return
    from .hotkey import GlobalHotkey, bring_to_front, key_label

    label = key_label(settings.global_hotkey)

    def tap():
        for hwnd in ui.hwnds:
            bring_to_front(hwnd)
        ui._js("focusInput")

    try:
        GlobalHotkey(
            settings.global_hotkey,
            on_hold_start=lambda: core.start_listening(hold=True),
            on_hold_end=core.stop_listening,
            on_tap=tap,
            on_cancel=core.cancel_listening,
        ).start()
    except Exception as e:
        ui.error(f"Không bật được phím tắt {label}: {e}")


def _find_windows(timeout: float = 10) -> list[int]:
    """Các cửa sổ chính (đang hiện) của tiến trình này, chờ tối đa timeout giây."""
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
            time.sleep(0.05)
    return found


def _set_window_icon(windows: list[int]) -> None:
    """Đặt icon Sidekick cho cửa sổ (thanh tiêu đề, Alt+Tab, taskbar)."""
    if not ICON_ICO.exists():
        return
    import ctypes

    user32 = ctypes.windll.user32
    IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON = 1, 0x10, 0x80
    big = user32.LoadImageW(None, str(ICON_ICO), IMAGE_ICON, 256, 256, LR_LOADFROMFILE)
    small = user32.LoadImageW(None, str(ICON_ICO), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
    for hwnd in windows:
        user32.SendMessageW(hwnd, WM_SETICON, 1, big)
        user32.SendMessageW(hwnd, WM_SETICON, 0, small)


def _dock_bottom_right(windows: list[int], on_top: bool, margin: int = 12) -> None:
    """Đưa cửa sổ xuống góc phải dưới màn hình chính, ngay trên thanh taskbar."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    work = wintypes.RECT()  # vùng màn hình trừ taskbar
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)  # SPI_GETWORKAREA
    HWND_TOPMOST, SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = -1, 0x1, 0x4, 0x10
    for hwnd in windows:
        outer = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(outer))
        # Windows 10 có viền trong suốt quanh cửa sổ: lấy khung nhìn thấy để canh lề cho đều.
        visible = wintypes.RECT()
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(
            hwnd, 9, ctypes.byref(visible), ctypes.sizeof(visible)  # DWMWA_EXTENDED_FRAME_BOUNDS
        ):
            visible = outer
        pad_left, pad_top = visible.left - outer.left, visible.top - outer.top
        x = work.right - margin - (visible.right - visible.left) - pad_left
        y = work.bottom - margin - (visible.bottom - visible.top) - pad_top
        # Màn hình thấp hơn cửa sổ: giữ thanh tiêu đề trong màn hình để còn kéo được.
        y = max(y, work.top - pad_top)
        flags = SWP_NOSIZE | SWP_NOACTIVATE | (0 if on_top else SWP_NOZORDER)
        user32.SetWindowPos(hwnd, HWND_TOPMOST if on_top else 0, x, y, 0, 0, flags)


def _load_window_pos() -> tuple[int, int] | None:
    """Vị trí đã lưu (pixel logic), bỏ qua nếu nằm ngoài các màn hình hiện có (vd đã rút màn hình phụ)."""
    try:
        data = json.loads(WINDOW_STATE.read_text(encoding="utf-8"))
        x, y = int(data["x"]), int(data["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    import ctypes

    user32 = ctypes.windll.user32
    try:
        scale = user32.GetDpiForSystem() / 96
    except AttributeError:
        scale = 1.0
    # Toàn bộ vùng các màn hình: SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN
    left, top = user32.GetSystemMetrics(76) / scale, user32.GetSystemMetrics(77) / scale
    right, bottom = left + user32.GetSystemMetrics(78) / scale, top + user32.GetSystemMetrics(79) / scale
    if left - 50 <= x <= right - 120 and top - 10 <= y <= bottom - 60:  # còn thấy được thanh tiêu đề
        return x, y
    return None


def _remember_position(window) -> None:
    """Lưu vị trí mỗi khi người dùng kéo cửa sổ (gộp lại, ghi sau khi thả tay 0,6 giây)."""
    timer: list[threading.Timer | None] = [None]

    def save(x, y):
        try:
            WINDOW_STATE.parent.mkdir(parents=True, exist_ok=True)
            WINDOW_STATE.write_text(json.dumps({"x": x, "y": y}), encoding="utf-8")
        except OSError:
            pass

    def on_moved(x, y):
        if x <= -10000 or y <= -10000:  # thu nhỏ xuống taskbar: Windows dời cửa sổ ra (-32000, -32000)
            return
        if timer[0]:
            timer[0].cancel()
        timer[0] = threading.Timer(0.6, save, (x, y))
        timer[0].daemon = True
        timer[0].start()

    window.events.moved += on_moved


def _bottom_right_start(width: int, height: int, margin: int = 12) -> tuple[int, int]:
    """Vị trí mở cửa sổ (pixel logic như pywebview dùng) gần góc phải dưới, trước khi canh chính xác."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    work = wintypes.RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)
    try:
        scale = user32.GetDpiForSystem() / 96  # cùng hệ tọa độ với SystemParametersInfo
    except AttributeError:
        scale = 1.0
    border = 7  # viền trong suốt của Windows 10 quanh cửa sổ
    x = int(work.right / scale) - width - margin + border
    y = int(work.bottom / scale) - height - margin + border
    return max(x, 0), max(y, 0)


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
    push = settings.voice_mode == "push"
    hotkey = ""
    if os.name == "nt" and push and settings.global_hotkey:
        from .hotkey import key_label

        hotkey = key_label(settings.global_hotkey)
    api = Api(ui, push_to_talk=push, hotkey=hotkey)
    html = UI_HTML.read_text(encoding="utf-8")
    ui.always_on_top = settings.always_on_top
    x = y = None
    if os.name == "nt" and settings.window_bottom_right:
        saved = _load_window_pos()
        ui.dock_on_start = saved is None
        x, y = saved or _bottom_right_start(settings.window_width, settings.window_height)
    ui.window = webview.create_window(
        "Sidekick",
        html=html,
        js_api=api,
        width=settings.window_width,
        height=settings.window_height,
        x=x,
        y=y,
        min_size=(300, 420),
        on_top=settings.always_on_top,
    )
    if os.name == "nt" and settings.window_bottom_right:
        _remember_position(ui.window)
    webview.start(_background, (ui, api, settings), icon=str(ICON_ICO))

    # Cửa sổ đã đóng: dừng micro/camera/giọng đọc rồi thoát hẳn (các luồng nền là daemon).
    if api._core:
        api._core.shutdown()
    os._exit(0)


if __name__ == "__main__":
    main()
