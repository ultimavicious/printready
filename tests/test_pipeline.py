"""End-to-end pipeline, image loading, colour conversion and upscale planning."""

from __future__ import annotations

import pytest
from PIL import Image

from printready import imageio
from printready.color import naive_cmyk
from printready.errors import ImageTooLargeError, SpecError, UnsupportedFormatError
from printready.pipeline import JobSettings, process_batch, process_image
from printready.spec import PrintSpec
from printready.upscale import LanczosBackend, Upscaler, plan_upscale
from printready.vectorize import TraceSettings, parse_svg_paths, parse_transform

from conftest import needs_ghostscript, needs_vtracer


def fast_upscale_settings(**kwargs) -> JobSettings:
    """Lanczos keeps the suite fast; Real-ESRGAN is exercised separately."""
    kwargs.setdefault("spec", PrintSpec(4, 3, dpi=64))
    kwargs.setdefault("upscaler", "lanczos")
    kwargs.setdefault("validate", False)
    return JobSettings(**kwargs)


class TestImageLoading:
    def test_loads_png(self, photo_file):
        assert imageio.load_image(photo_file).size == (64, 48)

    @pytest.mark.parametrize("suffix", [".png", ".jpg", ".webp", ".tiff", ".bmp"])
    def test_round_trips_every_supported_format(self, tmp_path, photo, suffix):
        path = tmp_path / f"img{suffix}"
        photo.save(path)
        loaded = imageio.load_image(path)
        assert loaded.size == (64, 48)
        assert loaded.mode in ("RGB", "L", "CMYK")

    def test_rejects_unsupported_extension(self, tmp_path):
        path = tmp_path / "notes.pdf"
        path.write_bytes(b"%PDF-1.4")
        with pytest.raises(UnsupportedFormatError) as info:
            imageio.load_image(path)
        assert "PDF" in info.value.remedy

    def test_rejects_missing_file(self, tmp_path):
        with pytest.raises(UnsupportedFormatError):
            imageio.load_image(tmp_path / "nope.png")

    def test_rejects_corrupt_file(self, tmp_path):
        path = tmp_path / "broken.png"
        path.write_bytes(b"this is definitely not a png")
        with pytest.raises(UnsupportedFormatError) as info:
            imageio.load_image(path)
        assert info.value.remedy

    def test_flattens_alpha_onto_white(self, tmp_path):
        image = Image.new("RGBA", (8, 8), (255, 0, 0, 0))
        path = tmp_path / "t.png"
        image.save(path)
        loaded = imageio.load_image(path)
        assert loaded.mode == "RGB"
        assert loaded.getpixel((0, 0)) == (255, 255, 255)

    def test_converts_palette_images(self, tmp_path, photo):
        path = tmp_path / "p.png"
        photo.convert("P").save(path)
        assert imageio.load_image(path).mode == "RGB"

    def test_converts_bilevel_to_gray(self, tmp_path, photo):
        path = tmp_path / "b.png"
        photo.convert("1").save(path)
        assert imageio.load_image(path).mode == "L"

    def test_rescales_sixteen_bit(self):
        source = Image.new("I;16", (4, 4))
        source.putdata([0, 1000, 30000, 65535] * 4)
        result = imageio.normalise_mode(source)
        assert result.mode == "L"
        assert result.getpixel((0, 0)) == 0
        assert result.getpixel((3, 0)) == 255

    def test_iter_images_sorted_and_filtered(self, tmp_path, photo):
        for name in ("b.png", "a.png", "c.txt"):
            (tmp_path / name).write_bytes(b"x")
        photo.save(tmp_path / "a.png")
        photo.save(tmp_path / "b.png")
        found = imageio.iter_images(tmp_path)
        assert [p.name for p in found] == ["a.png", "b.png"]

    def test_iter_images_rejects_a_file(self, photo_file):
        with pytest.raises(UnsupportedFormatError):
            imageio.iter_images(photo_file)


