"""Raster -> vector tracing.

``vtracer`` is the primary engine: it handles full colour, is fast, and emits a
very regular SVG (flat list of filled ``<path>`` elements) that
:mod:`printready.eps` can translate straight into PostScript operators.

``potrace`` is the fallback for black-and-white line art. It writes EPS itself,
but we parse its SVG output instead so both engines flow through one code path
and get identical bounding-box and colour handling.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PIL import Image

from .eps import IDENTITY, Matrix, TracedPath, matrix_multiply
from .errors import ConversionError, MissingToolError
from .tools import require_potrace, vtracer_available

ProgressFn = Callable[[float, str], None]

__all__ = [
    "TraceSettings",
    "TraceResult",
    "trace",
    "parse_svg_paths",
    "parse_transform",
]


def _noop(_fraction: float, _message: str) -> None:
    return None


@dataclass
class TraceSettings:
    """Tuning knobs exposed in the UI.

    Attributes:
        engine: ``vtracer``, ``potrace`` or ``auto``.
        color_mode: ``color`` or ``binary``.
        color_count: Approximate palette size. Maps to vtracer's
            ``color_precision`` (higher precision = more colours retained).
        detail: 0-100. Low values discard small specks; high values keep them.
        corner_smoothing: 0-100. Higher rounds corners more aggressively.
        curve_fitting: ``spline`` for smooth Bezier curves, ``polygon`` for
            straight-line-only output (smaller files, crisper for pixel art).
        max_trace_px: Longest edge fed to the tracer. Tracing a 20 000 px image
            is pointless -- vectors are resolution independent, and the tracer
            slows to a crawl. Downscaling first is both faster and cleaner.
    """

    engine: str = "auto"
    color_mode: str = "color"
    color_count: int = 16
    detail: int = 50
    corner_smoothing: int = 50
    curve_fitting: str = "spline"
    max_trace_px: int = 2400
    background: tuple[float, float, float] | None = field(default=None)

    def __post_init__(self) -> None:
        if self.engine not in ("auto", "vtracer", "potrace"):
            raise ConversionError(
                f"Unknown trace engine {self.engine!r}.",
                "Use 'auto', 'vtracer' or 'potrace'.",
            )
        if self.color_mode not in ("color", "binary"):
            raise ConversionError(
                f"Unknown colour mode {self.color_mode!r}.",
                "Use 'color' or 'binary'.",
            )
        if self.curve_fitting not in ("spline", "polygon"):
            raise ConversionError(
                f"Unknown curve fitting {self.curve_fitting!r}.",
                "Use 'spline' or 'polygon'.",
            )
        self.detail = max(0, min(100, int(self.detail)))
        self.corner_smoothing = max(0, min(100, int(self.corner_smoothing)))
        self.color_count = max(2, min(256, int(self.color_count)))

    # -- mapping from friendly sliders to engine parameters ----------------

    @property
    def vtracer_color_precision(self) -> int:
        """vtracer keeps ``2**precision`` levels per channel; 1..8."""
        import math

        bits = max(1, min(8, round(math.log2(max(self.color_count, 2)) / 3 * 2 + 1)))
        return bits

    @property
    def vtracer_filter_speckle(self) -> int:
        """Discard blobs smaller than this many pixels. Detail 100 keeps all."""
        return max(0, round((100 - self.detail) / 100 * 16))

    @property
    def vtracer_corner_threshold(self) -> int:
        """Minimum angle (degrees) still treated as a corner rather than a curve.

        Higher values smooth more. The midpoint of the slider maps to vtracer's
        own default of 60 so that "50" behaves the way the tool's authors
        intended; the ends stay useful without rounding off sharp logo corners.
        """
        return max(5, min(150, round(10 + self.corner_smoothing / 100 * 100)))

    @property
    def vtracer_layer_difference(self) -> int:
        return max(0, round(48 - self.color_count / 256 * 32))


@dataclass
class TraceResult:
    """Traced artwork in SVG user units."""

    paths: list[TracedPath]
    size: tuple[float, float]
    engine: str
    svg: str = ""

    @property
    def path_count(self) -> int:
        return len(self.paths)


# --------------------------------------------------------------------------
# SVG parsing
# --------------------------------------------------------------------------

_PATH_RE = re.compile(r"<path\b([^>]*?)/?>", re.DOTALL | re.IGNORECASE)
_ATTR_RE = re.compile(r"""([\w:-]+)\s*=\s*["']([^"']*)["']""")
_SVG_TAG_RE = re.compile(r"<svg\b([^>]*)>", re.DOTALL | re.IGNORECASE)
_LEN_RE = re.compile(r"^\s*([-+\d.eE]+)\s*([a-z%]*)\s*$", re.IGNORECASE)

_NAMED_COLORS = {
    "black": (0.0, 0.0, 0.0),
    "white": (1.0, 1.0, 1.0),
    "red": (1.0, 0.0, 0.0),
    "green": (0.0, 128 / 255, 0.0),
    "blue": (0.0, 0.0, 1.0),
    "none": (0.0, 0.0, 0.0),
}


def _parse_color(value: str) -> tuple[float, float, float]:
    value = (value or "").strip().lower()
    if value.startswith("#"):
        digits = value[1:]
        if len(digits) == 3:
            digits = "".join(ch * 2 for ch in digits)
        if len(digits) >= 6:
            try:
                return tuple(  # type: ignore[return-value]
                    int(digits[i : i + 2], 16) / 255.0 for i in (0, 2, 4)
                )
            except ValueError:
                pass
    if value.startswith("rgb"):
        numbers = re.findall(r"[\d.]+", value)
        if len(numbers) >= 3:
            return tuple(  # type: ignore[return-value]
                min(1.0, float(n) / (255.0 if "%" not in value else 100.0))
                for n in numbers[:3]
            )
    return _NAMED_COLORS.get(value, (0.0, 0.0, 0.0))


def _parse_length(value: str) -> float | None:
    match = _LEN_RE.match(value or "")
    if not match:
        return None
    try:
        number = float(match.group(1))
    except ValueError:
        return None
    unit = match.group(2).lower()
    factors = {"": 1.0, "px": 1.0, "pt": 96 / 72, "in": 96.0, "mm": 96 / 25.4, "cm": 96 / 2.54}
    if unit not in factors:
        return None
    return number * factors[unit]


_TRANSFORM_RE = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")


def parse_transform(text: str) -> Matrix | None:
    """Parse an SVG ``transform`` attribute into a single affine matrix.

    vtracer only ever emits ``translate(...)``, but handling the whole grammar
    costs little and makes the parser safe against other SVG sources.
    """
    if not text or not text.strip():
        return None

    import math

    result: Matrix = IDENTITY
    found = False

    for name, raw in _TRANSFORM_RE.findall(text):
        numbers = [
            float(token)
            for token in re.findall(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", raw)
        ]
        step: Matrix
        if name == "matrix" and len(numbers) == 6:
            step = tuple(numbers)  # type: ignore[assignment]
        elif name == "translate" and numbers:
            step = (1.0, 0.0, 0.0, 1.0, numbers[0], numbers[1] if len(numbers) > 1 else 0.0)
        elif name == "scale" and numbers:
            sx = numbers[0]
            sy = numbers[1] if len(numbers) > 1 else sx
            step = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "rotate" and numbers:
            angle = math.radians(numbers[0])
            cos, sin = math.cos(angle), math.sin(angle)
            step = (cos, sin, -sin, cos, 0.0, 0.0)
            if len(numbers) >= 3:
                # rotate(a, cx, cy) == translate(cx,cy) rotate(a) translate(-cx,-cy)
                cx, cy = numbers[1], numbers[2]
                step = matrix_multiply(
                    (1.0, 0.0, 0.0, 1.0, cx, cy),
                    matrix_multiply(step, (1.0, 0.0, 0.0, 1.0, -cx, -cy)),
                )
        elif name == "skewX" and numbers:
            step = (1.0, 0.0, math.tan(math.radians(numbers[0])), 1.0, 0.0, 0.0)
        elif name == "skewY" and numbers:
            step = (1.0, math.tan(math.radians(numbers[0])), 0.0, 1.0, 0.0, 0.0)
        else:
            continue
        result = matrix_multiply(result, step)
        found = True

    return result if found else None


def parse_svg_paths(svg: str) -> TraceResult:
    """Extract filled paths and the coordinate system from tracer SVG output."""
    header = _SVG_TAG_RE.search(svg)
    width = height = None
    if header:
        attributes = dict(_ATTR_RE.findall(header.group(1)))
        if "viewBox" in attributes:
            parts = re.findall(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", attributes["viewBox"])
            if len(parts) == 4:
                width, height = float(parts[2]), float(parts[3])
        if width is None:
            width = _parse_length(attributes.get("width", ""))
            height = _parse_length(attributes.get("height", ""))

    paths: list[TracedPath] = []
    for match in _PATH_RE.finditer(svg):
        attributes = dict(_ATTR_RE.findall(match.group(1)))
        data = attributes.get("d", "").strip()
        if not data:
            continue
        fill = attributes.get("fill", "")
        if fill.strip().lower() == "none":
            continue
        style = attributes.get("style", "")
        if not fill and "fill:" in style:
            fill = style.split("fill:")[1].split(";")[0]
        paths.append(
            TracedPath(
                d=data,
                color=_parse_color(fill or "#000000"),
                transform=parse_transform(attributes.get("transform", "")),
            )
        )

    if width is None or height is None or width <= 0 or height <= 0:
        raise ConversionError(
            "Traced SVG has no usable width/height or viewBox.",
            "This indicates the tracer produced unexpected output. "
            "Try the other trace engine, or use AI Upscale mode.",
        )

    return TraceResult(paths=paths, size=(width, height), engine="", svg=svg)


# --------------------------------------------------------------------------
# Engines
# --------------------------------------------------------------------------


def _prepare(image: Image.Image, settings: TraceSettings) -> Image.Image:
    """Downscale before tracing; vectors do not benefit from more input pixels."""
    prepared = image.convert("RGB")
    longest = max(prepared.size)
    if longest > settings.max_trace_px:
        ratio = settings.max_trace_px / longest
        prepared = prepared.resize(
            (max(1, round(prepared.width * ratio)), max(1, round(prepared.height * ratio))),
            Image.Resampling.LANCZOS,
        )
    return prepared


def _trace_vtracer(
    image: Image.Image, settings: TraceSettings, progress: ProgressFn
) -> TraceResult:
    import vtracer

    progress(0.2, "Tracing with vtracer")
    with tempfile.TemporaryDirectory(prefix="printready-trace-") as workdir:
        source = Path(workdir) / "in.png"
        target = Path(workdir) / "out.svg"
        image.save(source, format="PNG")

        try:
            vtracer.convert_image_to_svg_py(
                str(source),
                str(target),
                colormode="color" if settings.color_mode == "color" else "binary",
                hierarchical="stacked",
                mode=settings.curve_fitting,
                filter_speckle=settings.vtracer_filter_speckle,
                color_precision=settings.vtracer_color_precision,
                layer_difference=settings.vtracer_layer_difference,
                corner_threshold=settings.vtracer_corner_threshold,
                length_threshold=4.0,
                max_iterations=10,
                splice_threshold=45,
                path_precision=3,
            )
        except Exception as exc:  # vtracer raises bare RuntimeError/ValueError
            raise ConversionError(
                f"vtracer failed to trace the image: {exc}",
                "Try lowering the colour count, or switch to AI Upscale mode "
                "if the image is a photograph rather than flat artwork.",
            ) from exc

        if not target.exists():
            raise ConversionError(
                "vtracer produced no output.",
                "Try a different detail setting, or use potrace for line art.",
            )
        svg = target.read_text(encoding="utf-8", errors="replace")

    progress(0.8, "Parsing vector paths")
    result = parse_svg_paths(svg)
    result.engine = "vtracer"
    return result


def _trace_potrace(
    image: Image.Image, settings: TraceSettings, progress: ProgressFn
) -> TraceResult:
    binary = require_potrace()
    progress(0.2, "Tracing with potrace")

    # potrace is strictly bilevel; threshold explicitly so the result is
    # predictable rather than depending on the PBM writer's dithering.
    grayscale = image.convert("L")
    threshold = 128
    bilevel = grayscale.point(lambda value: 255 if value > threshold else 0, mode="1")

    with tempfile.TemporaryDirectory(prefix="printready-trace-") as workdir:
        source = Path(workdir) / "in.pbm"
        target = Path(workdir) / "out.svg"
        bilevel.save(source, format="PPM")

        # turdsize drops specks; alphamax controls corner rounding (0=polygon,
        # 1.334=maximum smoothing).
        turdsize = max(0, round((100 - settings.detail) / 100 * 20))
        alphamax = 0.0 if settings.curve_fitting == "polygon" else settings.corner_smoothing / 100 * 1.334

        command = [
            binary,
            "--svg",
            "--output", str(target),
            "--turdsize", str(turdsize),
            "--alphamax", f"{alphamax:.4f}",
            "--opttolerance", "0.2",
            str(source),
        ]
        try:
            completed = subprocess.run(
                command, capture_output=True, text=True, timeout=600, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise ConversionError(
                "potrace timed out.",
                "Reduce the image size or raise the detail threshold.",
            ) from exc
        except OSError as exc:
            raise ConversionError(
                f"Could not run potrace: {exc}", "Check that potrace is installed."
            ) from exc

        if completed.returncode != 0 or not target.exists():
            detail = (completed.stderr or completed.stdout or "").strip()
            raise ConversionError(
                "potrace failed to trace the image."
                + (f"\n\nTool output:\n{detail[:500]}" if detail else ""),
                "The image may be blank after thresholding. potrace only "
                "handles black and white -- use vtracer for colour artwork.",
            )
        svg = target.read_text(encoding="utf-8", errors="replace")

    progress(0.8, "Parsing vector paths")
    result = parse_svg_paths(svg)
    result.engine = "potrace"
    return result


def trace(
    image: Image.Image,
    settings: TraceSettings | None = None,
    progress: ProgressFn | None = None,
) -> TraceResult:
    """Vectorise ``image`` according to ``settings``."""
    settings = settings or TraceSettings()
    report = progress or _noop

    report(0.05, "Preparing image")
    prepared = _prepare(image, settings)

    engine = settings.engine
    if engine == "auto":
        engine = "vtracer" if vtracer_available() else "potrace"

    if engine == "vtracer":
        if not vtracer_available():
            raise MissingToolError(
                "vtracer",
                "vtracer is not installed.",
                "Install it with:\n    pip install vtracer\n\n"
                "Or switch the trace engine to potrace (black and white only).",
            )
        result = _trace_vtracer(prepared, settings, report)
    else:
        result = _trace_potrace(prepared, settings, report)

    if not result.paths:
        raise ConversionError(
            f"{result.engine} found no shapes to trace.",
            "Raise the detail setting, or check that the image is not blank. "
            "Vector Trace mode suits logos and flat artwork -- for photographs, "
            "use AI Upscale mode.",
        )

    report(1.0, f"Traced {result.path_count:,} paths")
    return result
