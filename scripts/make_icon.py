"""Vẽ icon robot Sidekick (assets/sidekick.png + .ico), cùng hình với robot trong cửa sổ chat.

Chạy: uv run python scripts/make_icon.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
S = 16  # vẽ ở khung 64x64 phóng 16 lần (1024px) rồi thu nhỏ cho mịn
SIZE = 64 * S


def box(x, y, w, h):
    return [x * S, y * S, (x + w) * S, (y + h) * S]


def main() -> None:
    # Nền tròn chuyển màu tím -> xanh
    grad = Image.new("RGB", (SIZE, SIZE))
    top, mid, bottom = (0x8A, 0x5C, 0xFF), (0x4F, 0x6B, 0xFF), (0x1A, 0xA0, 0xFF)
    px = grad.load()
    for y in range(SIZE):
        for x in range(SIZE):
            t = (x * 0.5 + y) / (SIZE * 1.5)
            a, b, k = (top, mid, t / 0.55) if t < 0.55 else (mid, bottom, (t - 0.55) / 0.45)
            px[x, y] = tuple(round(a[i] + (b[i] - a[i]) * k) for i in range(3))
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, SIZE - 1, SIZE - 1], fill=255)
    img.paste(grad, (0, 0), mask)

    robot = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(robot)
    white, cyan, navy = (255, 255, 255, 255), (0x5E, 0xF2, 0xFF, 255), (0x1D, 0x25, 0x50, 255)
    d.line([32 * S, 9 * S, 32 * S, 16 * S], fill=white, width=int(2.6 * S))  # ăng-ten
    d.ellipse(box(32 - 3.6, 8 - 3.6, 7.2, 7.2), fill=cyan)
    d.rounded_rectangle(box(9.5, 25, 6, 12), radius=2.5 * S, fill=(0xDF, 0xE6, 0xFF, 255))  # tai
    d.rounded_rectangle(box(48.5, 25, 6, 12), radius=2.5 * S, fill=(0xDF, 0xE6, 0xFF, 255))
    d.rounded_rectangle(box(14, 15, 36, 32), radius=11 * S, fill=white)  # đầu
    d.rounded_rectangle(box(18.5, 21, 27, 16), radius=7.5 * S, fill=navy)  # màn hình mặt
    d.ellipse(box(26.5 - 3.2, 29 - 3.8, 6.4, 7.6), fill=cyan)  # mắt
    d.ellipse(box(37.5 - 3.2, 29 - 3.8, 6.4, 7.6), fill=cyan)
    d.rounded_rectangle(box(27, 40.5, 10, 2.6), radius=1.3 * S, fill=(0x6A, 0x5C, 0xFF, 255))  # miệng
    d.rounded_rectangle(box(21, 49, 22, 16), radius=7 * S, fill=(255, 255, 255, 235))  # thân
    d.ellipse(box(32 - 2.6, 56 - 2.6, 5.2, 5.2), fill=cyan)
    clipped = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    clipped.paste(robot, (0, 0), Image.composite(robot.getchannel("A"), mask, mask))
    img = Image.alpha_composite(img, clipped)

    out = ROOT / "assets"
    img.resize((512, 512), Image.LANCZOS).save(out / "sidekick.png")
    img.resize((256, 256), Image.LANCZOS).save(
        out / "sidekick.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    )
    print("->", out / "sidekick.png", "+", out / "sidekick.ico")


if __name__ == "__main__":
    main()