class TestUpscalePlanning:
    def test_no_passes_when_source_is_ample(self):
        plan = plan_upscale((4000, 4000), (1000, 1000))
        assert plan.passes == 0
        assert plan.final_resample

    def test_single_pass_for_moderate_enlargement(self):
        plan = plan_upscale((100, 100), (300, 300))
        assert plan.passes == 1
        assert plan.intermediate_px == (400, 400)

    def test_two_passes_when_one_is_not_enough(self):
        plan = plan_upscale((100, 100), (500, 500))
        assert plan.passes == 2
        assert plan.intermediate_px == (1600, 1600)

    def test_exact_power_of_four_needs_no_resample(self):
        plan = plan_upscale((100, 100), (400, 400))
        assert plan.passes == 1
        assert not plan.final_resample

    def test_passes_are_capped(self):
        plan = plan_upscale((10, 10), (100_000, 100_000))
        assert plan.passes == 3

    def test_plan_always_covers_the_target(self):
        for source in [(37, 91), (100, 100), (640, 480)]:
            for target in [(500, 500), (1920, 1080), (4000, 3000)]:
                plan = plan_upscale(source, target)
                reached = plan.intermediate_px
                if plan.passes < 3:
                    assert reached[0] >= target[0] or reached[1] >= target[1]

    def test_lanczos_skips_the_overshoot(self, photo):
        upscaler = Upscaler(LanczosBackend())
        result, plan = upscaler.run(photo, (256, 192))
        assert plan.passes == 0
        assert plan.backend == "lanczos"
        assert result.size == (256, 192)

    def test_result_hits_target_exactly(self, photo):
        upscaler = Upscaler(LanczosBackend())
        result, _ = upscaler.run(photo, (317, 211))
        assert result.size == (317, 211)

    def test_refuses_impossible_intermediate(self, photo):
        upscaler = Upscaler()
        upscaler.backend = type(
            "Fake", (), {"name": "fake", "arbitrary_scale": False,
                         "available": lambda self: True,
                         "upscale": lambda self, i, m, p: i}
        )()
        with pytest.raises(ImageTooLargeError):
            upscaler.run(Image.new("RGB", (20000, 20000)), (80000, 80000))


class TestColour:
    def test_naive_cmyk_shape_and_mode(self, photo):
        result = naive_cmyk(photo)
        assert result.mode == "CMYK"
        assert result.size == photo.size

    def test_white_becomes_no_ink(self):
        white = Image.new("RGB", (2, 2), (255, 255, 255))
        assert naive_cmyk(white).getpixel((0, 0)) == (0, 0, 0, 0)

    def test_black_becomes_pure_k(self):
        black = Image.new("RGB", (2, 2), (0, 0, 0))
        c, m, y, k = naive_cmyk(black).getpixel((0, 0))
        assert k == 255 and (c, m, y) == (0, 0, 0)

    def test_pure_red_has_no_black_plate(self):
        red = Image.new("RGB", (2, 2), (255, 0, 0))
        c, m, y, k = naive_cmyk(red).getpixel((0, 0))
        assert k == 0 and m > 250 and y > 250 and c == 0

    def test_black_generation_off_keeps_ink_in_cmy(self):
        grey = Image.new("RGB", (2, 2), (128, 128, 128))
        _, _, _, k = naive_cmyk(grey, black_generation=0.0).getpixel((0, 0))
        assert k == 0

    def test_cmyk_export_warns_without_profile(self, photo_file, tmp_path):
        settings = fast_upscale_settings(color_mode="cmyk")
        result = process_image(photo_file, tmp_path / "o.eps", settings)
        assert any("not colour managed" in w for w in result.warnings)


