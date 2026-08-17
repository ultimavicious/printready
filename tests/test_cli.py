"""CLI argument parsing and command behaviour."""

from __future__ import annotations

import argparse

import pytest

from printready.cli import main, parse_size

from conftest import needs_vtracer


class TestSizeParsing:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("96x48in", (96.0, 48.0, "in")),
            ("96x48", (96.0, 48.0, "in")),
            ("100x50cm", (100.0, 50.0, "cm")),
            ("250x120mm", (250.0, 120.0, "mm")),
            ("24 x 36 inches", (24.0, 36.0, "in")),
            ("24×36", (24.0, 36.0, "in")),
            ("  8.5x11  ", (8.5, 11.0, "in")),
        ],
    )
    def test_valid_forms(self, text, expected):
        assert parse_size(text) == expected

    @pytest.mark.parametrize("text", ["96", "96by48", "axb", "", "96x48furlongs"])
    def test_invalid_forms(self, text):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_size(text)


class TestCommands:
    def test_no_command_prints_help(self, capsys):
        assert main([]) == 2
        assert "usage" in capsys.readouterr().out.lower()

    def test_doctor_reports_environment(self, capsys):
        assert main(["doctor"]) == 0
        out = capsys.readouterr().out
        assert "Ghostscript" in out and "PrintReady" in out

    def test_convert_writes_eps(self, photo_file, tmp_path, capsys):
        target = tmp_path / "out.eps"
        code = main(
            [
                "convert", str(photo_file),
                "-o", str(target),
                "--size", "4x3in",
                "--dpi", "64",
                "--upscaler", "lanczos",
                "--no-validate",
                "-q",
            ]
        )
        assert code == 0
        assert target.exists()
        assert "256 x 192 px" in capsys.readouterr().out

    def test_convert_defaults_output_next_to_input(self, photo_file, tmp_path):
        code = main(
            ["convert", str(photo_file), "--size", "2x1.5in", "--dpi", "32",
             "--upscaler", "lanczos", "--no-validate", "-q"]
        )
        assert code == 0
        assert photo_file.with_suffix(".eps").exists()

    def test_convert_reports_bad_size(self, photo_file, capsys):
        # Usage errors exit 2 with an explanation, rather than a traceback.
        assert main(["convert", str(photo_file), "--size", "nonsense"]) == 2
        assert "WIDTHxHEIGHT" in capsys.readouterr().err

    def test_convert_reports_missing_file(self, tmp_path, capsys):
        code = main(
            ["convert", str(tmp_path / "ghost.png"), "--size", "4x3in", "-q"]
        )
        assert code == 1
        assert "Error" in capsys.readouterr().err

    def test_convert_rejects_oversized_job(self, photo_file, capsys):
        code = main(
            ["convert", str(photo_file), "--size", "600x600in", "--dpi", "600", "-q"]
        )
        assert code == 1
        assert "above the current limit" in capsys.readouterr().err

    def test_300_dpi_work_is_allowed_by_default(
        self, photo_file, tmp_path, monkeypatch
    ):
        """A print shop's normal 300 DPI job must not hit the guard."""
        monkeypatch.delenv("PRINTREADY_MAX_PIXELS", raising=False)
        assert main(
            ["convert", str(photo_file), "-o", str(tmp_path / "a.eps"),
             "--size", "96x48in", "--dpi", "300", "--upscaler", "lanczos",
             "--no-validate", "-q", "--encoding", "dct"]
        ) == 0

    def test_max_pixels_flag_is_honoured(
        self, photo_file, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.delenv("PRINTREADY_MAX_PIXELS", raising=False)
        code = main(
            ["convert", str(photo_file), "-o", str(tmp_path / "b.eps"),
             "--size", "8x6in", "--dpi", "300", "--max-pixels", "1",
             "--upscaler", "lanczos", "--no-validate", "-q"]
        )
        assert code == 1
        assert "above the current limit" in capsys.readouterr().err

    @needs_vtracer
    def test_vector_mode(self, logo_file, tmp_path):
        target = tmp_path / "logo.eps"
        code = main(
            ["convert", str(logo_file), "-o", str(target), "--size", "10x6.67in",
             "--mode", "vector", "--colors", "8", "--no-validate", "-q"]
        )
        assert code == 0 and target.exists()
        assert target.read_text().startswith("%!PS-Adobe-3.0 EPSF-3.0")

    def test_batch(self, tmp_path, photo, capsys):
        source = tmp_path / "in"
        source.mkdir()
        photo.save(source / "a.png")
        photo.save(source / "b.png")
        out = tmp_path / "out"

        code = main(
            ["batch", str(source), "-o", str(out), "--size", "4x3in", "--dpi", "32",
             "--upscaler", "lanczos", "--no-validate", "-q"]
        )
        assert code == 0
        assert (out / "a.eps").exists() and (out / "b.eps").exists()
        assert "2 succeeded, 0 failed" in capsys.readouterr().out

    def test_batch_reports_failures_and_exits_nonzero(self, tmp_path, photo, capsys):
        source = tmp_path / "in"
        source.mkdir()
        photo.save(source / "good.png")
        (source / "bad.png").write_bytes(b"nope")

        code = main(
            ["batch", str(source), "-o", str(tmp_path / "out"), "--size", "4x3in",
             "--dpi", "32", "--upscaler", "lanczos", "--no-validate", "-q"]
        )
        assert code == 1
        captured = capsys.readouterr()
        assert "1 succeeded, 1 failed" in captured.out
        assert "bad.png" in captured.err

    def test_batch_on_empty_folder(self, tmp_path, capsys):
        empty = tmp_path / "empty"
        empty.mkdir()
        assert main(["batch", str(empty), "--size", "4x3in", "-q"]) == 1

    def test_inspect(self, photo_file, tmp_path, capsys):
        target = tmp_path / "out.eps"
        main(["convert", str(photo_file), "-o", str(target), "--size", "4x3in",
              "--dpi", "32", "--upscaler", "lanczos", "--no-validate", "-q"])
        main(["inspect", str(target)])
        out = capsys.readouterr().out
        assert "%%BoundingBox: 0 0 288 216" in out
        assert "Physical size: 4.000 x 3.000 in" in out

    def test_inspect_missing_file(self, tmp_path):
        assert main(["inspect", str(tmp_path / "ghost.eps")]) == 1
