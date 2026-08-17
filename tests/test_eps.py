"""EPS generation: container structure, encoding, and path translation."""

from __future__ import annotations

import base64
import zlib

import pytest
from PIL import Image

from printready.eps import (
    IDENTITY,
    TracedPath,
    matrix_multiply,
    svg_path_to_postscript,
    svg_paths_to_postscript,
    write_raster_eps,
    write_vector_eps,
)
from printready.errors import ConversionError
from printready.spec import PrintSpec

from conftest import needs_ghostscript


def read_header(path) -> str:
    with open(path, "rb") as handle:
        return handle.read(1400).decode("ascii", errors="replace")


class TestRasterContainer:
    def test_writes_dsc_header(self, tmp_path, photo):
        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(8, 6, dpi=8))
        header = read_header(out)
        assert header.startswith("%!PS-Adobe-3.0 EPSF-3.0")
        assert "%%BoundingBox: 0 0 576 432" in header
        assert "%%HiResBoundingBox: 0 0 576.000000 432.000000" in header
        assert "%%LanguageLevel: 2" in header
        assert header.rstrip().endswith("%%EOF") is False  # header only

    def test_ends_with_eof(self, tmp_path, photo):
        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(4, 3, dpi=16))
        assert out.read_bytes().rstrip().endswith(b"%%EOF")

    def test_bounding_box_is_physical_size_not_pixels(self, tmp_path, photo):
        # 64x48 px source printed at 10x5 in -> box must be 720x360 pt.
        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(10, 5, dpi=150))
        assert "%%BoundingBox: 0 0 720 360" in read_header(out)

    def test_bounding_box_rounds_outward(self, tmp_path, photo):
        # 1.005 in = 72.36 pt -> integer box must not clip to 72.
        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(1.005, 1, dpi=64))
        header = read_header(out)
        assert "%%BoundingBox: 0 0 73 72" in header
        assert "72.360000" in header

    def test_is_seven_bit_clean(self, tmp_path, photo):
        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(4, 3, dpi=16))
        assert all(byte < 128 for byte in out.read_bytes())

    def test_image_matrix_flips_y(self, tmp_path, photo):
        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(4, 3, dpi=16))
        assert "/ImageMatrix [64 0 0 -48 0 48]" in read_header(out)

    @pytest.mark.parametrize(
        "mode,colorspace,components",
        [("L", "DeviceGray", 1), ("RGB", "DeviceRGB", 3), ("CMYK", "DeviceCMYK", 4)],
    )
    def test_colorspaces(self, tmp_path, photo, mode, colorspace, components):
        out = write_raster_eps(
            photo.convert(mode), tmp_path / "a.eps", PrintSpec(2, 2, dpi=32)
        )
        header = read_header(out)
        assert f"/{colorspace} setcolorspace" in header
        assert header.count("0 1") >= 1

    def test_rejects_unsupported_mode(self, tmp_path, photo):
        with pytest.raises(ConversionError) as info:
            write_raster_eps(photo.convert("RGBA"), tmp_path / "a.eps", PrintSpec(2, 2))
        assert info.value.remedy

    def test_rejects_unknown_encoding(self, tmp_path, photo):
        with pytest.raises(ConversionError):
            write_raster_eps(
                photo, tmp_path / "a.eps", PrintSpec(2, 2), encoding="webp"
            )

    def test_dct_encoding_is_smaller_for_photos(self, tmp_path, photo):
        big = photo.resize((512, 384), Image.Resampling.LANCZOS)
        spec = PrintSpec(4, 3, dpi=128)
        flate = write_raster_eps(big, tmp_path / "f.eps", spec, encoding="flate")
        dct = write_raster_eps(big, tmp_path / "d.eps", spec, encoding="dct")
        assert dct.stat().st_size < flate.stat().st_size
        assert "/DCTDecode filter" in read_header(dct)


class TestPixelFidelity:
    """The embedded bytes must survive the ASCII85 + Flate round trip exactly."""

    def _extract_payload(self, path) -> bytes:
        raw = path.read_bytes().decode("ascii")
        body = raw.split("image\n", 1)[1]
        encoded = body.split("~>", 1)[0]
        cleaned = "".join(encoded.split())
        return zlib.decompress(base64.a85decode(cleaned))

    def test_round_trip_is_lossless(self, tmp_path, photo):
        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(4, 3, dpi=16))
        assert self._extract_payload(out) == photo.tobytes()

    def test_round_trip_across_band_boundary(self, tmp_path):
        # _BAND_ROWS is 256, so 600 rows forces three bands plus a partial
        # ASCII85 group at each chunk edge.
        tall = Image.new("RGB", (7, 600))
        pixels = tall.load()
        for y in range(600):
            for x in range(7):
                pixels[x, y] = (x * 30 % 256, y % 256, (x * y) % 256)
        out = write_raster_eps(tall, tmp_path / "t.eps", PrintSpec(1, 8, dpi=75))
        assert self._extract_payload(out) == tall.tobytes()

    def test_line_length_within_dsc_limit(self, tmp_path, photo):
        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(4, 3, dpi=16))
        for line in out.read_bytes().split(b"\n"):
            assert len(line) <= 255


