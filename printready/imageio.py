"""Loading, validating and normalising input images.

Pillow will happily open a 2 GB image and let the process die trying. This
module puts guardrails in front of it and normalises the pixel format into
something the EPS writer can actually embed.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageFile, UnidentifiedImageError

from .errors import ImageTooLargeError, UnsupportedFormatError

# Large-format source files are legitimately huge; Pillow's default 89 MP bomb
# guard is far too tight for this use case. We raise it and enforce our own
# limit with a message that explains itself.
Image.MAX_IMAGE_PIXELS = None

# Print-shop source files are frequently truncated by FTP transfers. Salvaging
# what we can beats refusing the job outright.
ImageFile.LOAD_TRUNCATED_IMAGES = True

SUPPORTED_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".tif",
    ".tiff",
    ".bmp",
    ".gif",
}

#: Refuse inputs above this many pixels -- decoding alone would need several GB.
MAX_INPUT_PIXELS = 500_000_000


def is_supported(path: str | Path) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_SUFFIXES


def iter_images(folder: str | Path, recursive: bool = False) -> list[Path]:
    """All supported image files in ``folder``, sorted for stable batch order."""
    folder = Path(folder)
    if not folder.is_dir():
        raise UnsupportedFormatError(
            f"{folder} is not a folder.",
            "Batch mode needs a folder of images.",
        )
    pattern = "**/*" if recursive else "*"
    found = [
        p
        for p in folder.glob(pattern)
        if p.is_file() and is_supported(p) and not p.name.startswith(".")
    ]
    return sorted(found)


def load_image(path: str | Path) -> Image.Image:
    """Open and normalise an image for processing.

    Flattens alpha onto white (printers have no alpha channel), converts exotic
    modes to RGB, and applies EXIF orientation so portrait phone photos are not
    exported sideways.
    """
    path = Path(path)
    if not path.exists():
        raise UnsupportedFormatError(
            f"File not found: {path}",
            "Check the path and try again.",
        )
    if not path.is_file():
        raise UnsupportedFormatError(
            f"{path} is not a file.",
            "Select an image file, or use batch mode for a folder.",
        )
    if not is_supported(path):
        raise UnsupportedFormatError(
            f"{path.suffix or 'This file'} is not a supported image format.",
            "PrintReady reads PNG, JPG, WEBP, TIFF, BMP and GIF. "
            "If your file is a PDF, AI or PSD, export it as PNG or TIFF first.",
        )

    try:
        image = Image.open(path)
        image.load()
    except UnidentifiedImageError as exc:
        raise UnsupportedFormatError(
            f"{path.name} could not be read as an image.",
            "The file may be corrupt, or its extension may not match its "
            "actual format. Try opening and re-saving it.",
        ) from exc
    except (OSError, ValueError) as exc:
        raise UnsupportedFormatError(
            f"{path.name} could not be read: {exc}",
            "The file may be corrupt or truncated. Try re-downloading or "
            "re-exporting it.",
        ) from exc

    width, height = image.size
    if width * height > MAX_INPUT_PIXELS:
        raise ImageTooLargeError(
            f"{path.name} is {width:,} x {height:,} px "
            f"({width * height / 1e6:,.0f} megapixels), above PrintReady's "
            f"{MAX_INPUT_PIXELS / 1e6:,.0f} MP input limit.",
            "An image this large almost certainly does not need upscaling. "
            "Use it directly, or downsample it before importing.",
        )

    image = _apply_exif_orientation(image)
    return normalise_mode(image)


def _apply_exif_orientation(image: Image.Image) -> Image.Image:
    try:
        from PIL import ImageOps

        return ImageOps.exif_transpose(image) or image
    except Exception:
        # Orientation is a nicety; a broken EXIF block must not fail the job.
        return image


def normalise_mode(image: Image.Image) -> Image.Image:
    """Coerce to a mode the EPS writer supports: ``L``, ``RGB`` or ``CMYK``."""
    mode = image.mode

    if mode in ("RGB", "CMYK", "L"):
        return image

    if mode in ("RGBA", "LA", "PA") or (mode == "P" and "transparency" in image.info):
        return flatten_alpha(image)

    if mode == "P":
        return image.convert("RGB")

    if mode == "1":
        return image.convert("L")

    if mode in ("I", "I;16", "I;16B", "I;16L", "F"):
        # High-bit-depth scans: rescale to 8-bit rather than letting Pillow clip.
        import numpy as np

        array = np.asarray(image).astype("float64")
        low, high = float(array.min()), float(array.max())
        if high > low:
            array = (array - low) / (high - low)
        else:
            array = np.zeros_like(array)
        return Image.fromarray((array * 255).round().astype("uint8"), mode="L")

    return image.convert("RGB")


def flatten_alpha(
    image: Image.Image, background: tuple[int, int, int] = (255, 255, 255)
) -> Image.Image:
    """Composite transparency onto a solid colour. Printers have no alpha."""
    rgba = image.convert("RGBA")
    canvas = Image.new("RGB", rgba.size, background)
    canvas.paste(rgba, mask=rgba.split()[-1])
    return canvas


def thumbnail(image: Image.Image, max_side: int = 1400) -> Image.Image:
    """A display-sized copy for previews. Never mutates the original."""
    copy = image.copy()
    copy.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return copy
