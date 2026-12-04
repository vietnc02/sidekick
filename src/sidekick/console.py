"""Chuẩn bị cửa sổ console cho gọn: tắt log kỹ thuật của thư viện, tắt QuickEdit, chỉ chạy một bản."""

from __future__ import annotations

import os
import socket
import sys
import warnings
from pathlib import Path

_lock_socket: socket.socket | None = None
_configured = False
LOCK_PORT = 47391  # cổng localhost dùng làm "khóa" chỉ cho chạy một Sidekick


def setup_console(log_file: Path | None = None) -> None:
    """Gọi đầu tiên, trước khi import mediapipe/cv2/lancedb.

    log_file: dùng cho app cửa sổ (không có console) - mọi output Python ghi vào file này.
    Đặt SIDEKICK_DEBUG=1 để xem lại toàn bộ log gốc khi cần gỡ lỗi.
    """
    global _configured
    if _configured:
        return
    _configured = True
    os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
    os.environ.setdefault("GLOG_minloglevel", "2")
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
    os.environ.setdefault("RUST_LOG", "error")

    if log_file is not None:
        _setup_windowless(log_file)
        return

    sys.stdout.reconfigure(encoding="utf-8")
    if os.environ.get("SIDEKICK_DEBUG"):
        return
    warnings.filterwarnings("ignore")

    # Thư viện C++ (MediaPipe/LiteRT, OpenCV) ghi log thẳng vào stderr của tiến trình.
    # Giữ một bản sao stderr cho Python (lỗi thật vẫn hiện), rồi trỏ stderr gốc vào NUL.
    try:
        python_stderr = os.dup(2)
        sys.stderr = open(python_stderr, "w", encoding="utf-8", buffering=1)
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 2)
        os.close(devnull)
    except OSError:
        pass

    if os.name == "nt":
        _disable_quick_edit()


def _setup_windowless(log_file: Path) -> None:
    """App cửa sổ (pythonw) không có console nên stdout/stderr ở tầng hệ điều hành không tồn tại.
    Thư viện C++ (MediaPipe) ghi log vào đó sẽ làm tiến trình chết im lặng. Trỏ chúng vào file thật."""
    import faulthandler

    log_file.parent.mkdir(parents=True, exist_ok=True)
    log = open(log_file, "a", encoding="utf-8", buffering=1)
    debug = bool(os.environ.get("SIDEKICK_DEBUG"))
    # Log gốc của thư viện C++: vào NUL (hoặc vào file log khi gỡ lỗi).
    native = log_file.with_name("native.log") if debug else Path(os.devnull)
    native_fd = os.open(native, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    for fd in (1, 2):
        os.dup2(native_fd, fd)
    os.close(native_fd)
    if os.name == "nt":
        import ctypes
        import msvcrt

        kernel32 = ctypes.windll.kernel32
        kernel32.SetStdHandle(-11, msvcrt.get_osfhandle(1))  # STD_OUTPUT_HANDLE
        kernel32.SetStdHandle(-12, msvcrt.get_osfhandle(2))  # STD_ERROR_HANDLE
    sys.stdout = sys.stderr = log
    faulthandler.enable(file=log)  # nếu có crash ở tầng C, vẫn ghi được dấu vết vào log
    if not debug:
        warnings.filterwarnings("ignore")


def _disable_quick_edit() -> None:
    """Trên Windows, bấm chuột vào console sẽ bật chế độ 'Select' và đóng băng chương trình. Tắt nó đi."""
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            ENABLE_QUICK_EDIT_MODE, ENABLE_EXTENDED_FLAGS = 0x0040, 0x0080
            kernel32.SetConsoleMode(handle, (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS)
    except Exception:
        pass


def gestures_cli() -> None:
    """Lệnh sidekick-gestures: dọn console trước rồi mới nạp MediaPipe/OpenCV."""
    setup_console()
    if not acquire_single_instance():
        print("Sidekick đang chạy ở một cửa sổ khác (đang giữ camera). Đóng cửa sổ đó trước.")
        return
    from .gestures import test_cli

    test_cli()


def acquire_single_instance() -> bool:
    """Trả False nếu đã có một Sidekick khác đang chạy (tránh hai bản tranh nhau camera/micro)."""
    global _lock_socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        s.close()
        return False
    _lock_socket = s  # giữ tham chiếu để khóa tồn tại đến khi thoát
    return True