class TestSvgPathTranslation:
    def test_absolute_moveto_lineto(self):
        ops = svg_path_to_postscript("M 10 20 L 30 40 Z")
        assert ops[0] == "10.0000 20.0000 moveto"
        assert ops[1] == "30.0000 40.0000 lineto"
        assert ops[2] == "closepath"

    def test_relative_commands(self):
        ops = svg_path_to_postscript("m 10 10 l 5 5")
        assert ops[1] == "15.0000 15.0000 lineto"

    def test_horizontal_and_vertical(self):
        ops = svg_path_to_postscript("M 0 0 H 10 V 20 h -5 v -5")
        assert ops[1] == "10.0000 0.0000 lineto"
        assert ops[2] == "10.0000 20.0000 lineto"
        assert ops[3] == "5.0000 20.0000 lineto"
        assert ops[4] == "5.0000 15.0000 lineto"

    def test_cubic_curve(self):
        ops = svg_path_to_postscript("M 0 0 C 1 2 3 4 5 6")
        assert ops[1] == "1.0000 2.0000 3.0000 4.0000 5.0000 6.0000 curveto"

    def test_smooth_cubic_reflects_control_point(self):
        ops = svg_path_to_postscript("M 0 0 C 1 1 2 2 3 3 S 5 5 6 6")
        # Reflection of (2,2) about the current point (3,3) is (4,4).
        assert ops[2].startswith("4.0000 4.0000")

    def test_quadratic_becomes_cubic(self):
        ops = svg_path_to_postscript("M 0 0 Q 3 0 3 3")
        # Exact conversion: c1 = P0 + 2/3(Q-P0) = (2,0), c2 = P1 + 2/3(Q-P1) = (3,1)
        assert ops[1] == "2.0000 0.0000 3.0000 1.0000 3.0000 3.0000 curveto"

    def test_implicit_lineto_after_moveto(self):
        ops = svg_path_to_postscript("M 0 0 10 10")
        assert ops[1] == "10.0000 10.0000 lineto"

    def test_closepath_restores_subpath_start(self):
        ops = svg_path_to_postscript("M 5 5 L 9 9 Z l 1 1")
        # After Z the current point is back at (5,5), so the relative line lands
        # at (6,6) -- not (10,10).
        assert ops[-1] == "6.0000 6.0000 lineto"

    def test_scientific_notation(self):
        ops = svg_path_to_postscript("M 1e2 2.5e1 L 1E1 1")
        assert ops[0] == "100.0000 25.0000 moveto"

    def test_arcs_rejected_with_guidance(self):
        with pytest.raises(ConversionError) as info:
            svg_path_to_postscript("M 0 0 A 5 5 0 0 1 10 10")
        assert info.value.remedy

    def test_bad_operand_count_rejected(self):
        with pytest.raises(ConversionError):
            svg_path_to_postscript("M 0 0 C 1 2 3")

    def test_empty_path_is_empty(self):
        assert svg_path_to_postscript("") == []


class TestTransforms:
    def test_identity_multiply(self):
        assert matrix_multiply(IDENTITY, IDENTITY) == IDENTITY

    def test_translate_then_scale_composes(self):
        translate = (1.0, 0.0, 0.0, 1.0, 10.0, 20.0)
        scale = (2.0, 0.0, 0.0, 2.0, 0.0, 0.0)
        composed = matrix_multiply(translate, scale)
        assert composed == (2.0, 0.0, 0.0, 2.0, 10.0, 20.0)

    def test_transform_emitted_as_concat(self):
        paths = [TracedPath("M 0 0 L 1 1", (0, 0, 0), (1.0, 0, 0, 1.0, 160.0, 40.0))]
        ops = svg_paths_to_postscript(paths)
        assert "gsave" in ops
        assert any("160.000000 40.000000] concat" in op for op in ops)
        assert ops[-1] == "grestore"

    def test_identity_transform_omits_concat(self):
        paths = [TracedPath("M 0 0 L 1 1", (0, 0, 0), IDENTITY)]
        ops = svg_paths_to_postscript(paths)
        assert "gsave" not in ops

    def test_colour_is_emitted(self):
        paths = [TracedPath("M 0 0 L 1 1", (1.0, 0.5, 0.0))]
        ops = svg_paths_to_postscript(paths)
        assert "1.00000 0.50000 0.00000 setrgbcolor" in ops


