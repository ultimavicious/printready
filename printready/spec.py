"""Print specification: physical size + DPI -> required pixel dimensions.

This is the arithmetic the whole app hangs off, so it lives on its own and is
covered directly by tests. PostScript's native unit is the *point* (1/72 inch),
which is why EPS bounding boxes are computed here rather than in the writer.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from .errors import SpecError

Unit = Literal["in", "cm", "mm"]

_TO_INCHES = {"in": 1.0, "cm": 1.0 / 2.54, "mm": 1.0 / 25.4}

POINTS_PER_INCH = 72.0

#: Beyond this the job will exhaust memory on ordinary machines: 500 MP is
#: ~1.5 GB as RGB before compression, and the EPS writer needs headroom on top.
#: For scale, a 10 ft x 10 ft banner at 150 DPI is 324 MP and still fits.
MAX_OUTPUT_PIXELS = 500_000_000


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

    def validate_output_size(self) -> None:
        """Raise if the requested output is too big to produce responsibly."""
        if self.target_pixel_count > MAX_OUTPUT_PIXELS:
            w, h = self.target_px
            raise SpecError(
                f"Requested output is {w:,} x {h:,} px "
                f"({self.target_pixel_count / 1e6:,.0f} megapixels), which exceeds "
                f"PrintReady's safety limit of {MAX_OUTPUT_PIXELS / 1e6:,.0f} MP "
                f"(about {MAX_OUTPUT_PIXELS * 3 / 1e9:.1f} GB of pixel data).",
                "Large-format printers almost never need this much data. Lower the "
                "DPI -- a 10 ft banner is normally printed at 100-150 DPI because it "
                "is viewed from several feet away, and at that distance the extra "
                "pixels are invisible. Alternatively, export at half scale and let "
                "the RIP enlarge it.",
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