class TestUpscaleMode:
    def test_produces_a_valid_file(self, photo_file, tmp_path):
        result = process_image(
            photo_file, tmp_path / "o.eps", fast_upscale_settings()
        )
        assert result.output.exists()
        assert result.output_px == (256, 192)
        assert result.effective_dpi == pytest.approx(64.0)

    def test_forces_eps_extension(self, photo_file, tmp_path):
        result = process_image(
            photo_file, tmp_path / "o.png", fast_upscale_settings()
        )
        assert result.output.suffix == ".eps"

    def test_creates_missing_output_directory(self, photo_file, tmp_path):
        target = tmp_path / "deep" / "nested" / "o.eps"
        process_image(photo_file, target, fast_upscale_settings())
        assert target.exists()

    def test_warns_when_no_upscaling_needed(self, photo_file, tmp_path):
        settings = fast_upscale_settings(spec=PrintSpec(1, 0.75, dpi=16))
        result = process_image(photo_file, tmp_path / "o.eps", settings)
        assert any("already provides" in w for w in result.warnings)

    def test_rejects_oversized_request(self, photo_file, tmp_path):
        settings = fast_upscale_settings(spec=PrintSpec(600, 600, dpi=600))
        with pytest.raises(SpecError):
            process_image(photo_file, tmp_path / "o.eps", settings)

    def test_progress_is_monotonic_and_bounded(self, photo_file, tmp_path):
        seen: list[float] = []
        process_image(
            photo_file,
            tmp_path / "o.eps",
            fast_upscale_settings(),
            progress=lambda f, m: seen.append(f),
        )
        assert seen and all(0.0 <= f <= 1.0 for f in seen)
        assert seen == sorted(seen)
        assert seen[-1] == pytest.approx(1.0)

    def test_cancellation_stops_the_job(self, photo_file, tmp_path):
        from printready.errors import CancelledError

        with pytest.raises(CancelledError):
            process_image(
                photo_file,
                tmp_path / "o.eps",
                fast_upscale_settings(),
                is_cancelled=lambda: True,
            )


@needs_vtracer
class TestVectorMode:
    def test_produces_paths(self, logo_file, tmp_path):
        settings = JobSettings(
            spec=PrintSpec(10, 6.67, dpi=150), mode="vector", validate=False
        )
        result = process_image(logo_file, tmp_path / "v.eps", settings)
        assert result.path_count and result.path_count >= 3
        assert result.output_px is None
        assert result.output.exists()

    def test_output_is_much_smaller_than_raster(self, logo_file, tmp_path):
        vector = process_image(
            logo_file,
            tmp_path / "v.eps",
            JobSettings(spec=PrintSpec(10, 6.67, dpi=150), mode="vector", validate=False),
        )
        raster = process_image(
            logo_file,
            tmp_path / "r.eps",
            JobSettings(
                spec=PrintSpec(10, 6.67, dpi=150), upscaler="lanczos", validate=False
            ),
        )
        assert vector.file_size < raster.file_size / 10

    def test_warns_on_aspect_mismatch(self, logo_file, tmp_path):
        settings = JobSettings(
            spec=PrintSpec(10, 10, dpi=150), mode="vector", validate=False
        )
        result = process_image(logo_file, tmp_path / "v.eps", settings)
        assert any("aspect ratio" in w for w in result.warnings)

    def test_warns_that_vector_ignores_cmyk(self, logo_file, tmp_path):
        settings = JobSettings(
            spec=PrintSpec(10, 6.67, dpi=150),
            mode="vector",
            color_mode="cmyk",
            validate=False,
        )
        result = process_image(logo_file, tmp_path / "v.eps", settings)
        assert any("RGB" in w for w in result.warnings)

    def test_detail_slider_changes_path_count(self, logo_file, tmp_path):
        def count(detail: int) -> int:
            settings = JobSettings(
                spec=PrintSpec(10, 6.67, dpi=150),
                mode="vector",
                validate=False,
                trace=TraceSettings(detail=detail),
            )
            return process_image(logo_file, tmp_path / f"v{detail}.eps", settings).path_count

        assert count(100) >= count(0)


class TestTraceSettings:
    def test_clamps_out_of_range_values(self):
        settings = TraceSettings(detail=999, corner_smoothing=-50, color_count=1)
        assert settings.detail == 100
        assert settings.corner_smoothing == 0
        assert settings.color_count == 2

    def test_midpoint_smoothing_matches_vtracer_default(self):
        assert TraceSettings(corner_smoothing=50).vtracer_corner_threshold == 60

    def test_low_detail_filters_more_speckle(self):
        assert (
            TraceSettings(detail=0).vtracer_filter_speckle
            > TraceSettings(detail=100).vtracer_filter_speckle
        )

    def test_rejects_unknown_engine(self):
        from printready.errors import ConversionError

        with pytest.raises(ConversionError):
            TraceSettings(engine="magic")


