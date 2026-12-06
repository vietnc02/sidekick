"""Phím tắt toàn hệ thống (Windows): dùng Sidekick mà không cần bấm vào cửa sổ.

Giữ phím (mặc định Ctrl phải) ở bất kỳ đâu để nói, thả ra để gửi; nhấn nhanh để mở ô chat gõ chữ.
Chỉ *đọc* phím qua low-level keyboard hook, không chặn hay đổi phím nào. Bấm phím đó kèm phím khác
(vd Ctrl+C bằng Ctrl phải) thì bỏ qua, coi như người dùng đang dùng tổ hợp phím bình thường.
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from collections.abc import Callable

KEYS = {
    "right_ctrl": 0xA3,
    "right_alt": 0xA5,
    "right_shift": 0xA1,
    "caps_lock": 0x14,
    "scroll_lock": 0x91,
    "pause": 0x13,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
}
KEY_LABELS = {
    "right_ctrl": "Ctrl phải",
    "right_alt": "Alt phải",
    "right_shift": "Shift phải",
    "caps_lock": "Caps Lock",
    "scroll_lock": "Scroll Lock",
    "pause": "Pause",
}

WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
WM_QUIT = 0x12


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


def key_label(name: str) -> str:
    return KEY_LABELS.get(name, name.upper())


class GlobalHotkey:
    """Giữ phím quá hold_s giây -> on_hold_start(); thả -> on_hold_end(); nhấn nhanh -> on_tap().
    Có phím khác chen vào lúc đang giữ -> on_cancel() (nếu đã bắt đầu nghe) và không làm gì thêm."""

    def __init__(
        self,
        key: str,
        on_hold_start: Callable[[], None],
        on_hold_end: Callable[[], None],
        on_tap: Callable[[], None],
        on_cancel: Callable[[], None],
        hold_s: float = 0.25,
    ) -> None:
        if key not in KEYS:
            raise ValueError(f"global_hotkey không hợp lệ '{key}', chọn một trong: {', '.join(KEYS)}")
        self.vk = KEYS[key]
        self.on_hold_start, self.on_hold_end = on_hold_start, on_hold_end
        self.on_tap, self.on_cancel = on_tap, on_cancel
        self.hold_s = hold_s
        self._down_at: float | None = None
        self._holding = False  # đã gọi on_hold_start
        self._spoiled = False  # có phím khác chen vào
        self._timer: threading.Timer | None = None
        self._thread_id = 0
        self._proc = HOOKPROC(self._hook)  # giữ tham chiếu, không thì bị thu gom rác
        self._thread = threading.Thread(target=self._run, name="hotkey", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    # Callback của hook phải trả về thật nhanh: việc nặng đẩy sang luồng khác.
    def _fire(self, fn: Callable[[], None]) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _start_hold(self) -> None:
        if self._down_at is not None and not self._spoiled and not self._holding:
            self._holding = True
            self.on_hold_start()

    def _hook(self, code, wparam, lparam):
        user32 = ctypes.windll.user32
        if code == 0:
            info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
            up = wparam in (WM_KEYUP, WM_SYSKEYUP)
            if info.vkCode == self.vk:
                if down and self._down_at is None:  # bỏ qua lặp phím khi giữ
                    self._down_at = time.monotonic()
                    self._spoiled = False
                    self._timer = threading.Timer(self.hold_s, self._start_hold)
                    self._timer.daemon = True
                    self._timer.start()
                elif up and self._down_at is not None:
                    if self._timer:
                        self._timer.cancel()
                    quick = time.monotonic() - self._down_at < self.hold_s
                    self._down_at = None
                    if self._holding:
                        self._holding = False
                        self._fire(self.on_hold_end)
                    elif quick and not self._spoiled:
                        self._fire(self.on_tap)
            elif down and self._down_at is not None and not self._spoiled:
                # Tổ hợp phím (Ctrl+C...): không phải gọi Sidekick.
                self._spoiled = True
                if self._timer:
                    self._timer.cancel()
                if self._holding:
                    self._holding = False
                    self._fire(self.on_cancel)
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _run(self) -> None:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        self._thread_id = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, None, 0)
        if not hook:
            print(f"[hotkey] không đăng ký được phím tắt (lỗi {ctypes.get_last_error()})")
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hook)


def bring_to_front(hwnd: int) -> None:
    """Đưa cửa sổ lên trước và nhận bàn phím, kể cả khi đang ở app khác.
    Windows chỉ cho app đang được dùng đổi cửa sổ trước; nhấn-nhả Alt ảo để được phép."""
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    VK_MENU, KEYEVENTF_KEYUP = 0x12, 0x2
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    user32.SetForegroundWindow(hwnd)
