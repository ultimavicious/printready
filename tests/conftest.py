"""Shared fixtures.

Test images are generated rather than committed: they stay tiny, they are
deterministic, and each one is shaped to exercise a specific code path.
"""

from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from printready.tools import ghostscript_path, vtracer_available


@pytest.fixture(scope="session")
def photo() -> Image.Image:
    """Continuous-tone gradient with corner markers, for upscale mode.

    The markers make orientation errors obvious: red is top-left, blue is
    bottom-right.
    """
    image = Image.new("RGB", (64, 48))
    pixels = image.load()
    for y in range(48):
        for x in range(64):
            pixels[x, y] = (x * 4 % 256, y * 5 % 256, (x + y) * 3 % 256)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 11, 7], fill=(255, 0, 0))
    draw.rectangle([52, 40, 63, 47], fill=(0, 0, 255))
    return image


@pytest.fixture(scope="session")
def logo() -> Image.Image:
    """Flat-colour artwork with distinct regions, for vector mode."""
    image = Image.new("RGB", (120, 80), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse([8, 8, 56, 56], fill=(16, 185, 129))
    draw.rectangle([64, 16, 112, 48], fill=(10, 10, 10))
    draw.polygon([(24, 64), (48, 76), (8, 76)], fill=(220, 40, 40))
    return image


@pytest.fixture
def photo_file(tmp_path, photo):
    path = tmp_path / "photo.png"
    photo.save(path)
    return path


@pytest.fixture
def logo_file(tmp_path, logo):
    path = tmp_path / "logo.png"
    logo.save(path)
    return path


needs_ghostscript = pytest.mark.skipif(
    ghostscript_path() is None, reason="Ghostscript is not installed"
)

needs_vtracer = pytest.mark.skipif(
    not vtracer_available(), reason="vtracer is not installed"
)
