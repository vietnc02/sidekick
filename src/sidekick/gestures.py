"""Nhận diện cử chỉ ngón tay qua webcam bằng MediaPipe Hand Landmarker.

Đếm ngón bằng quy tắc hình học trên 21 điểm khớp tay, không cần train model.
Một cử chỉ chỉ được phát ra khi giữ ổn định đủ lâu, và không lặp lại liên tục.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import mediapipe as mp
from mediapipe.tasks import python as mpt
from mediapipe.tasks.python import vision

from .config import Settings

# Chỉ số điểm khớp của MediaPipe
WRIST = 0
THUMB_IP, THUMB_TIP = 3, 4
INDEX_MCP, INDEX_PIP, INDEX_TIP = 5, 6, 8
MIDDLE_MCP, MIDDLE_PIP, MIDDLE_TIP = 9, 10, 12
RING_PIP, RING_TIP = 14, 16
PINKY_MCP, PINKY_PIP, PINKY_TIP = 17, 18, 20

FINGERS = {  # tên -> (khớp giữa, đầu ngón)
    "index": (INDEX_PIP, INDEX_TIP),
    "middle": (MIDDLE_PIP, MIDDLE_TIP),
    "ring": (RING_PIP, RING_TIP),
    "pinky": (PINKY_PIP, PINKY_TIP),
}

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10),
    (10, 11), (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18),
    (18, 19), (19, 20), (0, 17),
]


GESTURE_FPS = 15  # số khung/giây đưa vào MediaPipe


@dataclass(frozen=True)
class Gesture:
    name: str
    icon: str
    label: str


GESTURES = {
    "pause": Gesture("pause", "🖐️", "Tạm dừng"),
    "resume": Gesture("resume", "👍", "Tiếp tục"),
    "stop": Gesture("stop", "✊", "Dừng hẳn"),
    "quit": Gesture("quit", "🤙", "Tắt app"),
}
# Tắt app phải giữ lâu hơn để không tắt nhầm.
HOLD_SECONDS = {"quit": 2.0}

# Chỉ nhận cử chỉ khi tay được GIƠ LÊN chủ động trước camera (không phải tay đang gõ phím, chống cằm...):
MIN_PALM = 0.12  # cổ tay -> gốc ngón giữa phải dài >= 12% chiều cao khung hình (tay đủ gần camera)
MAX_TOP = 0.6  # điểm cao nhất của bàn tay phải nằm trong 60% phía trên khung hình


def is_deliberate(image_lm) -> bool:
    a, b = image_lm[WRIST], image_lm[MIDDLE_MCP]
    palm = math.hypot((a.x - b.x) * 4 / 3, a.y - b.y)
    top = min(p.y for p in image_lm)
    return palm >= MIN_PALM and top <= MAX_TOP


def _dist(a, b) -> float:
    return math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))


def extended_fingers(world) -> dict[str, bool]:
    """Ngón duỗi khi đầu ngón xa cổ tay hơn hẳn khớp giữa (dùng tọa độ 3D thật, không phụ thuộc góc xoay)."""
    wrist = world[WRIST]
    state = {
        name: _dist(world[tip], wrist) > _dist(world[pip], wrist) * 1.15
        for name, (pip, tip) in FINGERS.items()
    }
    # Ngón cái: đầu ngón phải xa gốc ngón út và xa gốc ngón trỏ (không gập vào lòng bàn tay).
    palm = _dist(world[WRIST], world[MIDDLE_MCP])
    state["thumb"] = (
        _dist(world[THUMB_TIP], world[PINKY_MCP]) > _dist(world[THUMB_IP], world[PINKY_MCP]) * 1.1
        and _dist(world[THUMB_TIP], world[INDEX_MCP]) > palm * 0.55
    )
    return state


def classify(image_lm, world_lm) -> str | None:
    """Trả về tên cử chỉ hoặc None nếu không khớp cử chỉ nào."""
    f = extended_fingers(world_lm)
    fingers = [f["index"], f["middle"], f["ring"], f["pinky"]]
    count = sum(fingers)

    if count == 0:
        if f["thumb"]:
            # Ngón cái phải chỉ lên trên rõ ràng (trong ảnh, y nhỏ hơn là cao hơn).
            # Tọa độ ảnh chuẩn hóa theo 640x480 nên nhân x với 4/3 để đo khoảng cách đúng tỉ lệ.
            a, b = image_lm[WRIST], image_lm[MIDDLE_MCP]
            palm = math.hypot((a.x - b.x) * 4 / 3, a.y - b.y)
            if image_lm[INDEX_MCP].y - image_lm[THUMB_TIP].y > palm * 0.6:
                return "resume"  # 👍
            return None
        return "stop"  # ✊ nắm tay (chỉ tính khi giơ lên gần camera, xem is_deliberate)
    if fingers == [False, False, False, True] and f["thumb"]:
        return "quit"  # 🤙 ngón cái + ngón út
    if count == 4 and f["thumb"]:
        return "pause"  # 🖐️ xòe cả bàn tay
    return None


class GestureWatcher:
    """Đọc webcam ở luồng riêng, gọi on_gesture(Gesture) khi người dùng giữ một cử chỉ đủ lâu."""

    def __init__(
        self,
        settings: Settings,
        on_gesture: Callable[[Gesture], None],
        show_window: bool = False,
        on_frame: Callable | None = None,
        on_error: Callable[[str], None] | None = None,
    ):
        model = settings.mediapipe_dir / "hand_landmarker.task"
        if not model.exists():
            raise FileNotFoundError(f"Không thấy {model}. Chạy 'uv run sidekick-setup'.")
        self.model_path = str(model)
        self.camera_index = settings.camera_index
        self.hold_s = settings.gesture_hold_ms / 1000
        self.cooldown_s = settings.gesture_cooldown_ms / 1000
        self.on_gesture = on_gesture
        self.show_window = show_window
        # on_frame(frame_bgr_đã_vẽ_khung_xương, tên_cử_chỉ_đang_giữ, tiến_độ_0_1): cho giao diện xem trước
        self.on_frame = on_frame
        self.on_error = on_error
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.error: Exception | None = None

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _run(self) -> None:
        try:
            self._loop()
        except Exception as e:  # báo lỗi cho luồng chính thay vì chết im lặng
            self.error = e
            if self.on_error:
                self.on_error(str(e))
            else:
                print(f"\n[camera] Lỗi: {e}")

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def _loop(self) -> None:
        cap = self._open_camera()
        if cap is None:
            raise RuntimeError(
                f"Không mở được camera {self.camera_index}. Có thể camera đang bị ứng dụng khác dùng "
                "(Zalo, Teams, Meet trên trình duyệt...). Sidekick vẫn chạy bằng giọng nói; "
                "đóng ứng dụng kia rồi mở lại Sidekick để dùng cử chỉ."
            )

        options = vision.HandLandmarkerOptions(
            base_options=mpt.BaseOptions(model_asset_path=self.model_path),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=1,
            min_hand_detection_confidence=0.6,
            min_hand_presence_confidence=0.6,
            min_tracking_confidence=0.5,
        )
        candidate: str | None = None
        since = 0.0
        last_fired: dict[str, float] = {}
        fired_current = False

        last_ts = -1
        frame_no = 0
        # Cử chỉ phải giữ ~0.8 giây mới tính, nên 15 khung/giây là đủ; webcam thường cho 30. Vẫn đọc mọi khung
        # (để không bị dồn hình cũ) nhưng chỉ đưa vào MediaPipe ~15 khung/giây: đỡ một nửa CPU (~10 ms/khung).
        min_gap = 1.0 / GESTURE_FPS
        next_at = 0.0
        with vision.HandLandmarker.create_from_options(options) as landmarker:
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    time.sleep(0.05)
                    continue
                if time.monotonic() < next_at and not self.show_window:
                    continue
                next_at = time.monotonic() + min_gap - 0.015  # dung sai nửa khung: khung tới sớm vài ms vẫn nhận
                frame_no += 1
                frame = cv2.flip(frame, 1)  # soi gương cho tự nhiên
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                # MediaPipe yêu cầu timestamp tăng ngặt; hai khung hình có thể rơi vào cùng một mili-giây.
                last_ts = max(int(time.monotonic() * 1000), last_ts + 1)
                result = landmarker.detect_for_video(image, last_ts)

                name = None
                if result.hand_landmarks:
                    hand = result.hand_landmarks[0]
                    if is_deliberate(hand):
                        name = classify(hand, result.hand_world_landmarks[0])

                now = time.monotonic()
                if name != candidate:
                    candidate, since, fired_current = name, now, False
                elif (
                    name
                    and not fired_current
                    and now - since >= HOLD_SECONDS.get(name, self.hold_s)
                    and now - last_fired.get(name, 0) >= self.cooldown_s
                ):
                    fired_current = True  # phải đổi/hạ tay rồi giơ lại mới phát tiếp
                    last_fired[name] = now
                    self.on_gesture(GESTURES[name])

                if self.on_frame and frame_no % 3 == 0:  # ~5 khung/giây là đủ để xem trước (đỡ tốn CPU)
                    preview = frame.copy()
                    self._draw(preview, result, None, 0, label=False)
                    progress = min((now - since) / HOLD_SECONDS.get(candidate, self.hold_s), 1.0) if candidate else 0.0
                    self.on_frame(preview, candidate, progress)

                if self.show_window:
                    self._draw(frame, result, candidate, now - since)
                    cv2.imshow("Sidekick - camera (Esc de an)", frame)
                    if cv2.waitKey(1) & 0xFF == 27:
                        self.show_window = False
                        cv2.destroyAllWindows()

        cap.release()
        if self.show_window:
            cv2.destroyAllWindows()

    def _open_camera(self, attempts: int = 3):
        """Thử DirectShow rồi Media Foundation, mỗi lần cách nhau 1 giây (camera có thể vừa được nhả)."""
        for attempt in range(attempts):
            for backend in (cv2.CAP_DSHOW, cv2.CAP_MSMF):
                cap = cv2.VideoCapture(self.camera_index, backend)
                if cap.isOpened():
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                    if cap.read()[0]:
                        return cap
                cap.release()
            if attempt < attempts - 1 and not self._stop.wait(1.0):
                continue
        return None

    def _draw(self, frame, result, candidate: str | None, held: float, label: bool = True) -> None:
        h, w = frame.shape[:2]
        if result.hand_landmarks:
            pts = [(int(p.x * w), int(p.y * h)) for p in result.hand_landmarks[0]]
            for a, b in HAND_CONNECTIONS:
                cv2.line(frame, pts[a], pts[b], (0, 200, 0), 2)
            for p in pts:
                cv2.circle(frame, p, 4, (0, 0, 255), -1)
        if not label:
            return
        # OpenCV không vẽ được tiếng Việt có dấu/emoji, nên hiển thị tên tiếng Anh.
        text = f"{candidate} {min(held / self.hold_s, 1):.0%}" if candidate else "no gesture"
        cv2.putText(frame, text, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 3)
        cv2.putText(frame, text, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 120, 255), 2)


def test_cli() -> None:
    """Chế độ thử cử chỉ: mở cửa sổ camera, in ra cử chỉ nhận được."""
    from .config import load_settings
    from .console import setup_console

    setup_console()
    settings = load_settings()
    print("Giơ tay trước camera. Cử chỉ:")
    for g in GESTURES.values():
        print(f"  {g.icon}  {g.name:<11} {g.label}")
    print("Nhấn Ctrl+C để thoát.\n")
    watcher = GestureWatcher(settings, lambda g: print(f"{g.icon}  {g.label}"), show_window=True)
    watcher.start()
    try:
        while watcher._thread.is_alive():
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    watcher.stop()
