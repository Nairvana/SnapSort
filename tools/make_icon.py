from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "packaging" / "SnapSort.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)
CANVAS = 1024
ACCENT = (53, 99, 233, 255)


def _scaled(value: float) -> float:
    return value / 64.0 * CANVAS


def build() -> Image.Image:
    image = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    margin = _scaled(1.5)
    draw.rounded_rectangle(
        (margin, margin, CANVAS - margin, CANVAS - margin),
        radius=_scaled(15),
        fill=ACCENT,
    )

    bars = (
        (_scaled(16), _scaled(18), _scaled(48), _scaled(24.5), 255),
        (_scaled(16), _scaled(29), _scaled(39), _scaled(35.5), 209),
        (_scaled(16), _scaled(40), _scaled(30), _scaled(46.5), 163),
    )
    for left, top, right, bottom, alpha in bars:
        draw.rounded_rectangle(
            (left, top, right, bottom),
            radius=_scaled(3.25),
            fill=(255, 255, 255, alpha),
        )
    return image


def main() -> int:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    image = build()
    image.save(OUTPUT, format="ICO", sizes=[(size, size) for size in SIZES])
    image.resize((256, 256), Image.Resampling.LANCZOS).save(
        OUTPUT.with_name("SnapSort.png")
    )
    print(f"icon written: {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
