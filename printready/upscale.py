"""Super-resolution upscaling.

Two interchangeable backends sit behind :class:`Upscaler`:

* :class:`RealESRGANBackend` drives the ``realesrgan-ncnn-vulkan`` binary, which
  runs the Real-ESRGAN network on the GPU (Metal on macOS, Vulkan on Windows)
  with no PyTorch anywhere in the dependency tree.
* :class:`LanczosBackend` is the always-available fallback: high quality
  resampling, no invention of detail.

The network has a fixed 4x scale, so reaching an arbitrary target means applying
it enough times to overshoot and then resampling down to the exact pixel count.
Downsampling a super-resolved image is cheap and looks better than stopping
short.
"""

from __future__ import annotations

import math
import re
import subprocess
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Protocol

from PIL import Image

from .errors import ConversionError, ImageTooLargeError
from .tools import realesrgan_models_dir, realesrgan_path

ProgressFn = Callable[[float, str], None]

#: Model name -> (ncnn model file stem, native scale, human label).
#: These are the models shipped in the realesrgan-ncnn-vulkan release; see
#: ``build_tools/fetch_vendor.py``.
MODELS: dict[str, tuple[str, int, str]] = {
    "general": ("realesrgan-x4plus", 4, "General purpose (photos, AI art)"),
    "anime": ("realesrgan-x4plus-anime", 4, "Anime / illustration / flat shading"),
    "illustration": (
        "realesr-animevideov3-x4",
        4,
        "Illustration, fast (clean lines, less texture invention)",
    ),
}

DEFAULT_MODEL = "general"

#: Never run more than this many network passes -- 4^3 = 64x is already absurd.
MAX_PASSES = 3

#: Intermediate images above this are refused before we try to allocate them.
MAX_INTERMEDIATE_PIXELS = 800_000_000


def _noop(_fraction: float, _message: str) -> None:
    return None


@dataclass(frozen=True)
class UpscalePlan:
    """How to get from ``source`` to ``target``."""

    source_px: tuple[int, int]
    target_px: tuple[int, int]
    passes: int
    native_scale: int
    final_resample: bool
    backend: str = "realesrgan"

    @property
    def intermediate_px(self) -> tuple[int, int]:
        factor = self.native_scale**self.passes
        return (self.source_px[0] * factor, self.source_px[1] * factor)

    def describe(self) -> str:
        if self.passes == 0:
            direction = "downsample" if self._shrinking else "resample"
            return (
                f"{direction} {self._fmt(self.source_px)} -> "
                f"{self._fmt(self.target_px)}"
            )
        return (
            f"{self.passes}x {self.backend} {self.native_scale}x pass"
            f"{'es' if self.passes > 1 else ''} "
            f"{self._fmt(self.source_px)} -> {self._fmt(self.intermediate_px)}"
            + (
                f", then resample -> {self._fmt(self.target_px)}"
                if self.final_resample
                else ""
            )
        )

    @property
    def _shrinking(self) -> bool:
        return self.target_px[0] < self.source_px[0]

    @staticmethod
    def _fmt(size: tuple[int, int]) -> str:
        return f"{size[0]:,}x{size[1]:,}"


def plan_upscale(
    source_px: tuple[int, int], target_px: tuple[int, int], native_scale: int = 4
) -> UpscalePlan:
    """Work out how many network passes are needed, before doing any work."""
    scale = max(target_px[0] / source_px[0], target_px[1] / source_px[1])
    if scale <= 1.0:
        passes = 0
    else:
        passes = min(MAX_PASSES, math.ceil(math.log(scale, native_scale)))
        # log() edge cases at exact powers; make sure we really cover the target.
        while native_scale**passes < scale and passes < MAX_PASSES:
            passes += 1

    factor = native_scale**passes
    reached = (source_px[0] * factor, source_px[1] * factor)
    return UpscalePlan(
        source_px=source_px,
        target_px=target_px,
        passes=passes,
        native_scale=native_scale,
        final_resample=reached != target_px,
    )


class Backend(Protocol):
    name: str
    #: True when the backend can hit any target size in one step, so the
    #: overshoot-then-downsample strategy is unnecessary.
    arbitrary_scale: bool

    def available(self) -> bool: ...

    def upscale(
        self, image: Image.Image, model: str, progress: ProgressFn
    ) -> Image.Image: ...


class LanczosBackend:
    """Plain high-quality resampling. Always available, invents nothing."""

    name = "lanczos"
    arbitrary_scale = True

    def available(self) -> bool:
        return True

    def upscale(
        self, image: Image.Image, model: str, progress: ProgressFn
    ) -> Image.Image:
        progress(0.5, "Resampling (Lanczos)")
        width, height = image.size
        return image.resize((width * 4, height * 4), Image.Resampling.LANCZOS)


