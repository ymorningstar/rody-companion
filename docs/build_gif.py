"""Compile docs/frames/*.png into docs/demo.gif (Pillow, <= 4 MB)."""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
FRAMES = ROOT / "docs" / "frames"
OUT = ROOT / "docs" / "demo.gif"
WIDTH = 960
DURATION_MS = 620


def main() -> None:
    paths = sorted(FRAMES.glob("frame-*.png"))
    if not paths:
        raise SystemExit("no frames captured; run app/scripts/capture_demo.mjs first")
    images = []
    for path in paths:
        frame = Image.open(path).convert("RGB")
        height = round(frame.height * WIDTH / frame.width)
        images.append(frame.resize((WIDTH, height), Image.LANCZOS).quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))
    images[0].save(
        OUT,
        save_all=True,
        append_images=images[1:],
        duration=DURATION_MS,
        loop=0,
        optimize=True,
        disposal=2,
    )
    size = OUT.stat().st_size
    print(f"wrote {OUT.relative_to(ROOT)} · {len(images)} frames · {size / 1024:.0f} KB")
    if size > 4 * 1024 * 1024:
        raise SystemExit("demo.gif exceeds the 4 MB budget")


if __name__ == "__main__":
    main()
