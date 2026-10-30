"""Tray / window icons drawn at runtime (two connected peers on a colored tile)."""
from __future__ import annotations

from PIL import Image, ImageDraw

COLORS = {
    "idle": "#4A5866",
    "ok": "#2E9E5B",
    "pending": "#E09A00",
    "conflict": "#D64541",
    "offline": "#8A8F98",
    "connecting": "#3D7DCA",
    "ended": "#8A8F98",
}


def make(level: str = "idle", size: int = 64) -> Image.Image:
    scale = 4  # draw large, then downsample for smooth edges
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=s // 5, fill=COLORS.get(level, COLORS["idle"]))
    left, right = (s * 0.30, s * 0.66), (s * 0.70, s * 0.34)
    draw.line([left, right], fill="white", width=s // 11)
    r = s // 7
    for x, y in (left, right):
        draw.ellipse((x - r, y - r, x + r, y + r), fill="white")
    return img.resize((size, size), Image.LANCZOS)


def save_ico(path: str) -> None:
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    make("ok", 256).save(path, format="ICO", sizes=sizes)
