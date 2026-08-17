"""Command line interface.

    printready convert photo.jpg -o out.eps --size 96x48in --dpi 150
    printready convert logo.png  -o logo.eps --size 24x24in --mode vector
    printready batch ./art -o ./eps --size 48x24in --dpi 150
    printready inspect out.eps
    printready doctor

Exit codes: 0 success, 1 job failure, 2 bad usage, 130 interrupted.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import __version__
from .color import CMYK_WARNING
from .errors import PrintReadyError
from .imageio import iter_images
from .pipeline import JobSettings, process_batch, process_image, validate_eps
from .spec import PrintSpec
from .tools import format_environment_report
from .upscale import MODELS
from .vectorize import TraceSettings

_SIZE_RE = re.compile(
    r"^\s*([\d.]+)\s*[x×*]\s*([\d.]+)\s*(in|inch|inches|cm|mm)?\s*$", re.IGNORECASE
)

_UNIT_ALIASES = {
    "in": "in", "inch": "in", "inches": "in", "cm": "cm", "mm": "mm", None: "in", "": "in",
}


def parse_size(text: str, default_unit: str = "in") -> tuple[float, float, str]:
    """Parse ``96x48in``, ``100 x 50 cm``, ``24×36``."""
    match = _SIZE_RE.match(text)
    if not match:
        raise argparse.ArgumentTypeError(
            f"Could not read size {text!r}. Use WIDTHxHEIGHT with an optional "
            "unit, e.g. 96x48in, 100x50cm, 24x36."
        )
    unit = _UNIT_ALIASES.get((match.group(3) or default_unit).lower())
    if unit is None:
        raise argparse.ArgumentTypeError(f"Unknown unit in {text!r}.")
    return float(match.group(1)), float(match.group(2)), unit


class _Progress:
    """Single-line progress bar. Silent when not attached to a terminal."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled and sys.stderr.isatty()
        self._last = ""

    def __call__(self, fraction: float, message: str) -> None:
        if not self.enabled:
            return
        width = 28
        filled = int(max(0.0, min(1.0, fraction)) * width)
        bar = "#" * filled + "-" * (width - filled)
        line = f"\r  [{bar}] {fraction * 100:5.1f}%  {message[:44]:<44}"
        sys.stderr.write(line)
        sys.stderr.flush()
        self._last = line

    def done(self) -> None:
        if self.enabled and self._last:
            sys.stderr.write("\r" + " " * (len(self._last) + 2) + "\r")
            sys.stderr.flush()


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--size",
        required=True,
        metavar="WxH[unit]",
        help="finished print size, e.g. 96x48in, 250x120cm",
    )
    parser.add_argument(
        "--dpi",
        type=float,
        default=150.0,
        help="target resolution (default: 150, suitable for banners viewed at "
        "a distance; use 300 for close-viewing signage)",
    )
    parser.add_argument(
        "--mode",
        choices=("upscale", "vector"),
        default="upscale",
        help="upscale = photos and AI art; vector = logos, line art, flat colour",
    )
    parser.add_argument(
        "--model",
        choices=sorted(MODELS),
        default="general",
        help="Real-ESRGAN model (upscale mode)",
    )
    parser.add_argument(
        "--upscaler",
        choices=("auto", "realesrgan", "lanczos"),
        default="auto",
        help="upscaling backend (default: auto -- Real-ESRGAN if installed)",
    )
    parser.add_argument(
        "--color",
        dest="color_mode",
        choices=("rgb", "cmyk", "gray"),
        default="rgb",
        help="output colour space (default: rgb)",
    )
    parser.add_argument(
        "--cmyk-profile",
        metavar="ICC",
        help="ICC profile for colour-managed CMYK conversion",
    )
    parser.add_argument(
        "--intent",
        choices=("perceptual", "relative", "saturation", "absolute"),
        default="perceptual",
        help="ICC rendering intent (default: perceptual)",
    )
    parser.add_argument(
        "--encoding",
        choices=("flate", "dct"),
        default="flate",
        help="image encoding: flate = lossless (default), dct = smaller JPEG",
    )
    parser.add_argument(
        "--jpeg-quality", type=int, default=92, help="quality for --encoding dct"
    )
    parser.add_argument(
        "--no-validate",
        action="store_true",
        help="skip the Ghostscript validation pass",
    )
    parser.add_argument(
        "--max-pixels",
        type=float,
        metavar="MP",
        help="raise the output size guard, in megapixels (default 1200). "
        "Only needed for very large pieces at high DPI",
    )
    # Vector tuning
    group = parser.add_argument_group("vector trace options")
    group.add_argument(
        "--engine",
        choices=("auto", "vtracer", "potrace"),
        default="auto",
        help="tracing engine (potrace is black and white only)",
    )
    group.add_argument(
        "--colors", type=int, default=16, help="approximate palette size (2-256)"
    )
    group.add_argument(
        "--detail",
        type=int,
        default=50,
        help="0-100; lower discards small specks",
    )
    group.add_argument(
        "--smoothing",
        type=int,
        default=50,
        help="0-100; higher rounds corners more",
    )
    group.add_argument(
        "--curve",
        choices=("spline", "polygon"),
        default="spline",
        help="spline = smooth curves, polygon = straight segments only",
    )
    group.add_argument(
        "--binary",
        action="store_true",
        help="trace as black and white instead of colour",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="suppress progress")


