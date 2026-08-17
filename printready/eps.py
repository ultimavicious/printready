"""EPS generation.

Two writers live here:

* :func:`write_raster_eps` embeds a pixel image in a DSC-conformant, Level 2
  Encapsulated PostScript file at an exact physical size.
* :func:`write_vector_eps` converts the SVG subset produced by vtracer into
  genuine PostScript path operators -- no rasterisation anywhere in the chain.

Why not shell out to Ghostscript for the raster case? Ghostscript is a
PostScript *interpreter*; making it emit an EPS means going image -> PDF ->
``eps2write``, which re-encodes the image and takes bounding-box and resolution
control out of our hands. Writing the container directly is both more faithful
and one fewer hard dependency. Ghostscript is still used for validation, CMYK
conversion and preview rendering, where it genuinely is the right tool.

The output targets PostScript Language Level 2, which every RIP and every
version of Illustrator since 1991 understands. Data is ASCII85 + Flate encoded,
so the file is 7-bit clean and survives email, FTP in text mode, and print
queues that mangle binary.
"""

from __future__ import annotations

import base64
import datetime
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Iterable, Iterator, Literal

from PIL import Image

from .errors import ConversionError
from .spec import PrintSpec

__all__ = [
    "TracedPath",
    "write_raster_eps",
    "write_vector_eps",
    "svg_paths_to_postscript",
]

#: An SVG affine transform as ``[a b c d e f]``, matching both SVG's
#: ``matrix(...)`` and PostScript's ``concat`` argument order.
Matrix = tuple[float, float, float, float, float, float]

IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


@dataclass
class TracedPath:
    """One filled path from a tracer, in SVG user units.

    ``transform`` matters: vtracer emits every path's geometry relative to a
    per-path ``translate(...)``, so dropping it silently stacks every shape at
    the origin.
    """

    d: str
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    transform: Matrix | None = None


_MAX_LINE = 76
_BAND_ROWS = 256  # rows per read, keeps peak memory well under the full image

Encoding = Literal["flate", "dct"]

_COLORSPACE = {
    "L": ("DeviceGray", 1, "0 1"),
    "RGB": ("DeviceRGB", 3, "0 1 0 1 0 1"),
    "CMYK": ("DeviceCMYK", 4, "0 1 0 1 0 1 0 1"),
}


def _timestamp() -> str:
    return datetime.datetime.now().strftime("%a %b %d %H:%M:%S %Y")


def _ps_string(text: str) -> str:
    """Escape a value for a DSC comment (single line, no control characters)."""
    cleaned = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in text)
    return cleaned.strip() or "untitled"


# --------------------------------------------------------------------------
# Streaming ASCII85 writer
# --------------------------------------------------------------------------


class _Ascii85Writer:
    """Incremental ASCII85 encoder that wraps lines and emits the EOD marker.

    ASCII85 works on 4-byte groups, so partial groups must be buffered rather
    than encoded eagerly -- otherwise every chunk boundary would insert spurious
    padding and corrupt the image.
    """

    def __init__(self, stream: IO[bytes]) -> None:
        self._stream = stream
        self._pending = b""
        self._column = 0

    def write(self, data: bytes) -> None:
        buffer = self._pending + data
        usable = len(buffer) - (len(buffer) % 4)
        if usable:
            self._emit(base64.a85encode(buffer[:usable]))
        self._pending = buffer[usable:]

    def close(self) -> None:
        if self._pending:
            # Final group may be short; a85encode pads it correctly.
            self._emit(base64.a85encode(self._pending))
            self._pending = b""
        self._emit(b"~>")
        if self._column:
            self._stream.write(b"\n")
            self._column = 0

    def _emit(self, encoded: bytes) -> None:
        position = 0
        while position < len(encoded):
            room = _MAX_LINE - self._column
            piece = encoded[position : position + room]
            self._stream.write(piece)
            self._column += len(piece)
            position += len(piece)
            if self._column >= _MAX_LINE:
                self._stream.write(b"\n")
                self._column = 0