class TestSvgParsing:
    def test_reads_viewbox(self):
        svg = '<svg viewBox="0 0 300 200"><path d="M0 0 L1 1" fill="#ff0000"/></svg>'
        result = parse_svg_paths(svg)
        assert result.size == (300, 200)
        assert result.paths[0].color == pytest.approx((1.0, 0.0, 0.0))

    def test_reads_width_height_when_no_viewbox(self):
        svg = '<svg width="300" height="200"><path d="M0 0" fill="#000"/></svg>'
        assert parse_svg_paths(svg).size == (300, 200)

    def test_captures_per_path_transform(self):
        svg = (
            '<svg width="300" height="200">'
            '<path d="M0 0 L1 1" fill="#0A0A0A" transform="translate(160,40)"/></svg>'
        )
        path = parse_svg_paths(svg).paths[0]
        assert path.transform == (1.0, 0.0, 0.0, 1.0, 160.0, 40.0)

    def test_skips_unfilled_paths(self):
        svg = (
            '<svg width="10" height="10">'
            '<path d="M0 0" fill="none"/><path d="M1 1" fill="#000"/></svg>'
        )
        assert len(parse_svg_paths(svg).paths) == 1

    def test_short_hex_colour(self):
        svg = '<svg width="10" height="10"><path d="M0 0" fill="#f00"/></svg>'
        assert parse_svg_paths(svg).paths[0].color == pytest.approx((1.0, 0.0, 0.0))

    def test_rejects_svg_without_dimensions(self):
        from printready.errors import ConversionError

        with pytest.raises(ConversionError):
            parse_svg_paths('<svg><path d="M0 0" fill="#000"/></svg>')

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("translate(10,20)", (1, 0, 0, 1, 10, 20)),
            ("translate(10)", (1, 0, 0, 1, 10, 0)),
            ("scale(2)", (2, 0, 0, 2, 0, 0)),
            ("scale(2,3)", (2, 0, 0, 3, 0, 0)),
            ("matrix(1,2,3,4,5,6)", (1, 2, 3, 4, 5, 6)),
        ],
    )
    def test_transform_forms(self, text, expected):
        assert parse_transform(text) == pytest.approx(expected)

    def test_empty_transform_is_none(self):
        assert parse_transform("") is None

    def test_rotate_ninety_degrees(self):
        result = parse_transform("rotate(90)")
        assert result == pytest.approx((0, 1, -1, 0, 0, 0), abs=1e-9)


class TestBatch:
    def test_processes_every_file(self, tmp_path, photo, logo):
        source_dir = tmp_path / "in"
        source_dir.mkdir()
        photo.save(source_dir / "a.png")
        logo.save(source_dir / "b.png")

        results, failures = process_batch(
            imageio.iter_images(source_dir),
            tmp_path / "out",
            fast_upscale_settings(),
        )
        assert len(results) == 2 and not failures
        assert (tmp_path / "out" / "a.eps").exists()
        assert (tmp_path / "out" / "b.eps").exists()

    def test_one_bad_file_does_not_abort_the_run(self, tmp_path, photo):
        source_dir = tmp_path / "in"
        source_dir.mkdir()
        photo.save(source_dir / "good.png")
        (source_dir / "bad.png").write_bytes(b"corrupt")

        results, failures = process_batch(
            imageio.iter_images(source_dir),
            tmp_path / "out",
            fast_upscale_settings(),
        )
        assert len(results) == 1
        assert len(failures) == 1
        assert failures[0][0].name == "bad.png"
        assert failures[0][1].remedy

    def test_keep_aspect_adjusts_height_per_image(self, tmp_path, photo):
        source_dir = tmp_path / "in"
        source_dir.mkdir()
        photo.save(source_dir / "wide.png")                       # 64x48, 4:3
        photo.rotate(90, expand=True).save(source_dir / "tall.png")  # 48x64, 3:4

        results, _ = process_batch(
            imageio.iter_images(source_dir),
            tmp_path / "out",
            fast_upscale_settings(spec=PrintSpec(8, 8, dpi=32)),
            keep_aspect=True,
        )
        by_name = {r.source.name: r for r in results}
        assert by_name["wide.png"].spec.height == pytest.approx(6.0)
        assert by_name["tall.png"].spec.height == pytest.approx(8 * 64 / 48)

    def test_stretch_mode_keeps_the_given_size(self, tmp_path, photo):
        source_dir = tmp_path / "in"
        source_dir.mkdir()
        photo.save(source_dir / "wide.png")
        results, _ = process_batch(
            imageio.iter_images(source_dir),
            tmp_path / "out",
            fast_upscale_settings(spec=PrintSpec(8, 8, dpi=32)),
            keep_aspect=False,
        )
        assert results[0].spec.height == pytest.approx(8.0)