class RealESRGANBackend:
    """Drives ``realesrgan-ncnn-vulkan`` as a subprocess."""

    name = "realesrgan"
    arbitrary_scale = False

    def __init__(self, binary: str | None = None, timeout: int = 3600) -> None:
        self._binary = binary or realesrgan_path()
        self._timeout = timeout

    def available(self) -> bool:
        return bool(self._binary) and Path(self._binary).exists()

    def upscale(
        self, image: Image.Image, model: str, progress: ProgressFn
    ) -> Image.Image:
        if not self.available():
            raise ConversionError(
                "Real-ESRGAN binary is not available.",
                "Run 'python -m build_tools.fetch_vendor' to download it, or "
                "switch the upscaler to Lanczos.",
            )
        model_stem, scale, _ = MODELS.get(model, MODELS[DEFAULT_MODEL])

        models_dir = realesrgan_models_dir()
        if models_dir and not (models_dir / f"{model_stem}.param").exists():
            installed = sorted(p.stem for p in models_dir.glob("*.param"))
            raise ConversionError(
                f"Model {model_stem!r} is not installed in {models_dir}.",
                "Installed models: "
                + (", ".join(installed) or "none")
                + "\n\nRe-run 'python -m build_tools.fetch_vendor' to restore the "
                "full model set.",
            )

        with tempfile.TemporaryDirectory(prefix="printready-") as workdir:
            source = Path(workdir) / "in.png"
            result = Path(workdir) / "out.png"
            # The binary reads PNG/JPG only; PNG keeps the pass lossless.
            image.convert("RGB").save(source, format="PNG", compress_level=1)

            command = [
                self._binary,
                "-i", str(source),
                "-o", str(result),
                "-n", model_stem,
                "-s", str(scale),
                "-f", "png",
            ]
            if models_dir:
                command += ["-m", str(models_dir)]

            progress(0.1, f"Real-ESRGAN {scale}x ({model})")
            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=self._timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ConversionError(
                    f"Real-ESRGAN timed out after {self._timeout} seconds.",
                    "The image may be too large for a single pass. Try a lower "
                    "target DPI, or switch to Lanczos resampling.",
                ) from exc
            except OSError as exc:
                import sys as _sys

                if _sys.platform == "darwin":
                    remedy = (
                        "The bundled binary may be missing execute permission, "
                        "or be blocked by macOS Gatekeeper. Try:\n"
                        f"    xattr -dr com.apple.quarantine '{self._binary}'\n"
                        f"    chmod +x '{self._binary}'"
                    )
                elif _sys.platform == "win32":
                    remedy = (
                        "Windows may have blocked the downloaded binary, or the "
                        "Visual C++ runtime may be missing. Right-click\n"
                        f"    {self._binary}\n"
                        "choose Properties, and tick 'Unblock' if it is offered. "
                        "If that does not help, install the Microsoft Visual C++ "
                        "Redistributable, or switch the upscaler to Lanczos."
                    )
                else:
                    remedy = (
                        "The binary may be missing execute permission. Try:\n"
                        f"    chmod +x '{self._binary}'"
                    )
                raise ConversionError(
                    f"Could not run the Real-ESRGAN binary: {exc}", remedy
                ) from exc

            if completed.returncode != 0 or not result.exists():
                detail = (completed.stderr or completed.stdout or "").strip()
                raise ConversionError(
                    "Real-ESRGAN failed to upscale the image."
                    + (f"\n\nTool output:\n{detail[:800]}" if detail else ""),
                    "This is most often a GPU/driver problem. Switch the "
                    "upscaler to Lanczos to continue without GPU acceleration.",
                )

            progress(0.9, "Reading upscaled result")
            with Image.open(result) as produced:
                return produced.convert("RGB").copy()


@dataclass
class SelfTestResult:
    """Outcome of actually running the upscaler once."""

    ok: bool
    device: str = ""
    message: str = ""
    remedy: str = ""
    seconds: float = 0.0


#: ncnn announces each Vulkan device as e.g. "[0 NVIDIA GeForce RTX 3060]".
_DEVICE_RE = re.compile(r"^\[(\d+)\s+(.+?)\]", re.MULTILINE)


