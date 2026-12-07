"""Điều khiển máy Windows: phím media, âm lượng, chụp màn hình, khóa máy, hẹn giờ tắt máy, clipboard."""

from __future__ import annotations

import ctypes
import subprocess
import time
from datetime import datetime
from pathlib import Path

# Mã phím ảo của Windows
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
VK_MEDIA_NEXT, VK_MEDIA_PREV, VK_MEDIA_STOP, VK_MEDIA_PLAY_PAUSE = 0xB0, 0xB1, 0xB2, 0xB3
VK_CONTROL, VK_V, VK_RETURN = 0x11, 0x56, 0x0D
KEYEVENTF_KEYUP = 0x2
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _user32():
    return ctypes.windll.user32


def press(vk: int, times: int = 1, delay: float = 0.01) -> None:
    for _ in range(times):
        _user32().keybd_event(vk, 0, 0, 0)
        _user32().keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(delay)


def hotkey(*vks: int) -> None:
    for vk in vks:
        _user32().keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        _user32().keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


# ---------- nhạc / video (như bấm phím media trên bàn phím: YouTube, Spotify... đều nhận) ----------

def media(action: str) -> None:
    press({"play_pause": VK_MEDIA_PLAY_PAUSE, "next": VK_MEDIA_NEXT, "prev": VK_MEDIA_PREV,
           "stop": VK_MEDIA_STOP}[action])


# ---------- âm lượng (mỗi lần bấm phím âm lượng = 2%) ----------

def volume_change(percent: int) -> None:
    steps = max(1, round(abs(percent) / 2))
    press(VK_VOLUME_UP if percent > 0 else VK_VOLUME_DOWN, steps)


def volume_set(percent: int) -> None:
    percent = max(0, min(100, percent))
    press(VK_VOLUME_DOWN, 50)  # về 0 trước
    if percent:
        press(VK_VOLUME_UP, round(percent / 2))


def volume_mute_toggle() -> None:
    press(VK_VOLUME_MUTE)


# ---------- màn hình / máy ----------

def screenshot() -> Path:
    from PIL import ImageGrab

    folder = Path.home() / "Pictures" / "Screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Sidekick {datetime.now():%Y-%m-%d %H-%M-%S}.png"
    ImageGrab.grab(all_screens=True).save(path)
    return path


def lock() -> None:
    _user32().LockWorkStation()


def schedule_power(action: str, seconds: int) -> None:
    """action: 'shutdown' | 'restart'. Windows tự hiện thông báo; hủy bằng cancel_power()."""
    flag = "/s" if action == "shutdown" else "/r"
    subprocess.run(["shutdown", flag, "/t", str(max(0, seconds))], creationflags=NO_WINDOW, check=True)


def cancel_power() -> bool:
    r = subprocess.run(["shutdown", "/a"], creationflags=NO_WINDOW, capture_output=True)
    return r.returncode == 0


# ---------- clipboard ----------

def write_clipboard(text: str) -> None:
    CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
    kernel32, user32 = ctypes.windll.kernel32, _user32()
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    data = text.encode("utf-16-le") + b"\x00\x00"
    for _ in range(10):  # clipboard có thể đang bị app khác giữ
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("không mở được clipboard")
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        ptr = kernel32.GlobalLock(handle)
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(handle)
        user32.SetClipboardData(CF_UNICODETEXT, handle)
    finally:
        user32.CloseClipboard()


def paste() -> None:
    hotkey(VK_CONTROL, VK_V)


def press_enter() -> None:
    press(VK_RETURN)