def _iter_bands(image: Image.Image) -> Iterator[bytes]:
    """Yield raw pixel rows in horizontal bands to bound peak memory."""
    width, height = image.size
    for top in range(0, height, _BAND_ROWS):
        bottom = min(top + _BAND_ROWS, height)
        yield image.crop((0, top, width, bottom)).tobytes()


# --------------------------------------------------------------------------
# Raster EPS
# --------------------------------------------------------------------------


def write_raster_eps(
    image: Image.Image,
    destination: str | Path,
    spec: PrintSpec,
    *,
    title: str = "",
    encoding: Encoding = "flate",
    jpeg_quality: int = 92,
    compress_level: int = 6,
) -> Path:
    """Embed ``image`` in an EPS sized exactly to ``spec``.

    Args:
        image: Source image. Must be mode ``L``, ``RGB`` or ``CMYK``; anything
            else (``RGBA``, ``P``, ``I;16``...) should be normalised by
            :mod:`printready.imageio` first.
        destination: Output ``.eps`` path.
        spec: Physical size. Determines the bounding box; the image is scaled to
            fill it exactly, so the effective DPI is
            ``image.width / spec.width_in``.
        title: ``%%Title`` value; defaults to the destination filename.
        encoding: ``flate`` for lossless Deflate (default, what print shops
            want) or ``dct`` for embedded baseline JPEG (much smaller files, but
            lossy).
        jpeg_quality: Quality for ``dct`` encoding.
        compress_level: zlib level for ``flate`` encoding.

    Returns:
        The path written.
    """
    if image.mode not in _COLORSPACE:
        raise ConversionError(
            f"Cannot embed an image in {image.mode!r} mode into EPS.",
            "Supported modes are L (grayscale), RGB and CMYK. Convert the image "
            "first -- PrintReady normally does this for you on load.",
        )
    if encoding not in ("flate", "dct"):
        raise ConversionError(
            f"Unknown EPS encoding {encoding!r}.", "Use 'flate' or 'dct'."
        )

    destination = Path(destination)
    colorspace, components, decode = _COLORSPACE[image.mode]
    width, height = image.size
    box_w, box_h = spec.width_pt, spec.height_pt
    # Bounding boxes are integers by spec; round outward so nothing is clipped.
    int_w, int_h = int(box_w + 0.999999), int(box_h + 0.999999)
    label = _ps_string(title or destination.stem)

    destination.parent.mkdir(parents=True, exist_ok=True)

    with open(destination, "wb") as handle:
        write = handle.write

        header = (
            "%!PS-Adobe-3.0 EPSF-3.0\n"
            f"%%Creator: PrintReady\n"
            f"%%Title: {label}\n"
            f"%%CreationDate: {_timestamp()}\n"
            f"%%BoundingBox: 0 0 {int_w} {int_h}\n"
            f"%%HiResBoundingBox: 0 0 {box_w:.6f} {box_h:.6f}\n"
            "%%DocumentData: Clean7Bit\n"
            "%%LanguageLevel: 2\n"
            "%%Pages: 1\n"
            "%%EndComments\n"
            "%%BeginProlog\n"
            "%%EndProlog\n"
            "%%Page: 1 1\n"
            "%% Physical size: "
            f"{spec.width_in:.4f} x {spec.height_in:.4f} in\n"
            "%% Image data:    "
            f"{width} x {height} px "
            f"({width / spec.width_in:.1f} x {height / spec.height_in:.1f} DPI)\n"
            "gsave\n"
            f"0 0 translate\n"
            f"{box_w:.6f} {box_h:.6f} scale\n"
            f"/{colorspace} setcolorspace\n"
            "<<\n"
            "  /ImageType 1\n"
            f"  /Width {width}\n"
            f"  /Height {height}\n"
            "  /BitsPerComponent 8\n"
            f"  /Decode [{decode}]\n"
            # Maps the unit square onto the pixel grid, flipping y so row 0 is
            # at the top where every raster format expects it.
            f"  /ImageMatrix [{width} 0 0 {-height} 0 {height}]\n"
            "  /DataSource currentfile\n"
            "    /ASCII85Decode filter\n"
            f"    /{'DCTDecode' if encoding == 'dct' else 'FlateDecode'} filter\n"
            ">>\n"
            "image\n"
        )
        write(header.encode("ascii"))

        ascii85 = _Ascii85Writer(handle)
        if encoding == "dct":
            _write_jpeg_payload(image, ascii85, jpeg_quality)
        else:
            _write_flate_payload(image, ascii85, compress_level)
        ascii85.close()

        write(b"grestore\nshowpage\n%%EOF\n")

    return destination


