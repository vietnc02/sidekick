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
}


def make_hand(fingers: set[str], thumb: str) -> list:
    pts = [WRIST, *THUMB[thumb]]
    for name in ("index", "middle", "ring", "pinky"):
        x, y = MCP[name]
        if name in fingers:  # duỗi thẳng lên
            pts += [(x, y), (x, y - 0.08), (x, y - 0.13), (x, y - 0.17)]
        else:  # gập: đầu ngón quay về gần gốc ngón
            pts += [(x, y), (x, y - 0.06), (x, y - 0.04), (x, y + 0.03)]
    return [SimpleNamespace(x=x, y=y, z=0.0) for x, y in pts]


@pytest.mark.parametrize(
    ("fingers", "thumb", "expected"),
    [
        ({"index"}, "in", "simpler"),
        ({"index", "middle"}, "in", "example"),
        ({"index", "middle", "ring"}, "in", "compare"),
        ({"index", "middle", "ring", "pinky"}, "out", "stop"),
        ({"pinky"}, "out", "repeat"),  # 🤙
        (set(), "up", "understood"),
        (set(), "in", None),  # nắm tay: tư thế nghỉ tự nhiên, không được tính là cử chỉ
        (set(), "out", None),  # ngón cái chìa ngang, không phải 👍
        ({"index", "pinky"}, "in", None),  # cử chỉ không định nghĩa
        ({"index", "middle", "ring", "pinky"}, "in", None),  # 4 ngón, ngón cái gập
    ],
)
def test_classify(fingers, thumb, expected):
    hand = make_hand(fingers, thumb)
    assert classify(hand, hand) == expected


def _shift(hand, dy=0.0, scale=1.0):
    return [SimpleNamespace(x=0.5 + (p.x - 0.5) * scale, y=0.8 + (p.y - 0.8) * scale + dy, z=0.0) for p in hand]


def test_is_deliberate_requires_raised_close_hand():
    from sidekick.gestures import is_deliberate

    hand = make_hand({"index", "middle"}, "in")
    assert is_deliberate(hand)  # tay giơ trước mặt, đủ gần
    assert not is_deliberate(_shift(hand, dy=0.25))  # tay thấp (đang gõ phím / để dưới bàn)
    assert not is_deliberate(_shift(hand, scale=0.45))  # tay xa camera, quá nhỏ