def _settings_from_args(args: argparse.Namespace) -> JobSettings:
    width, height, unit = parse_size(args.size)
    spec = PrintSpec(width=width, height=height, dpi=args.dpi, unit=unit)
    return JobSettings(
        spec=spec,
        mode=args.mode,
        upscale_model=args.model,
        upscaler=args.upscaler,
        color_mode=args.color_mode,
        cmyk_profile=args.cmyk_profile,
        rendering_intent=args.intent,
        encoding=args.encoding,
        jpeg_quality=args.jpeg_quality,
        validate=not args.no_validate,
        max_output_pixels=(
            int(args.max_pixels * 1_000_000) if getattr(args, "max_pixels", None) else None
        ),
        trace=TraceSettings(
            engine=args.engine,
            color_mode="binary" if args.binary else "color",
            color_count=args.colors,
            detail=args.detail,
            corner_smoothing=args.smoothing,
            curve_fitting=args.curve,
        ),
    )


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def cmd_convert(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    source = Path(args.input)
    destination = Path(args.output) if args.output else source.with_suffix(".eps")

    if not args.quiet:
        print(f"Target: {settings.spec.describe()}")
        if settings.color_mode == "cmyk" and not settings.cmyk_profile:
            print(f"Note:   {CMYK_WARNING}\n")

    progress = _Progress(not args.quiet)
    try:
        result = process_image(source, destination, settings, progress=progress)
    finally:
        progress.done()

    print(result.summary())
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    sources = iter_images(args.input, recursive=args.recursive)
    if not sources:
        print(f"No supported images found in {args.input}", file=sys.stderr)
        return 1

    output_dir = Path(args.output or Path(args.input) / "printready-out")
    print(f"Processing {len(sources)} image(s) -> {output_dir}")
    print(f"Target: {settings.spec.describe()}")
    if args.stretch:
        print("Note:   aspect ratios will be stretched to the given size.")

    progress = _Progress(not args.quiet)
    try:
        results, failures = process_batch(
            sources,
            output_dir,
            settings,
            progress=progress,
            keep_aspect=not args.stretch,
        )
    finally:
        progress.done()

    for result in results:
        print(f"  OK    {result.source.name} -> {result.output.name}")
        for warning in result.warnings:
            print(f"        warning: {warning.splitlines()[0]}")
    for source, error in failures:
        print(f"  FAIL  {source.name}: {error.message}", file=sys.stderr)
        if error.remedy:
            print(f"        {error.remedy.splitlines()[0]}", file=sys.stderr)

    print(f"\n{len(results)} succeeded, {len(failures)} failed.")
    return 1 if failures else 0


def cmd_inspect(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.exists():
        print(f"Not found: {path}", file=sys.stderr)
        return 1

    header: list[str] = []
    with open(path, "rb") as handle:
        for _ in range(40):
            line = handle.readline()
            if not line:
                break
            text = line.decode("ascii", errors="replace").rstrip()
            if text.startswith("%%") or text.startswith("%!"):
                header.append(text)
            if text.startswith("%%EndComments"):
                break

    print(f"{path.name}  ({path.stat().st_size / 1e6:.2f} MB)")
    for line in header:
        print(f"  {line}")

    for line in header:
        if line.startswith("%%HiResBoundingBox:"):
            numbers = [float(n) for n in line.split()[1:]]
            if len(numbers) == 4:
                width_in = (numbers[2] - numbers[0]) / 72
                height_in = (numbers[3] - numbers[1]) / 72
                print(
                    f"\n  Physical size: {width_in:.3f} x {height_in:.3f} in "
                    f"({width_in * 2.54:.2f} x {height_in * 2.54:.2f} cm)"
                )

    ok, message = validate_eps(path)
    print(f"\n  Ghostscript: {'valid' if ok else 'FAILED - ' + message}")
    return 0 if ok else 1


def cmd_doctor(args: argparse.Namespace) -> int:
    print(format_environment_report())
    print(f"PrintReady {__version__} on Python {sys.version.split()[0]} ({sys.platform})")

    if getattr(args, "test", False):
        from .upscale import self_test

        print("\nAI upscaling self-test")
        print("=" * 60)
        print("Running the Real-ESRGAN model on a small test image...")
        outcome = self_test()
        if outcome.ok:
            print(f"  PASS  {outcome.message}")
            print(f"        GPU:  {outcome.device}")
            print(f"        Took: {outcome.seconds:.1f}s")
        else:
            print(f"  FAIL  {outcome.message}")
            if outcome.device:
                print(f"        Device reported: {outcome.device}")
            if outcome.remedy:
                for line in outcome.remedy.splitlines():
                    print(f"        {line}")
            return 1
    else:
        print(
            "\nTip: 'printready doctor --test' actually runs the AI upscaler and\n"
            "reports which GPU it used. Checking that the file exists does not\n"
            "prove the graphics driver can run it."
        )

    print(
        "\nNothing above is strictly required: PrintReady writes EPS on its own\n"
        "and falls back to Lanczos resampling. Each tool marked missing simply\n"
        "disables the feature described next to it.\n"
        "\nThe AI upscaler runs entirely on this machine. No internet connection,\n"
        "account or API key is used at any point."
    )
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    try:
        from .gui.app import main as gui_main
    except ImportError as exc:
        print(
            f"The GUI needs PySide6, which is not installed ({exc}).\n"
            "Install it with:\n    pip install PySide6",
            file=sys.stderr,
        )
        return 1
    return gui_main([])


# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="printready",
        description="Turn raster images into print-ready, high-DPI EPS files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--version", action="version", version=f"PrintReady {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    convert = subparsers.add_parser("convert", help="convert a single image")
    convert.add_argument("input", help="source image")
    convert.add_argument("-o", "--output", help="output .eps (default: alongside input)")
    _add_common(convert)
    convert.set_defaults(func=cmd_convert)

    batch = subparsers.add_parser("batch", help="convert a folder of images")
    batch.add_argument("input", help="source folder")
    batch.add_argument("-o", "--output", help="output folder")
    batch.add_argument("-r", "--recursive", action="store_true", help="recurse into subfolders")
    batch.add_argument(
        "--stretch",
        action="store_true",
        help="force every image to the exact given size instead of preserving "
        "each image's own aspect ratio",
    )
    _add_common(batch)
    batch.set_defaults(func=cmd_batch)

    inspect = subparsers.add_parser("inspect", help="show an EPS header and validate it")
    inspect.add_argument("file")
    inspect.set_defaults(func=cmd_inspect)

    doctor = subparsers.add_parser("doctor", help="check external dependencies")
    doctor.add_argument(
        "--test",
        action="store_true",
        help="actually run the AI upscaler and report which GPU it used",
    )
    doctor.set_defaults(func=cmd_doctor)

    gui = subparsers.add_parser("gui", help="launch the desktop interface")
    gui.set_defaults(func=cmd_gui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not getattr(args, "command", None):
        parser.print_help()
        return 2

    try:
        return args.func(args)
    except PrintReadyError as error:
        print(f"\nError: {error.message}", file=sys.stderr)
        if error.remedy:
            print(f"\n{error.remedy}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except argparse.ArgumentTypeError as error:
        print(f"\nError: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
