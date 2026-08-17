"""Orchestration: image in, print-ready EPS out.

This is the whole engine's public API. The CLI and the GUI both drive it and
neither adds any processing logic of its own, which is what keeps the core
testable without a display attached.
"""

from __future__ import annotations

import subprocess
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Literal

from PIL import Image

from . import imageio
from .color import ColorMode, convert_color
from .eps import Encoding, TracedPath, write_raster_eps, write_vector_eps
from .errors import CancelledError, ConversionError, PrintReadyError
from .spec import PrintSpec
from .tools import ghostscript_path, require_ghostscript
from .upscale import DEFAULT_MODEL, LanczosBackend, RealESRGANBackend, Upscaler, UpscalePlan
from .vectorize import TraceSettings, trace

ProgressFn = Callable[[float, str], None]
CancelFn = Callable[[], bool]

Mode = Literal["upscale", "vector"]

__all__ = [
    "JobSettings",
    "JobResult",
    "process_image",
    "process_batch",
    "make_preview",
    "validate_eps",
    "render_eps",
]


def _noop(_fraction: float, _message: str) -> None:
    return None


def _never(_x: object = None) -> bool:
    return False


@dataclass
class JobSettings:
    """Everything needed to turn one image into one EPS."""

    spec: PrintSpec
    mode: Mode = "upscale"

    # AI Upscale mode
    upscale_model: str = DEFAULT_MODEL
    upscaler: str = "auto"  # auto | realesrgan | lanczos

    # Vector Trace mode
    trace: TraceSettings = field(default_factory=TraceSettings)

    # Export
    color_mode: ColorMode = "rgb"
    cmyk_profile: str | None = None
    rendering_intent: str = "perceptual"
    encoding: Encoding = "flate"
    jpeg_quality: int = 92
    validate: bool = True
    #: Override the output-size guard, in pixels. None uses the default
    #: (or PRINTREADY_MAX_PIXELS). Passed explicitly rather than set as an
    #: environment variable so one job never affects the next.
    max_output_pixels: int | None = None

    def __post_init__(self) -> None:
        if self.mode not in ("upscale", "vector"):
            raise ConversionError(
                f"Unknown mode {self.mode!r}.",
                "Use 'upscale' for photos and AI art, or 'vector' for logos and "
                "flat artwork.",
            )
        if self.upscaler not in ("auto", "realesrgan", "lanczos"):
            raise ConversionError(
                f"Unknown upscaler {self.upscaler!r}.",
                "Use 'auto', 'realesrgan' or 'lanczos'.",
            )


@dataclass
class JobResult:
    """What happened, in enough detail to report it honestly."""

    source: Path
    output: Path
    mode: Mode
    spec: PrintSpec
    source_px: tuple[int, int]
    output_px: tuple[int, int] | None
    effective_dpi: float
    elapsed: float
    engine: str
    plan: UpscalePlan | None = None
    path_count: int | None = None
    warnings: list[str] = field(default_factory=list)
    validated: bool = False
    #: Set when validation could not be run at all (as opposed to failing).
    validation_note: str = ""
    file_size: int = 0

    def summary(self) -> str:
        lines = [
            f"{self.source.name} -> {self.output.name}",
            f"  mode:        {self.mode} ({self.engine})",
            f"  print size:  {self.spec.width:g} x {self.spec.height:g} "
            f"{self.spec.unit} @ {self.spec.dpi:g} DPI",
            f"  source:      {self.source_px[0]:,} x {self.source_px[1]:,} px",
        ]
        if self.output_px:
            lines.append(
                f"  output:      {self.output_px[0]:,} x {self.output_px[1]:,} px "
                f"({self.effective_dpi:.0f} DPI effective)"
            )
        if self.path_count is not None:
            lines.append(f"  paths:       {self.path_count:,} (resolution independent)")
        if self.plan and self.plan.passes:
            lines.append(f"  upscaling:   {self.plan.describe()}")
        lines.append(f"  file size:   {self.file_size / 1e6:.1f} MB")
        if self.validated:
            status = "yes (Ghostscript)"
        elif self.validation_note:
            status = f"not checked ({self.validation_note})"
        else:
            status = "no"
        lines.append(f"  validated:   {status}")
        lines.append(f"  elapsed:     {self.elapsed:.1f}s")
        for warning in self.warnings:
            lines.append(f"  WARNING: {warning}")
        return "\n".join(lines)


