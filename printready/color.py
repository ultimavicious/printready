"""Colour space handling for print output.

Most print shops want CMYK. Converting RGB to CMYK *correctly* requires an ICC
profile describing the press and stock -- there is no such thing as a single
right answer. PrintReady therefore offers two honest options rather than one
dishonest one:

* **Profile conversion** (recommended): supply a CMYK ICC profile, typically the
  one your print shop hands you. Uses Little CMS via Pillow's ImageCms.
* **Naive conversion**: the textbook ``C = 1 - R`` formula with grey component
  replacement. Fast, profile-free, and *not* colour managed -- fine for
  proofing, not for colour-critical work. PrintReady says so out loud.

The safest default remains RGB: a competent RIP will do a better job converting
with the press's own profile than we can guess at here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image

from .errors import ConversionError

ColorMode = Literal["rgb", "cmyk", "gray"]

__all__ = ["convert_color", "naive_cmyk", "profile_cmyk", "CMYK_WARNING"]

CMYK_WARNING = (
    "Naive CMYK conversion is not colour managed. Colours will shift, and rich "
    "blacks will not be generated correctly. For colour-critical work, ask your "
    "print shop for their ICC profile and supply it with --cmyk-profile, or "
    "export in RGB and let their RIP handle the separation."
)


def naive_cmyk(image: Image.Image, black_generation: float = 1.0) -> Image.Image:
    """Profile-free RGB -> CMYK with grey component replacement.

    Args:
        image: An RGB (or convertible) image.
        black_generation: 0.0 emits no black plate at all (heavy ink coverage);
            1.0 pulls the maximum possible grey out of CMY into K, which is what
            presses actually want.
    """
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0

    cmy = 1.0 - rgb
    key = cmy.min(axis=2)
    key = key * float(np.clip(black_generation, 0.0, 1.0))

    # Avoid dividing by zero where the pixel is pure black.
    denominator = np.clip(1.0 - key, 1e-6, None)
    cmy = (cmy - key[..., None]) / denominator[..., None]

    stacked = np.concatenate([cmy, key[..., None]], axis=2)
    stacked = np.clip(stacked, 0.0, 1.0)
    return Image.fromarray((stacked * 255.0).round().astype(np.uint8), mode="CMYK")


def profile_cmyk(
    image: Image.Image,
    profile_path: str | Path,
    *,
    intent: str = "perceptual",
    source_profile: str | Path | None = None,
) -> Image.Image:
    """Colour-managed RGB -> CMYK through an ICC profile."""
    try:
        from PIL import ImageCms
    except ImportError as exc:  # pragma: no cover - Pillow always ships this
        raise ConversionError(
            "Pillow was built without ImageCms support, so ICC profile "
            "conversion is unavailable.",
            "Reinstall Pillow, or use naive CMYK conversion instead.",
        ) from exc

    profile_path = Path(profile_path)
    if not profile_path.is_file():
        raise ConversionError(
            f"CMYK profile not found: {profile_path}",
            "Point --cmyk-profile at a .icc or .icm file. Your print shop can "
            "supply theirs; common generic choices are 'US Web Coated (SWOP)' "
            "or 'Coated FOGRA39'.",
        )

    intents = {
        "perceptual": ImageCms.Intent.PERCEPTUAL,
        "relative": ImageCms.Intent.RELATIVE_COLORIMETRIC,
        "saturation": ImageCms.Intent.SATURATION,
        "absolute": ImageCms.Intent.ABSOLUTE_COLORIMETRIC,
    }
    if intent not in intents:
        raise ConversionError(
            f"Unknown rendering intent {intent!r}.",
            f"Use one of: {', '.join(intents)}.",
        )

    try:
        if source_profile:
            source = ImageCms.getOpenProfile(str(source_profile))
        else:
            embedded = image.info.get("icc_profile")
            if embedded:
                import io

                source = ImageCms.getOpenProfile(io.BytesIO(embedded))
            else:
                source = ImageCms.createProfile("sRGB")

        destination = ImageCms.getOpenProfile(str(profile_path))
        transform = ImageCms.buildTransform(
            source,
            destination,
            image.mode if image.mode in ("RGB", "L") else "RGB",
            "CMYK",
            renderingIntent=intents[intent],
        )
        prepared = image if image.mode in ("RGB", "L") else image.convert("RGB")
        return ImageCms.applyTransform(prepared, transform)
    except ConversionError:
        raise
    except Exception as exc:
        raise ConversionError(
            f"ICC conversion failed: {exc}",
            f"Check that {profile_path.name} is a valid CMYK output profile. "
            "Monitor and camera profiles (RGB) will not work here.",
        ) from exc


def convert_color(
    image: Image.Image,
    mode: ColorMode,
    *,
    cmyk_profile: str | Path | None = None,
    intent: str = "perceptual",
    black_generation: float = 1.0,
) -> tuple[Image.Image, str | None]:
    """Convert ``image`` to the requested output colour space.

    Returns the converted image and an optional warning string the caller should
    surface to the user.
    """
    if mode == "rgb":
        return (image if image.mode == "RGB" else image.convert("RGB")), None

    if mode == "gray":
        return (image if image.mode == "L" else image.convert("L")), None

    if mode != "cmyk":
        raise ConversionError(
            f"Unknown colour mode {mode!r}.", "Use 'rgb', 'cmyk' or 'gray'."
        )

    if image.mode == "CMYK":
        return image, None

    if cmyk_profile:
        return profile_cmyk(image, cmyk_profile, intent=intent), None

    return naive_cmyk(image, black_generation=black_generation), CMYK_WARNING