def _write_flate_payload(
    image: Image.Image, sink: _Ascii85Writer, level: int
) -> None:
    compressor = zlib.compressobj(level)
    for band in _iter_bands(image):
        chunk = compressor.compress(band)
        if chunk:
            sink.write(chunk)
    sink.write(compressor.flush())


def _write_jpeg_payload(
    image: Image.Image, sink: _Ascii85Writer, quality: int
) -> None:
    import io

    buffer = io.BytesIO()
    # Baseline only: progressive JPEG is not valid inside DCTDecode.
    image.save(buffer, format="JPEG", quality=quality, progressive=False, optimize=False)
    sink.write(buffer.getvalue())


# --------------------------------------------------------------------------
# Vector EPS
# --------------------------------------------------------------------------

_PATH_COMMANDS = set("MmLlHhVvCcSsQqTtZzAa")


def _tokenize_path(data: str) -> Iterator[tuple[str, list[float]]]:
    """Split an SVG path ``d`` attribute into (command, numbers) pairs."""
    index = 0
    length = len(data)
    command: str | None = None
    numbers: list[float] = []

    while index < length:
        char = data[index]
        if char in _PATH_COMMANDS:
            if command is not None:
                yield command, numbers
            command = char
            numbers = []
            index += 1
            continue
        if char in " ,\t\r\n":
            index += 1
            continue
        start = index
        if char in "+-":
            index += 1
        while index < length and (data[index].isdigit() or data[index] == "."):
            index += 1
        if index < length and data[index] in "eE":
            index += 1
            if index < length and data[index] in "+-":
                index += 1
            while index < length and data[index].isdigit():
                index += 1
        token = data[start:index]
        if not token or token in "+-":
            raise ConversionError(
                f"Malformed SVG path data near offset {start}.",
                "The tracer produced output PrintReady could not parse. "
                "Please report this with the source image.",
            )
        numbers.append(float(token))

    if command is not None:
        yield command, numbers


def _quad_to_cubic(
    x0: float, y0: float, qx: float, qy: float, x1: float, y1: float
) -> tuple[float, float, float, float]:
    """Exact quadratic -> cubic Bezier control point conversion."""
    return (
        x0 + 2.0 / 3.0 * (qx - x0),
        y0 + 2.0 / 3.0 * (qy - y0),
        x1 + 2.0 / 3.0 * (qx - x1),
        y1 + 2.0 / 3.0 * (qy - y1),
    )