@needs_ghostscript
class TestValidation:
    def test_upscale_output_validates(self, photo_file, tmp_path):
        settings = fast_upscale_settings(validate=True)
        result = process_image(photo_file, tmp_path / "o.eps", settings)
        assert result.validated, result.warnings

    def test_cmyk_output_validates(self, photo_file, tmp_path):
        settings = fast_upscale_settings(validate=True, color_mode="cmyk")
        result = process_image(photo_file, tmp_path / "o.eps", settings)
        assert result.validated, result.warnings

    def test_dct_output_validates(self, photo_file, tmp_path):
        settings = fast_upscale_settings(validate=True, encoding="dct")
        result = process_image(photo_file, tmp_path / "o.eps", settings)
        assert result.validated, result.warnings

    @needs_vtracer
    def test_vector_output_validates(self, logo_file, tmp_path):
        settings = JobSettings(
            spec=PrintSpec(10, 6.67, dpi=150), mode="vector", validate=True
        )
        result = process_image(logo_file, tmp_path / "v.eps", settings)
        assert result.validated, result.warnings

    def test_garbage_fails_validation(self, tmp_path):
        from printready.pipeline import validate_eps

        bad = tmp_path / "bad.eps"
        bad.write_text("%!PS-Adobe-3.0 EPSF-3.0\nthis is not postscript at all\n")
        ok, _ = validate_eps(bad)
        assert not ok


class TestSettingsValidation:
    def test_rejects_unknown_mode(self):
        from printready.errors import ConversionError

        with pytest.raises(ConversionError):
            JobSettings(spec=PrintSpec(1, 1), mode="teleport")

    def test_rejects_unknown_upscaler(self):
        from printready.errors import ConversionError

        with pytest.raises(ConversionError):
            JobSettings(spec=PrintSpec(1, 1), upscaler="magic")


class TestValidationUnavailable:
    """Not being able to check a file is different from the file being bad.

    A user without Ghostscript should not be told their perfectly good EPS
    failed validation.
    """

    def test_missing_ghostscript_reports_none_not_false(self, tmp_path, monkeypatch):
        from printready import pipeline
        from printready.errors import MissingToolError

        target = tmp_path / "x.eps"
        target.write_text("%!PS-Adobe-3.0 EPSF-3.0\n%%EOF\n")

        def no_gs():
            raise MissingToolError("ghostscript", "not installed", "install it")

        monkeypatch.setattr(pipeline, "require_ghostscript", no_gs)
        ok, message = pipeline.validate_eps(target)
        assert ok is None
        assert "not checked" in message or "not installed" in message

    def test_export_without_ghostscript_raises_no_warning(
        self, photo_file, tmp_path, monkeypatch
    ):
        from printready import pipeline
        from printready.errors import MissingToolError

        def no_gs():
            raise MissingToolError("ghostscript", "not installed", "install it")

        monkeypatch.setattr(pipeline, "require_ghostscript", no_gs)
        result = process_image(
            photo_file, tmp_path / "o.eps", fast_upscale_settings(validate=True)
        )
        assert result.output.exists()
        assert not any("validation failed" in w.lower() for w in result.warnings)
        assert result.validation_note
        assert "not checked" in result.summary()

    def test_missing_output_is_still_a_real_failure(self, tmp_path):
        from printready.pipeline import validate_eps

        ok, _ = validate_eps(tmp_path / "never-written.eps")
        assert ok is False
