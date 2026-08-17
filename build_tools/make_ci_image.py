"""Generate a deterministic test image for CI smoke tests.

    python build_tools/make_ci_image.py ci_test.png

Kept as a file rather than an inline ``python -c`` in the workflow: PowerShell
here-strings need their terminator at column zero, which YAML block indentation
makes impossible, and quoting a multi-line program across both pwsh and bash is
a reliable source of breakage.

The shapes are chosen so both processing modes have something real to do -- flat
colour regions for the vector tracer, hard edges for the upscaler.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw


def make(path: str | Path, size: tuple[int, int] = (200, 150)) -> Path:
    image = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse([10, 10, 90, 90], fill=(16, 185, 129))
    draw.rectangle([110, 20, 190, 80], fill=(10, 10, 10))
    draw.polygon([(40, 105), (80, 140), (10, 140)], fill=(220, 40, 40))
    path = Path(path)
    image.save(path)
    return path


def main() -> int:
    target = sys.argv[1] if len(sys.argv) > 1 else "ci_test.png"
    written = make(target)
    print(f"wrote {written} ({written.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