# --------------------------------------------------------------------------
# Core
# --------------------------------------------------------------------------


def _build_upscaler(settings: JobSettings) -> Upscaler:
    if settings.upscaler == "lanczos":
        return Upscaler(LanczosBackend())
    if settings.upscaler == "realesrgan":
        backend = RealESRGANBackend()
        if not backend.available():
            raise ConversionError(
                "Real-ESRGAN was requested but its binary is not installed.",
                "Run 'python -m build_tools.fetch_vendor', or use "
                "--upscaler lanczos to continue without it.",
            )
        return Upscaler(backend)
    return Upscaler()  # auto


def _stage(
    progress: ProgressFn, start: float, end: float
) -> ProgressFn:
    """Map a sub-task's 0..1 progress onto a slice of the overall bar."""

    def report(fraction: float, message: str) -> None:
        progress(start + (end - start) * max(0.0, min(1.0, fraction)), message)

    return report


def process_image(
    source: str | Path,
    destination: str | Path,
    settings: JobSettings,
    *,
    progress: ProgressFn | None = None,
    is_cancelled: CancelFn | None = None,
) -> JobResult:
    """Convert one image to a print-ready EPS.

    Args:
        source: Input image path.
        destination: Output ``.eps`` path.
        settings: Processing and export options.
        progress: Called with ``(fraction, message)``.
        is_cancelled: Polled between stages; return ``True`` to abort.

    Returns:
        A :class:`JobResult` describing what was produced.
    """
    report = progress or _noop
    cancelled = is_cancelled or _never
    started = time.monotonic()

    source = Path(source)
    destination = Path(destination).with_suffix(".eps")
    warnings: list[str] = []

    settings.spec.validate_output_size(settings.max_output_pixels)

    report(0.02, f"Loading {source.name}")
    image = imageio.load_image(source)

    if cancelled():
        raise CancelledError()

    if settings.mode == "vector":
        result = _run_vector(
            image, source, destination, settings, report, cancelled, warnings
        )
    else:
        result = _run_upscale(
            image, source, destination, settings, report, cancelled, warnings
        )

    result.elapsed = time.monotonic() - started
    result.file_size = destination.stat().st_size if destination.exists() else 0

    if settings.validate:
        report(0.97, "Validating EPS")
        ok, message = validate_eps(destination)
        if ok is None:
            # Could not check. That is not a problem with the file, so it must
            # not be reported as one.
            result.validated = False
            result.validation_note = message
        else:
            result.validated = ok
            if not ok:
                warnings.append(f"EPS validation failed: {message}")
    result.warnings = warnings

    report(1.0, "Done")
    return result


def _run_upscale(
    image: Image.Image,
    source: Path,
    destination: Path,
    settings: JobSettings,
    report: ProgressFn,
    cancelled: CancelFn,
    warnings: list[str],
) -> JobResult:
    spec = settings.spec
    target_px = spec.target_px

    current_dpi = spec.effective_dpi(image.size)
    if current_dpi >= spec.dpi:
        warnings.append(
            f"Source already provides {current_dpi:.0f} DPI at this size; "
            "no upscaling was needed."
        )

    upscaler = _build_upscaler(settings)
    if upscaler.name == "lanczos" and settings.upscaler == "auto":
        warnings.append(
            "Real-ESRGAN is not installed, so Lanczos resampling was used "
            "instead. Run 'python -m build_tools.fetch_vendor' to enable AI "
            "upscaling."
        )

    report(0.05, "Planning upscale")
    upscaled, plan = upscaler.run(
        image,
        target_px,
        model=settings.upscale_model,
        progress=_stage(report, 0.05, 0.70),
    )

    if cancelled():
        raise CancelledError()

    report(0.72, f"Converting to {settings.color_mode.upper()}")
    converted, warning = convert_color(
        upscaled,
        settings.color_mode,
        cmyk_profile=settings.cmyk_profile,
        intent=settings.rendering_intent,
    )
    if warning:
        warnings.append(warning)

    if cancelled():
        raise CancelledError()

    report(0.80, "Writing EPS")
    write_raster_eps(
        converted,
        destination,
        spec,
        title=source.stem,
        encoding=settings.encoding,
        jpeg_quality=settings.jpeg_quality,
    )

    return JobResult(
        source=source,
        output=destination,
        mode="upscale",
        spec=spec,
        source_px=image.size,
        output_px=converted.size,
        effective_dpi=spec.effective_dpi(converted.size),
        elapsed=0.0,
        engine=upscaler.name,
        plan=plan,
    )


