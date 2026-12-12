"""Kiểm tra bộ phân loại cử chỉ bằng bàn tay giả lập (tọa độ ảnh, y hướng xuống, bàn tay dựng đứng)."""

from types import SimpleNamespace

import pytest

from sidekick.gestures import classify

WRIST = (0.5, 0.8)
MCP = {"index": (0.44, 0.6), "middle": (0.5, 0.6), "ring": (0.56, 0.6), "pinky": (0.62, 0.6)}
THUMB = {
    "out": [(0.42, 0.75), (0.37, 0.70), (0.33, 0.65), (0.29, 0.60)],  # duỗi sang ngang
    "in": [(0.42, 0.75), (0.40, 0.70), (0.42, 0.66), (0.48, 0.64)],  # gập vào lòng bàn tay
    "up": [(0.42, 0.75), (0.41, 0.62), (0.40, 0.52), (0.40, 0.44)],  # chỉ thẳng lên
    "pinch": [(0.42, 0.75), (0.38, 0.66), (0.39, 0.56), (0.41, 0.49)],  # đầu ngón chạm đầu ngón trỏ
}


def make_hand(fingers: set[str], thumb: str, bent_index: bool = False) -> list:
    pts = [WRIST, *THUMB[thumb]]
    for name in ("index", "middle", "ring", "pinky"):
        x, y = MCP[name]
        if name == "index" and bent_index:  # hơi cong khi chụm với ngón cái, nhưng vẫn chìa ra trước
            pts += [(x, y), (x, y - 0.07), (x - 0.02, y - 0.10), (x - 0.03, y - 0.11)]
        elif name in fingers:  # duỗi thẳng lên
            pts += [(x, y), (x, y - 0.08), (x, y - 0.13), (x, y - 0.17)]
        else:  # gập: đầu ngón quay về gần gốc ngón
            pts += [(x, y), (x, y - 0.06), (x, y - 0.04), (x, y + 0.03)]
    return [SimpleNamespace(x=x, y=y, z=0.0) for x, y in pts]


@pytest.mark.parametrize(
    ("fingers", "thumb", "expected"),
    [
        ({"index", "middle", "ring", "pinky"}, "out", "quit"),  # 🖐️ xòe cả bàn tay
        ({"index"}, "out", "pinch"),  # 🤏 ngón cái + ngón trỏ mở rộng
        (set(), "in", None),  # ✊ nắm tay: không còn là cử chỉ
        (set(), "up", None),  # 👍: không còn là cử chỉ
        ({"pinky"}, "out", None),  # 🤙: không còn là cử chỉ
        ({"index"}, "in", None),  # chỉ tay, ngón cái gập: không phải dáng chỉnh âm lượng
        ({"index", "middle"}, "out", None),  # ✌️ thêm ngón giữa: không phải 🤏
        ({"index", "middle", "ring", "pinky"}, "in", None),  # 4 ngón, ngón cái gập
    ],
)
def test_classify(fingers, thumb, expected):
    hand = make_hand(fingers, thumb)
    assert classify(hand, hand) == expected


def test_pinch_closed_and_open_both_count_as_volume_pose():
    from sidekick.gestures import pinch_ratio

    closed = make_hand(set(), "pinch", bent_index=True)
    opened = make_hand({"index"}, "out")
    assert classify(closed, closed) == "pinch" and classify(opened, opened) == "pinch"
    assert pinch_ratio(closed) < 0.4 < 1.0 < pinch_ratio(opened)  # theo cỡ lòng bàn tay


def test_pinch_tracker_steps():
    from sidekick.gestures import PINCH_MAX_STEPS, PINCH_STEP, PinchTracker

    tracker = PinchTracker()
    assert tracker.update(0.5) == 0  # bắt đầu: chưa đổi gì
    for _ in range(5):
        assert tracker.update(0.5 + PINCH_STEP * 0.4) == 0  # rung tay nhẹ: không đổi
    ups = sum(tracker.update(0.5 + PINCH_STEP * 3.2) for _ in range(12))
    assert ups == 3  # kéo ra thêm ~3 nấc -> tăng đúng 3 nấc dù giữ ở đó nhiều khung
    downs = sum(tracker.update(0.5 - PINCH_STEP * 0.2) for _ in range(12))
    assert downs == -3  # chụm lại -> giảm
    tracker.reset()
    assert tracker.update(1.2) == 0
    assert 0 < tracker.update(5.0) <= PINCH_MAX_STEPS  # vung tay quá nhanh: giới hạn số nấc mỗi khung


def _shift(hand, dy=0.0, scale=1.0):
    return [SimpleNamespace(x=0.5 + (p.x - 0.5) * scale, y=0.8 + (p.y - 0.8) * scale + dy, z=0.0) for p in hand]


def test_is_deliberate_requires_raised_close_hand():
    from sidekick.gestures import is_deliberate

    hand = make_hand({"index", "middle"}, "in")
    assert is_deliberate(hand)  # tay giơ trước mặt, đủ gần
    assert not is_deliberate(_shift(hand, dy=0.25))  # tay thấp (đang gõ phím / để dưới bàn)
    assert not is_deliberate(_shift(hand, scale=0.45))  # tay xa camera, quá nhỏ