class TestVectorContainer:
    def test_writes_bounding_box(self, tmp_path):
        out = write_vector_eps(
            [TracedPath("M 0 0 L 10 0 L 10 10 Z", (0, 0, 0))],
            tmp_path / "v.eps",
            PrintSpec(10, 5, dpi=150),
            (100, 50),
        )
        text = out.read_text()
        assert "%%BoundingBox: 0 0 720 360" in text
        assert text.rstrip().endswith("%%EOF")

    def test_flips_y_axis_for_postscript(self, tmp_path):
        out = write_vector_eps(
            [TracedPath("M 0 0 L 10 0 L 10 10 Z", (0, 0, 0))],
            tmp_path / "v.eps",
            PrintSpec(1, 1, dpi=72),
            (100, 100),
        )
        text = out.read_text()
        assert "0 100.000000 translate" in text
        assert "1 -1 scale" in text

    def test_rejects_empty_path_list(self, tmp_path):
        with pytest.raises(ConversionError) as info:
            write_vector_eps([], tmp_path / "v.eps", PrintSpec(1, 1), (10, 10))
        assert info.value.remedy

    def test_rejects_zero_source_size(self, tmp_path):
        with pytest.raises(ConversionError):
            write_vector_eps(
                [TracedPath("M 0 0 L 1 1", (0, 0, 0))],
                tmp_path / "v.eps",
                PrintSpec(1, 1),
                (0, 10),
            )

    def test_background_is_painted_first(self, tmp_path):
        out = write_vector_eps(
            [TracedPath("M 0 0 L 1 1 Z", (0, 0, 0))],
            tmp_path / "v.eps",
            PrintSpec(1, 1, dpi=72),
            (10, 10),
            background=(1.0, 1.0, 1.0),
        )
        text = out.read_text()
        assert text.index("rectfill") < text.index("setrgbcolor\nnewpath")


@needs_ghostscript
class TestGhostscriptAcceptance:
    """The real test of an EPS is whether a PostScript interpreter likes it."""

    def test_raster_eps_parses(self, tmp_path, photo):
        from printready.pipeline import validate_eps

        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(4, 3, dpi=16))
        ok, message = validate_eps(out)
        assert ok, message

    def test_cmyk_eps_parses(self, tmp_path, photo):
        from printready.pipeline import validate_eps

        out = write_raster_eps(
            photo.convert("CMYK"), tmp_path / "c.eps", PrintSpec(4, 3, dpi=16)
        )
        ok, message = validate_eps(out)
        assert ok, message

    def test_vector_eps_parses(self, tmp_path):
        from printready.pipeline import validate_eps

        out = write_vector_eps(
            [
                TracedPath("M 0 0 L 50 0 L 50 50 L 0 50 Z", (1.0, 0.0, 0.0)),
                TracedPath(
                    "M 0 0 C 10 0 20 10 20 20 Z", (0.0, 0.0, 1.0), (1, 0, 0, 1, 50, 50)
                ),
            ],
            tmp_path / "v.eps",
            PrintSpec(4, 4, dpi=72),
            (100, 100),
        )
        ok, message = validate_eps(out)
        assert ok, message

    def test_rendered_output_matches_source_pixels(self, tmp_path, photo):
        """Round trip: write EPS, render it back, compare corner markers."""
        from printready.pipeline import render_eps

        spec = PrintSpec(64 / 72, 48 / 72, dpi=72)  # 1 pt per pixel
        out = write_raster_eps(photo, tmp_path / "a.eps", spec)
        rendered = render_eps(out, dpi=72)
        assert rendered is not None
        assert rendered.size == (64, 48)

        red = rendered.getpixel((5, 3))
        blue = rendered.getpixel((58, 44))
        assert red[0] > 200 and red[1] < 60, f"top-left should be red, got {red}"
        assert blue[2] > 200 and blue[0] < 60, f"bottom-right should be blue, got {blue}"

    def test_vector_geometry_lands_where_the_transform_says(self, tmp_path):
        """A translated path must render at the translated position."""
        from printready.pipeline import render_eps

        # 100x100 unit canvas; a black square at (50,50)-(100,100) via transform.
        out = write_vector_eps(
            [
                TracedPath("M 0 0 L 100 0 L 100 100 L 0 100 Z", (1.0, 1.0, 1.0)),
                TracedPath(
                    "M 0 0 L 50 0 L 50 50 L 0 50 Z",
                    (0.0, 0.0, 0.0),
                    (1, 0, 0, 1, 50, 50),
                ),
            ],
            tmp_path / "v.eps",
            PrintSpec(100 / 72, 100 / 72, dpi=72),
            (100, 100),
        )
        rendered = render_eps(out, dpi=72)
        assert rendered is not None
        # SVG y is down, so the translated square occupies the BOTTOM-right.
        assert rendered.getpixel((75, 75))[0] < 60, "bottom-right should be black"
        assert rendered.getpixel((25, 25))[0] > 200, "top-left should be white"