def self_test(timeout: int = 180) -> SelfTestResult:
    """Run a real 4x upscale on a tiny image to prove the GPU path works.

    Checking that the binary exists proves nothing about whether it can run:
    Real-ESRGAN needs a Vulkan-capable GPU driver, and the usual failure is at
    execution time, not on disk. This runs the network for real and reports the
    device it used.
    """
    import time

    binary = realesrgan_path()
    if not binary:
        return SelfTestResult(
            ok=False,
            message="Real-ESRGAN binary is not installed.",
            remedy="Run 'python -m build_tools.fetch_vendor' to download it.",
        )

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="printready-selftest-") as workdir:
        source = Path(workdir) / "in.png"
        result = Path(workdir) / "out.png"
        # 32x32 keeps the test near-instant while still exercising the GPU.
        Image.new("RGB", (32, 32), (120, 90, 200)).save(source)

        command = [binary, "-i", str(source), "-o", str(result),
                   "-n", MODELS[DEFAULT_MODEL][0], "-s", "4", "-f", "png"]
        models_dir = realesrgan_models_dir()
        if models_dir:
            command += ["-m", str(models_dir)]

        try:
            completed = subprocess.run(
                command, capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired:
            return SelfTestResult(
                ok=False,
                message=f"Real-ESRGAN did not finish within {timeout}s.",
                remedy="The GPU driver may be hanging. Set the upscaler to "
                "Lanczos to work without GPU acceleration.",
                seconds=time.monotonic() - started,
            )
        except OSError as exc:
            return SelfTestResult(
                ok=False,
                message=f"Could not launch Real-ESRGAN: {exc}",
                remedy="The file may be blocked or missing execute permission.",
                seconds=time.monotonic() - started,
            )

        output = f"{completed.stdout}\n{completed.stderr}"
        devices = [name.strip() for _, name in _DEVICE_RE.findall(output)]
        device = devices[0] if devices else ""
        elapsed = time.monotonic() - started

        if completed.returncode != 0 or not result.exists():
            detail = output.strip().splitlines()
            tail = " / ".join(line.strip() for line in detail[-3:] if line.strip())
            return SelfTestResult(
                ok=False,
                device=device,
                message=f"Real-ESRGAN ran but failed: {tail[:300]}",
                remedy="This is almost always a GPU or driver problem. Update "
                "your graphics driver, or set the upscaler to Lanczos -- "
                "PrintReady still works, using high-quality resampling instead "
                "of the AI model.",
                seconds=elapsed,
            )

        with Image.open(result) as produced:
            size = produced.size
        if size != (128, 128):
            return SelfTestResult(
                ok=False,
                device=device,
                message=f"Expected a 128x128 result, got {size[0]}x{size[1]}.",
                remedy="The bundled model may be damaged. Re-run "
                "'python -m build_tools.fetch_vendor'.",
                seconds=elapsed,
            )

        return SelfTestResult(
            ok=True,
            device=device or "unknown device",
            message="AI upscaling works on this machine.",
            seconds=elapsed,
        )


class Upscaler:
    """Runs a backend enough times to reach the target pixel dimensions."""

    def __init__(self, backend: Backend | None = None) -> None:
        if backend is None:
            candidate = RealESRGANBackend()
            backend = candidate if candidate.available() else LanczosBackend()
        self.backend = backend

    @property
    def name(self) -> str:
        return self.backend.name

    def run(
        self,
        image: Image.Image,
        target_px: tuple[int, int],
        *,
        model: str = DEFAULT_MODEL,
        progress: ProgressFn | None = None,
    ) -> tuple[Image.Image, UpscalePlan]:
        """Upscale ``image`` to exactly ``target_px``.

        Returns the result and the plan that produced it, so callers can report
        what actually happened.
        """
        report = progress or _noop
        if model not in MODELS:
            raise ConversionError(
                f"Unknown upscale model {model!r}.",
                f"Available models: {', '.join(sorted(MODELS))}.",
            )

        plan = plan_upscale(image.size, target_px)
        if getattr(self.backend, "arbitrary_scale", False):
            # A plain resampler gains nothing from overshooting to 4^n and
            # coming back down -- it is the same filter either way, just slower
            # and more memory-hungry.
            plan = replace(plan, passes=0, final_resample=True)
        plan = replace(plan, backend=self.backend.name)

        intermediate = plan.intermediate_px
        if intermediate[0] * intermediate[1] > MAX_INTERMEDIATE_PIXELS:
            raise ImageTooLargeError(
                f"Upscaling would produce a {intermediate[0]:,} x {intermediate[1]:,} px "
                "intermediate image, which will not fit in memory.",
                "Lower the target DPI or the print size. Large-format prints "
                "are normally output at 100-150 DPI, not 300.",
            )

        current = image
        for index in range(plan.passes):
            base = index / max(plan.passes, 1)
            span = 1.0 / max(plan.passes, 1)

            def step(fraction: float, message: str, _b=base, _s=span) -> None:
                report(_b + fraction * _s, f"Pass {index + 1}/{plan.passes}: {message}")

            current = self.backend.upscale(current, model, step)

        if current.size != target_px:
            report(0.95, f"Resampling to exact {target_px[0]:,} x {target_px[1]:,} px")
            resample = (
                Image.Resampling.LANCZOS
                if target_px[0] <= current.size[0]
                else Image.Resampling.BICUBIC
            )
            current = current.resize(target_px, resample)

        report(1.0, "Upscale complete")
        return current, plan