def _run_vector(
    image: Image.Image,
    source: Path,
    destination: Path,
    settings: JobSettings,
    report: ProgressFn,
    cancelled: CancelFn,
    warnings: list[str],
) -> JobResult:
    spec = settings.spec

    traced = trace(image, settings.trace, progress=_stage(report, 0.05, 0.75))

    if cancelled():
        raise CancelledError()

    if settings.color_mode == "cmyk":
        warnings.append(
            "Vector output is written in RGB. CMYK separation of vector "
            "artwork is best done in Illustrator or by the RIP, where spot "
            "colours and overprint can be set correctly."
        )

    source_aspect = traced.size[0] / traced.size[1]
    if abs(source_aspect - spec.aspect) > 0.01:
        warnings.append(
            f"Artwork aspect ratio ({source_aspect:.3f}) does not match the "
            f"print size ({spec.aspect:.3f}); the output will be stretched."
        )

    report(0.80, "Writing vector EPS")
    write_vector_eps(
        traced.paths,
        destination,
        spec,
        traced.size,
        title=source.stem,
        background=settings.trace.background,
    )

    return JobResult(
        source=source,
        output=destination,
        mode="vector",
        spec=spec,
        source_px=image.size,
        output_px=None,
        effective_dpi=float("inf"),
        elapsed=0.0,
        engine=traced.engine,
        path_count=traced.path_count,
    )


# --------------------------------------------------------------------------
# Batch
# --------------------------------------------------------------------------


def process_batch(
    sources: list[Path],
    output_dir: str | Path,
    settings: JobSettings,
    *,
    progress: ProgressFn | None = None,
    on_result: Callable[[Path, JobResult | PrintReadyError], None] | None = None,
    is_cancelled: CancelFn | None = None,
    keep_aspect: bool = True,
) -> tuple[list[JobResult], list[tuple[Path, PrintReadyError]]]:
    """Process many images with one set of settings.

    One failure never aborts the run -- each file's outcome is recorded and the
    batch continues, which is what you want when a folder of 200 files has three
    corrupt ones in it.

    Args:
        keep_aspect: When true, each image's print size is adjusted to preserve
            its own aspect ratio, anchored on the spec's width. Mixed-orientation
            folders would otherwise all be stretched to one shape.
    """
    report = progress or _noop
    cancelled = is_cancelled or _never
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    results: list[JobResult] = []
    failures: list[tuple[Path, PrintReadyError]] = []
    total = max(len(sources), 1)

    for index, source in enumerate(sources):
        if cancelled():
            raise CancelledError()

        base = index / total
        span = 1.0 / total
        report(base, f"[{index + 1}/{len(sources)}] {source.name}")

        item_settings = settings
        if keep_aspect:
            item_settings = _fit_spec_to_image(settings, source)

        destination = output_dir / f"{source.stem}.eps"
        try:
            result = process_image(
                source,
                destination,
                item_settings,
                progress=_stage(report, base, base + span),
                is_cancelled=cancelled,
            )
            results.append(result)
            if on_result:
                on_result(source, result)
        except CancelledError:
            raise
        except PrintReadyError as error:
            failures.append((source, error))
            if on_result:
                on_result(source, error)

    report(1.0, f"Batch complete: {len(results)} succeeded, {len(failures)} failed")
    return results, failures


def _fit_spec_to_image(settings: JobSettings, source: Path) -> JobSettings:
    """Adjust the spec's height so this image is not stretched."""
    try:
        with Image.open(source) as probe:
            width, height = probe.size
    except Exception:
        return settings
    if not width or not height:
        return settings

    spec = settings.spec
    if abs(width / height - spec.aspect) < 0.005:
        return settings
    adjusted = replace(spec, height=spec.width * height / width)
    return replace(settings, spec=adjusted)


# --------------------------------------------------------------------------
# Preview + validation
# --------------------------------------------------------------------------


