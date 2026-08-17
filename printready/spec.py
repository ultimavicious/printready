"""Print specification: physical size + DPI -> required pixel dimensions.

This is the arithmetic the whole app hangs off, so it lives on its own and is
covered directly by tests. PostScript's native unit is the *point* (1/72 inch),
which is why EPS bounding boxes are computed here rather than in the writer.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Literal

from .errors import SpecError

Unit = Literal["in", "cm", "mm"]

_TO_INCHES = {"in": 1.0, "cm": 1.0 / 2.54, "mm": 1.0 / 25.4}

POINTS_PER_INCH = 72.0

#: Upper bound on output pixels, as a guard against jobs that would exhaust
#: memory rather than as a statement about what resolution is sensible.
#:
#: 1.2 gigapixels is ~3.6 GB as RGB, which a 16 GB machine handles. The value
#: is deliberately generous because print shops legitimately work at 300 DPI:
#: a 10 ft x 4 ft banner at 300 DPI is 518 MP, and a lower cap would refuse
#: ordinary professional work.
#:
#: Override with the ``PRINTREADY_MAX_PIXELS`` environment variable (in
#: megapixels) or ``--max-pixels`` on the CLI when you have the RAM for it.
DEFAULT_MAX_OUTPUT_PIXELS = 1_200_000_000


def _configured_max_pixels() -> int:
    raw = os.environ.get("PRINTREADY_MAX_PIXELS")
    if raw:
        try:
            megapixels = float(raw)
            if megapixels > 0:
                return int(megapixels * 1_000_000)
        except ValueError:
            pass
    return DEFAULT_MAX_OUTPUT_PIXELS


#: Resolved at import so tests and callers can read it, but the environment
#: variable is re-checked on each validation so it can be set at runtime.
MAX_OUTPUT_PIXELS = _configured_max_pixels()


@dataclass(frozen=True)
class PrintSpec:
    """A target physical print size at a target resolution.

    Attributes:
        width: Physical width in ``unit``.
        height: Physical height in ``unit``.
        dpi: Target dots per inch of the finished piece.
        unit: One of ``in``, ``cm``, ``mm``.
    """

    width: float
    height: float
    dpi: float = 150.0
    unit: Unit = "in"

    def __post_init__(self) -> None:
        if self.unit not in _TO_INCHES:
            raise SpecError(
                f"Unknown unit {self.unit!r}.",
                "Use one of: in, cm, mm.",
            )
        for name, value in (("width", self.width), ("height", self.height)):
            if not math.isfinite(value) or value <= 0:
                raise SpecError(
                    f"Print {name} must be a positive number (got {value}).",
                    "Enter the finished physical size of the piece, e.g. 96 x 48 inches.",
                )
        if not math.isfinite(self.dpi) or self.dpi <= 0:
            raise SpecError(
                f"DPI must be a positive number (got {self.dpi}).",
                "Typical values: 150 for banners viewed at distance, "
                "300 for signage viewed up close.",
            )

    # -- physical size ----------------------------------------------------

    @property
    def width_in(self) -> float:
        return self.width * _TO_INCHES[self.unit]

    @property
    def height_in(self) -> float:
        return self.height * _TO_INCHES[self.unit]

    @property
    def width_pt(self) -> float:
        """Width in PostScript points."""
        return self.width_in * POINTS_PER_INCH

    @property
    def height_pt(self) -> float:
        """Height in PostScript points."""
        return self.height_in * POINTS_PER_INCH

    # -- pixel requirements -----------------------------------------------

    @property
    def target_px(self) -> tuple[int, int]:
        """Pixel dimensions needed to hit ``dpi`` at the requested size.

        Rounded *up* -- a print shop would rather have a hair more data than a
        hair less.
        """
        return (
            max(1, math.ceil(self.width_in * self.dpi)),
            max(1, math.ceil(self.height_in * self.dpi)),
        )

    @property
    def target_pixel_count(self) -> int:
        w, h = self.target_px
        return w * h

    @property
    def aspect(self) -> float:
        return self.width_in / self.height_in

    def validate_output_size(self, limit: int | None = None) -> None:
        """Raise if the requested output is too big to produce responsibly.

        Args:
            limit: Maximum output pixels. Defaults to ``PRINTREADY_MAX_PIXELS``
                (in megapixels) or :data:`DEFAULT_MAX_OUTPUT_PIXELS`.
        """
        limit = limit if limit is not None else _configured_max_pixels()
        if self.target_pixel_count > limit:
            w, h = self.target_px
            gigabytes = self.target_pixel_count * 3 / 1e9
            # Suggest a DPI that would actually fit, so the user is not left
            # guessing how far to come down.
            fitting_dpi = self.dpi * math.sqrt(limit / self.target_pixel_count)
            raise SpecError(
                f"Requested output is {w:,} x {h:,} px "
                f"({self.target_pixel_count / 1e6:,.0f} megapixels, about "
                f"{gigabytes:.1f} GB of uncompressed pixel data), above the current "
                f"limit of {limit / 1e6:,.0f} MP.",
                f"Either lower the DPI to about {fitting_dpi:.0f}, or raise the "
                "limit if this machine has the memory for it:\n"
                f"    --max-pixels {self.target_pixel_count / 1e6:.0f}\n"
                f"    (or set PRINTREADY_MAX_PIXELS="
                f"{self.target_pixel_count / 1e6:.0f})\n\n"
                "As a guide, a piece viewed from 10 ft only resolves about 30 DPI "
                "to the eye, so very large work rarely needs the full 300.",
            )

    # -- planning ---------------------------------------------------------

    def scale_needed(self, source_px: tuple[int, int]) -> float:
        """Linear scale factor required to bring ``source_px`` up to target.

        Returns the larger of the two axis ratios, so the upscaled image covers
        the target in both dimensions. Values <= 1.0 mean the source already has
        enough pixels.
        """
        sw, sh = source_px
        if sw <= 0 or sh <= 0:
            raise SpecError(
                "Source image has zero width or height.",
                "The file may be corrupt. Try re-exporting it.",
            )
        tw, th = self.target_px
        return max(tw / sw, th / sh)

    def effective_dpi(self, source_px: tuple[int, int]) -> float:
        """DPI you would actually get printing ``source_px`` at this size."""
        sw, sh = source_px
        return min(sw / self.width_in, sh / self.height_in)

    def describe(self) -> str:
        w, h = self.target_px
        return (
            f"{self.width:g} x {self.height:g} {self.unit} @ {self.dpi:g} DPI "
            f"= {w:,} x {h:,} px"
        )