def svg_path_to_postscript(data: str) -> list[str]:
    """Translate one SVG ``d`` attribute into PostScript path operators.

    Handles the full command set except elliptical arcs (``A``/``a``), which the
    tracers PrintReady drives never emit.
    """
    out: list[str] = []
    cx = cy = 0.0          # current point
    sx = sy = 0.0          # subpath start, for closepath
    last_cubic: tuple[float, float] | None = None
    last_quad: tuple[float, float] | None = None
    open_subpath = False

    def moveto(x: float, y: float) -> None:
        nonlocal cx, cy, sx, sy, open_subpath
        out.append(f"{x:.4f} {y:.4f} moveto")
        cx, cy = sx, sy = x, y
        open_subpath = True

    def lineto(x: float, y: float) -> None:
        nonlocal cx, cy
        out.append(f"{x:.4f} {y:.4f} lineto")
        cx, cy = x, y

    def curveto(
        x1: float, y1: float, x2: float, y2: float, x: float, y: float
    ) -> None:
        nonlocal cx, cy
        out.append(
            f"{x1:.4f} {y1:.4f} {x2:.4f} {y2:.4f} {x:.4f} {y:.4f} curveto"
        )
        cx, cy = x, y

    for command, numbers in _tokenize_path(data):
        relative = command.islower()
        upper = command.upper()

        if upper == "A":
            raise ConversionError(
                "SVG elliptical arcs are not supported in vector EPS export.",
                "This should not happen with vtracer or potrace output. "
                "Re-run in AI Upscale mode, or report the source image as a bug.",
            )

        if upper == "Z":
            if open_subpath:
                out.append("closepath")
                cx, cy = sx, sy
                open_subpath = False
            last_cubic = last_quad = None
            continue

        arity = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2}[upper]
        if not numbers or len(numbers) % arity:
            raise ConversionError(
                f"SVG path command {command!r} has {len(numbers)} operands, "
                f"which is not a multiple of {arity}.",
                "The traced output is malformed. Try adjusting the trace "
                "settings, or use AI Upscale mode instead.",
            )

        for offset in range(0, len(numbers), arity):
            args = numbers[offset : offset + arity]

            if upper == "M":
                x, y = args
                if relative:
                    x, y = cx + x, cy + y
                if offset == 0:
                    moveto(x, y)
                else:
                    # Extra coordinate pairs after a moveto are implicit linetos.
                    lineto(x, y)
                last_cubic = last_quad = None

            elif upper == "L":
                x, y = args
                if relative:
                    x, y = cx + x, cy + y
                lineto(x, y)
                last_cubic = last_quad = None

            elif upper == "H":
                x = cx + args[0] if relative else args[0]
                lineto(x, cy)
                last_cubic = last_quad = None

            elif upper == "V":
                y = cy + args[0] if relative else args[0]
                lineto(cx, y)
                last_cubic = last_quad = None

            elif upper == "C":
                x1, y1, x2, y2, x, y = args
                if relative:
                    x1, y1 = cx + x1, cy + y1
                    x2, y2 = cx + x2, cy + y2
                    x, y = cx + x, cy + y
                curveto(x1, y1, x2, y2, x, y)
                last_cubic, last_quad = (x2, y2), None

            elif upper == "S":
                x2, y2, x, y = args
                if relative:
                    x2, y2 = cx + x2, cy + y2
                    x, y = cx + x, cy + y
                # Reflect the previous cubic's second control point.
                if last_cubic is None:
                    x1, y1 = cx, cy
                else:
                    x1, y1 = 2 * cx - last_cubic[0], 2 * cy - last_cubic[1]
                curveto(x1, y1, x2, y2, x, y)
                last_cubic, last_quad = (x2, y2), None

            elif upper == "Q":
                qx, qy, x, y = args
                if relative:
                    qx, qy = cx + qx, cy + qy
                    x, y = cx + x, cy + y
                x1, y1, x2, y2 = _quad_to_cubic(cx, cy, qx, qy, x, y)
                curveto(x1, y1, x2, y2, x, y)
                last_quad, last_cubic = (qx, qy), None

            elif upper == "T":
                x, y = args
                if relative:
                    x, y = cx + x, cy + y
                if last_quad is None:
                    qx, qy = cx, cy
                else:
                    qx, qy = 2 * cx - last_quad[0], 2 * cy - last_quad[1]
                x1, y1, x2, y2 = _quad_to_cubic(cx, cy, qx, qy, x, y)
                curveto(x1, y1, x2, y2, x, y)
                last_quad, last_cubic = (qx, qy), None

    return out


def matrix_multiply(first: Matrix, second: Matrix) -> Matrix:
    """Compose two affine transforms, ``first`` then ``second`` in SVG order."""
    a1, b1, c1, d1, e1, f1 = first
    a2, b2, c2, d2, e2, f2 = second
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def is_identity(matrix: Matrix | None) -> bool:
    if matrix is None:
        return True
    return all(abs(a - b) < 1e-12 for a, b in zip(matrix, IDENTITY))