def make_preview(
    source: str | Path,
    settings: JobSettings,
    *,
    max_side: int = 900,
    progress: ProgressFn | None = None,
) -> tuple[Image.Image, Image.Image, str]:
    """Produce a fast before/after pair for the UI.

    Processing happens on a crop, not the full image, so the preview returns in
    a second or two rather than minutes. Returns ``(before, after, note)``.
    """
    report = progress or _noop
    image = imageio.load_image(source)

    # Sample a centre crop at the scale the real job would use, so the preview
    # shows genuine per-pixel quality rather than a shrunken approximation.
    scale = settings.spec.scale_needed(image.size)
    crop_side = max(64, min(min(image.size), int(max_side / max(scale, 1.0)) or 64))
    left = (image.width - crop_side) // 2
    top = (image.height - crop_side) // 2
    crop = image.crop((left, top, left + crop_side, top + crop_side))

    before = crop.resize((max_side, max_side), Image.Resampling.NEAREST)

    if settings.mode == "vector":
        traced = trace(crop, settings.trace, progress=_stage(report, 0.1, 0.8))
        after = _rasterise_paths(traced.paths, traced.size, max_side)
        note = f"{traced.engine}: {traced.path_count:,} paths (vector, infinite DPI)"
    else:
        upscaler = _build_upscaler(settings)
        upscaled, plan = upscaler.run(
            crop,
            (max_side, max_side),
            model=settings.upscale_model,
            progress=_stage(report, 0.1, 0.9),
        )
        after = upscaled
        note = f"{upscaler.name}: {plan.describe()}"

    report(1.0, "Preview ready")
    return before, after, note


def _rasterise_paths(
    paths: list[TracedPath],
    size: tuple[float, float],
    side: int,
) -> Image.Image:
    """Render traced paths for on-screen preview via Ghostscript if available.

    Falls back to a plain message-free white image if Ghostscript is absent --
    the preview is a convenience, never a hard requirement.
    """
    spec = PrintSpec(width=side / 72, height=side / 72, dpi=72, unit="in")
    with tempfile.TemporaryDirectory(prefix="printready-preview-") as workdir:
        eps = Path(workdir) / "preview.eps"
        write_vector_eps(paths, eps, spec, size, title="preview", background=(1, 1, 1))
        rendered = render_eps(eps, dpi=72)
        if rendered is not None:
            return rendered.resize((side, side), Image.Resampling.LANCZOS)
    return Image.new("RGB", (side, side), (255, 255, 255))


def render_eps(path: str | Path, dpi: int = 72) -> Image.Image | None:
    """Rasterise an EPS with Ghostscript. Returns ``None`` if unavailable."""
    binary = ghostscript_path()
    if not binary:
        return None
    path = Path(path)
    with tempfile.TemporaryDirectory(prefix="printready-render-") as workdir:
        target = Path(workdir) / "out.png"
        command = [
            binary,
            "-dNOPAUSE", "-dBATCH", "-dSAFER", "-dQUIET",
            "-sDEVICE=png16m",
            f"-r{dpi}",
            "-dEPSCrop",
            f"-sOutputFile={target}",
            str(path),
        ]
        try:
            completed = subprocess.run(
                command, capture_output=True, text=True, timeout=300, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if completed.returncode != 0 or not target.exists():
            return None
        with Image.open(target) as rendered:
            return rendered.convert("RGB").copy()


def validate_eps(path: str | Path) -> tuple[bool | None, str]:
    """Check that Ghostscript can parse the file without errors.

    This is the closest thing to "will the print shop's RIP accept it" that can
    be checked locally.

    Returns:
        ``(True, "ok")`` if it parses, ``(False, reason)`` if it does not, and
        ``(None, reason)`` if the check could not be run at all. The third case
        matters: "we could not check this" is not a defect in the file, and
        reporting it as a failure would send users chasing a problem that does
        not exist.
    """
    path = Path(path)
    if not path.exists():
        return False, "output file was not written"

    try:
        binary = require_ghostscript()
    except PrintReadyError:
        return None, "Ghostscript is not installed, so the file was not checked"

    command = [
        binary,
        "-dNOPAUSE", "-dBATCH", "-dSAFER",
        "-sDEVICE=nullpage",
        str(path),
    ]
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=600, check=False
        )
    except subprocess.TimeoutExpired:
        return False, "Ghostscript timed out parsing the file"
    except OSError as exc:
        return False, f"could not run Ghostscript: {exc}"

    output = f"{completed.stdout}\n{completed.stderr}"
    if completed.returncode != 0:
        detail = output.strip().splitlines()
        tail = " / ".join(line.strip() for line in detail[-3:] if line.strip())
        return False, tail or f"Ghostscript exited {completed.returncode}"
    if "Error" in output or "error" in output.lower() and "Unrecoverable" in output:
        return False, output.strip()[:200]
    return True, "ok"
