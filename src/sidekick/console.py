"""Chuẩn bị cửa sổ console cho gọn: tắt log kỹ thuật của thư viện, tắt QuickEdit, chỉ chạy một bản."""

from __future__ import annotations

import os
import socket
import sys
import warnings

_lock_socket: socket.socket | None = None
_configured = False
LOCK_PORT = 47391  # cổng localhost dùng làm "khóa" chỉ cho chạy một Sidekick


def setup_console() -> None:
    """Gọi đầu tiên, trước khi import mediapipe/cv2/lancedb.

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