def svg_paths_to_postscript(paths: Iterable[TracedPath]) -> list[str]:
    """Render traced paths as filled PostScript operators.

    Each path's own transform is applied with ``gsave``/``concat``/``grestore``,
    which is exact and avoids rewriting every coordinate by hand.
    """
    out: list[str] = []
    for item in paths:
        operators = svg_path_to_postscript(item.d)
        if not operators:
            continue
        red, green, blue = item.color
        transformed = not is_identity(item.transform)
        if transformed:
            a, b, c, d, e, f = item.transform  # type: ignore[misc]
            out.append("gsave")
            out.append(
                f"[{a:.8f} {b:.8f} {c:.8f} {d:.8f} {e:.6f} {f:.6f}] concat"
            )
        out.append(f"{red:.5f} {green:.5f} {blue:.5f} setrgbcolor")
        out.append("newpath")
        out.extend(operators)
        # Non-zero winding matches SVG's default fill-rule and how both tracers
        # nest their holes.
        out.append("fill")
        if transformed:
            out.append("grestore")
    return out


def write_vector_eps(
    paths: Iterable[TracedPath],
    destination: str | Path,
    spec: PrintSpec,
    source_size: tuple[float, float],
    *,
    title: str = "",
    background: tuple[float, float, float] | None = None,
) -> Path:
    """Write true vector paths to EPS, scaled to ``spec``.

    Args:
        paths: Traced paths in SVG user units.
        destination: Output ``.eps`` path.
        spec: Target physical size.
        source_size: ``(width, height)`` of the SVG user-unit coordinate system.
        title: ``%%Title`` value.
        background: Optional flat fill painted behind everything.
    """
    destination = Path(destination)
    src_w, src_h = source_size
    if src_w <= 0 or src_h <= 0:
        raise ConversionError(
            "Traced output has no dimensions.",
            "The tracer produced an empty result. Try lowering the "
            "'filter speckle' setting, or use AI Upscale mode.",
        )

    box_w, box_h = spec.width_pt, spec.height_pt
    int_w, int_h = int(box_w + 0.999999), int(box_h + 0.999999)
    label = _ps_string(title or destination.stem)

    body = svg_paths_to_postscript(paths)
    if not body:
        raise ConversionError(
            "Vector tracing produced no paths.",
            "The image may be blank, or the 'filter speckle' setting may be "
            "discarding everything. Lower it and try again.",
        )

    destination.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "%!PS-Adobe-3.0 EPSF-3.0",
        "%%Creator: PrintReady",
        f"%%Title: {label}",
        f"%%CreationDate: {_timestamp()}",
        f"%%BoundingBox: 0 0 {int_w} {int_h}",
        f"%%HiResBoundingBox: 0 0 {box_w:.6f} {box_h:.6f}",
        "%%DocumentData: Clean7Bit",
        "%%LanguageLevel: 2",
        "%%Pages: 1",
        "%%EndComments",
        "%%BeginProlog",
        "%%EndProlog",
        "%%Page: 1 1",
        f"%% Physical size: {spec.width_in:.4f} x {spec.height_in:.4f} in",
        "%% Resolution independent vector artwork",
        "gsave",
    ]

    if background is not None:
        red, green, blue = background
        lines += [
            f"{red:.5f} {green:.5f} {blue:.5f} setrgbcolor",
            f"0 0 {box_w:.6f} {box_h:.6f} rectfill",
        ]

    # SVG is y-down from the top-left; PostScript is y-up from the bottom-left.
    lines += [
        f"{box_w / src_w:.10f} {box_h / src_h:.10f} scale",
        f"0 {src_h:.6f} translate",
        "1 -1 scale",
        *body,
        "grestore",
        "showpage",
        "%%EOF",
        "",
    ]

    destination.write_text(
        "\n".join(lines), encoding="ascii", errors="replace", newline="\n"
    )
    return destination
