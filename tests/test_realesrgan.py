"""Integration tests that run the actual Real-ESRGAN network.

Marked ``slow`` because each pass invokes the GPU: run with ``-m slow`` to
include them, or ``-m "not slow"`` to skip. They skip automatically when the
binary has not been fetched.
"""

from __future__ import annotations

import pytest
from PIL import Image

from printready.pipeline import JobSettings, process_image
from printready.spec import PrintSpec
from printready.tools import realesrgan_path
from printready.upscale import MODELS, RealESRGANBackend, Upscaler

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        realesrgan_path() is None,
        reason="Real-ESRGAN binary not fetched (python -m build_tools.fetch_vendor)",
    ),
]


def test_backend_reports_available():
    assert RealESRGANBackend().available()


def test_single_pass_quadruples_size(photo):
    result = RealESRGANBackend().upscale(photo, "general", lambda f, m: None)
    assert result.size == (photo.width * 4, photo.height * 4)
    assert result.mode == "RGB"


def test_upscaler_hits_exact_target(photo):
    upscaler = Upscaler(RealESRGANBackend())
    result, plan = upscaler.run(photo, (200, 150))
    assert result.size == (200, 150)
    assert plan.backend == "realesrgan"
    assert plan.passes >= 1


@pytest.mark.parametrize("model", sorted(MODELS))
def test_every_shipped_model_runs(photo, model):
    result = RealESRGANBackend().upscale(photo, model, lambda f, m: None)
    assert result.size == (photo.width * 4, photo.height * 4)


def test_rejects_unknown_model(photo):
    from printready.errors import ConversionError

    upscaler = Upscaler(RealESRGANBackend())
    with pytest.raises(ConversionError) as info:
        upscaler.run(photo, (100, 100), model="nonexistent")
    assert "Available models" in info.value.remedy


def test_adds_real_detail_not_just_pixels(photo):
    """Super-resolution should differ measurably from plain interpolation."""
    import numpy as np

    upscaled = RealESRGANBackend().upscale(photo, "general", lambda f, m: None)
    interpolated = photo.resize(upscaled.size, Image.Resampling.LANCZOS)

    a = np.asarray(upscaled, dtype=np.float32)
    b = np.asarray(interpolated, dtype=np.float32)
    assert np.abs(a - b).mean() > 1.0, "output is indistinguishable from Lanczos"


def test_full_pipeline_with_real_model(photo_file, tmp_path):
    settings = JobSettings(
        spec=PrintSpec(4, 3, dpi=100),
        upscaler="realesrgan",
        validate=True,
    )
    result = process_image(photo_file, tmp_path / "o.eps", settings)
    assert result.engine == "realesrgan"
    assert result.output_px == (400, 300)
    assert result.validated, result.warnings


class TestSelfTest:
    """`doctor --test` is how a remote, non-technical user proves the AI works."""

    def test_reports_success_and_a_device(self):
        from printready.upscale import self_test

        outcome = self_test()
        assert outcome.ok, f"{outcome.message} / {outcome.remedy}"
        assert outcome.device, "should name the GPU it ran on"
        assert outcome.seconds > 0

    def test_reports_failure_when_binary_is_missing(self, monkeypatch):
        from printready import upscale

        monkeypatch.setattr(upscale, "realesrgan_path", lambda: None)
        outcome = upscale.self_test()
        assert not outcome.ok
        assert outcome.remedy
