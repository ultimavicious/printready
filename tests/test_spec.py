"""Print specification arithmetic."""

from __future__ import annotations

import pytest

from printready.errors import SpecError
from printready.spec import PrintSpec


class TestPixelMath:
    def test_inches_to_pixels(self):
        spec = PrintSpec(width=96, height=48, dpi=150, unit="in")
        assert spec.target_px == (14_400, 7_200)

    def test_centimetres_to_pixels(self):
        spec = PrintSpec(width=2.54, height=5.08, dpi=100, unit="cm")
        assert spec.target_px == (100, 200)

    def test_millimetres_to_pixels(self):
        spec = PrintSpec(width=25.4, height=25.4, dpi=300, unit="mm")
        assert spec.target_px == (300, 300)

    def test_pixels_round_up(self):
        # 10.5 in at 10 DPI is 105 exactly; 10.55 must not silently lose data.
        spec = PrintSpec(width=10.55, height=1, dpi=10, unit="in")
        assert spec.target_px[0] == 106

    def test_points_are_seventy_two_per_inch(self):
        spec = PrintSpec(width=1, height=2, dpi=150, unit="in")
        assert spec.width_pt == pytest.approx(72.0)
        assert spec.height_pt == pytest.approx(144.0)

    def test_points_from_centimetres(self):
        spec = PrintSpec(width=2.54, height=2.54, dpi=150, unit="cm")
        assert spec.width_pt == pytest.approx(72.0)


class TestValidation:
    @pytest.mark.parametrize("width,height", [(0, 10), (-5, 10), (10, 0), (10, -1)])
    def test_rejects_non_positive_size(self, width, height):
        with pytest.raises(SpecError):
            PrintSpec(width=width, height=height)

    @pytest.mark.parametrize("dpi", [0, -150])
    def test_rejects_non_positive_dpi(self, dpi):
        with pytest.raises(SpecError):
            PrintSpec(width=10, height=10, dpi=dpi)

    def test_rejects_unknown_unit(self):
        with pytest.raises(SpecError):
            PrintSpec(width=10, height=10, unit="furlong")

    def test_errors_carry_a_remedy(self):
        with pytest.raises(SpecError) as info:
            PrintSpec(width=-1, height=10)
        assert info.value.remedy

    def test_accepts_a_large_but_real_banner(self):
        # 10 ft x 10 ft at 150 DPI: big, but a real job.
        PrintSpec(width=120, height=120, dpi=150).validate_output_size()

    @pytest.mark.parametrize(
        "width,height",
        [(96, 48), (120, 48), (33, 80), (24, 36)],
    )
    def test_accepts_professional_300_dpi_work(self, width, height):
        """Print shops routinely work at 300 DPI. A 10 ft banner at 300 is
        518 MP -- the guard must not refuse ordinary professional jobs."""
        PrintSpec(width=width, height=height, dpi=300).validate_output_size()

    def test_rejects_absurd_output(self):
        spec = PrintSpec(width=600, height=600, dpi=600)
        with pytest.raises(SpecError) as info:
            spec.validate_output_size()
        assert "above the current limit" in str(info.value)

    def test_oversize_error_suggests_a_dpi_that_fits(self):
        spec = PrintSpec(width=240, height=120, dpi=300)
        with pytest.raises(SpecError) as info:
            spec.validate_output_size()
        remedy = info.value.remedy
        assert "lower the DPI to about" in remedy
        assert "--max-pixels" in remedy

    def test_limit_can_be_raised_by_argument(self):
        spec = PrintSpec(width=240, height=120, dpi=300)  # 2,592 MP
        with pytest.raises(SpecError):
            spec.validate_output_size()
        spec.validate_output_size(limit=3_000_000_000)

    def test_limit_can_be_raised_by_environment(self, monkeypatch):
        spec = PrintSpec(width=240, height=120, dpi=300)
        monkeypatch.setenv("PRINTREADY_MAX_PIXELS", "3000")
        spec.validate_output_size()

    def test_bad_environment_value_falls_back_to_default(self, monkeypatch):
        monkeypatch.setenv("PRINTREADY_MAX_PIXELS", "not-a-number")
        PrintSpec(width=96, height=48, dpi=300).validate_output_size()
        with pytest.raises(SpecError):
            PrintSpec(width=600, height=600, dpi=600).validate_output_size()


class TestPlanning:
    def test_scale_needed_uses_larger_axis(self):
        spec = PrintSpec(width=10, height=10, dpi=100)  # 1000 x 1000
        # Source is wide and short: height needs the bigger jump.
        assert spec.scale_needed((500, 100)) == pytest.approx(10.0)

    def test_scale_below_one_when_source_is_ample(self):
        spec = PrintSpec(width=10, height=10, dpi=100)
        assert spec.scale_needed((4000, 4000)) == pytest.approx(0.25)

    def test_effective_dpi(self):
        spec = PrintSpec(width=10, height=10, dpi=300)
        assert spec.effective_dpi((1000, 1000)) == pytest.approx(100.0)

    def test_effective_dpi_uses_worst_axis(self):
        spec = PrintSpec(width=10, height=10, dpi=300)
        assert spec.effective_dpi((3000, 500)) == pytest.approx(50.0)

    def test_zero_source_rejected(self):
        spec = PrintSpec(width=10, height=10)
        with pytest.raises(SpecError):
            spec.scale_needed((0, 100))

    def test_describe_is_human_readable(self):
        text = PrintSpec(width=96, height=48, dpi=150).describe()
        assert "96 x 48 in" in text and "14,400 x 7,200 px" in text

    def test_spec_is_hashable_and_frozen(self):
        spec = PrintSpec(width=1, height=1)
        assert hash(spec)
        with pytest.raises(Exception):
            spec.width = 5  # type: ignore[misc]
