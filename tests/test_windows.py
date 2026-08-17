"""Windows-specific behaviour, exercised by simulating the platform.

These run on any OS. They cannot prove PrintReady works on Windows -- only a
Windows machine can do that -- but they do lock down the decisions that are
easy to get wrong and impossible to notice while developing on macOS: the
Ghostscript binary name, the ``.exe`` suffix, which install instructions are
shown, and which release asset is fetched.
"""

from __future__ import annotations

import pytest

from printready import tools
from build_tools import fetch_vendor


@pytest.fixture
def as_windows(monkeypatch):
    monkeypatch.setattr(tools, "IS_WINDOWS", True)
    monkeypatch.setattr(tools, "IS_MACOS", False)


@pytest.fixture
def as_macos(monkeypatch):
    monkeypatch.setattr(tools, "IS_WINDOWS", False)
    monkeypatch.setattr(tools, "IS_MACOS", True)


class TestBinaryNaming:
    def test_exe_suffix_added_on_windows(self, as_windows):
        assert tools._exe("potrace") == "potrace.exe"
        assert tools._exe("realesrgan-ncnn-vulkan") == "realesrgan-ncnn-vulkan.exe"

    def test_no_suffix_elsewhere(self, as_macos):
        assert tools._exe("potrace") == "potrace"

    def test_ghostscript_tries_windows_names_in_order(self, as_windows, monkeypatch):
        """Windows Ghostscript is gswin64c.exe, not gs -- looking for 'gs' alone
        would report it missing on every Windows machine."""
        tried: list[str] = []

        def fake_find(name, env=None):
            tried.append(name)
            return "C:\\gs\\bin\\gswin64c.exe" if name == "gswin64c" else None

        monkeypatch.setattr(tools, "find_binary", fake_find)
        assert tools.ghostscript_path() == "C:\\gs\\bin\\gswin64c.exe"
        assert tried[0] == "gswin64c"

    def test_ghostscript_falls_back_to_32_bit(self, as_windows, monkeypatch):
        def fake_find(name, env=None):
            return "C:\\gs\\gswin32c.exe" if name == "gswin32c" else None

        monkeypatch.setattr(tools, "find_binary", fake_find)
        assert tools.ghostscript_path() == "C:\\gs\\gswin32c.exe"

    def test_ghostscript_missing_returns_none(self, as_windows, monkeypatch):
        monkeypatch.setattr(tools, "find_binary", lambda name, env=None: None)
        assert tools.ghostscript_path() is None

    def test_unix_uses_plain_gs(self, as_macos, monkeypatch):
        seen: list[str] = []

        def fake_find(name, env=None):
            seen.append(name)
            return "/opt/homebrew/bin/gs"

        monkeypatch.setattr(tools, "find_binary", fake_find)
        tools.ghostscript_path()
        assert seen == ["gs"]


class TestEnvironmentOverrides:
    def test_env_override_wins(self, tmp_path, monkeypatch):
        fake = tmp_path / "gswin64c.exe"
        fake.write_text("x")
        monkeypatch.setenv("PRINTREADY_GS", str(fake))
        assert tools.find_binary("gs", "PRINTREADY_GS") == str(fake)

    def test_env_override_ignored_when_path_missing(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PRINTREADY_GS", str(tmp_path / "nope.exe"))
        # Falls through to the normal search rather than returning a dead path.
        assert tools.find_binary("gs", "PRINTREADY_GS") != str(tmp_path / "nope.exe")


class TestInstallInstructions:
    def test_windows_ghostscript_help_is_windows_specific(self, as_windows):
        help_text = tools._help_for(tools._GHOSTSCRIPT_HELP)
        assert "gswin64c.exe" in help_text
        assert "PRINTREADY_GS" in help_text
        assert "brew" not in help_text

    def test_macos_ghostscript_help_mentions_brew(self, as_macos):
        assert "brew install ghostscript" in tools._help_for(tools._GHOSTSCRIPT_HELP)

    def test_windows_potrace_help_is_windows_specific(self, as_windows):
        help_text = tools._help_for(tools._POTRACE_HELP)
        assert "potrace.exe" in help_text
        assert "apt install" not in help_text

    def test_missing_tool_error_carries_the_right_remedy(self, as_windows, monkeypatch):
        monkeypatch.setattr(tools, "find_binary", lambda name, env=None: None)
        with pytest.raises(tools.MissingToolError) as info:
            tools.require_ghostscript()
        assert "ghostscript.com" in info.value.remedy


class TestVendorFetch:
    def test_picks_windows_asset(self, monkeypatch):
        monkeypatch.setattr(fetch_vendor.sys, "platform", "win32")
        assert fetch_vendor.current_platform() == "windows"
        assert "windows" in fetch_vendor.ASSETS["windows"]

    def test_picks_macos_asset(self, monkeypatch):
        monkeypatch.setattr(fetch_vendor.sys, "platform", "darwin")
        assert fetch_vendor.current_platform() == "macos"

    def test_linux_is_the_fallback(self, monkeypatch):
        monkeypatch.setattr(fetch_vendor.sys, "platform", "linux")
        assert fetch_vendor.current_platform() == "linux"

    def test_every_platform_has_an_asset(self):
        for name in ("windows", "macos", "linux"):
            assert fetch_vendor.ASSETS[name].endswith(".zip")


class TestPackagingSpec:
    """The spec is plain Python, so its platform logic can be checked here."""

    def _spec_source(self) -> str:
        from pathlib import Path

        return (
            Path(__file__).resolve().parent.parent / "build_tools" / "printready.spec"
        ).read_text()

    def test_windows_gets_a_console_executable(self):
        """A GUI-subsystem exe has no stdout on Windows, so the CLI needs its
        own console-subsystem binary or it prints nothing at all."""
        source = self._spec_source()
        assert "if IS_WINDOWS:" in source
        assert "printready-cli" in source
        assert "console=True" in source

    def test_windows_dlls_are_collected(self):
        assert 'VENDOR.glob("*.dll")' in self._spec_source()

    def test_exe_suffix_handled_for_vendored_binary(self):
        assert '".exe" if IS_WINDOWS else ""' in self._spec_source()

    def test_argv_emulation_is_macos_only(self):
        # argv_emulation is a macOS Apple-Events shim; enabling it on Windows
        # is meaningless and PyInstaller warns about it.
        assert "argv_emulation=IS_MACOS" in self._spec_source()


class TestReleaseWorkflow:
    """The CI workflow is how a Windows .exe actually gets produced, since
    PyInstaller cannot cross-compile. A typo here means no Windows build."""

    def _workflow(self) -> dict:
        from pathlib import Path

        yaml = pytest.importorskip("yaml")
        path = (
            Path(__file__).resolve().parent.parent
            / ".github"
            / "workflows"
            / "build.yml"
        )
        return yaml.safe_load(path.read_text())

    def test_yaml_is_valid(self):
        assert "jobs" in self._workflow()

    def test_builds_on_both_platforms(self):
        targets = self._workflow()["jobs"]["build"]["strategy"]["matrix"]["include"]
        systems = {entry["os"] for entry in targets}
        assert any(os_name.startswith("windows") for os_name in systems)
        assert any(os_name.startswith("macos") for os_name in systems)

    def test_every_step_is_runnable(self):
        for job in self._workflow()["jobs"].values():
            for step in job.get("steps", []):
                assert "uses" in step or "run" in step, step.get("name")

    def test_slow_tests_are_deselected(self):
        """CI runners have no Vulkan GPU, so the Real-ESRGAN tests must not run
        there or every build would fail."""
        steps = self._workflow()["jobs"]["build"]["steps"]
        pytest_steps = [s for s in steps if "pytest" in str(s.get("run", ""))]
        assert pytest_steps
        assert all('not slow' in s["run"] for s in pytest_steps)

    def test_no_powershell_here_strings(self):
        """A here-string terminator must sit at column zero, which YAML block
        indentation makes impossible."""
        from pathlib import Path

        source = (
            Path(__file__).resolve().parent.parent
            / ".github" / "workflows" / "build.yml"
        ).read_text()
        assert '@"' not in source

    def test_ci_image_helper_produces_a_usable_image(self, tmp_path):
        from build_tools.make_ci_image import make

        path = make(tmp_path / "ci.png")
        assert path.exists()

        from printready import imageio

        image = imageio.load_image(path)
        assert image.size == (200, 150)
        assert len(image.getcolors(maxcolors=64) or []) >= 4  # flat regions to trace


class TestInstaller:
    """The Inno Setup script is what a non-technical user actually runs."""

    def _iss(self) -> str:
        from pathlib import Path

        return (
            Path(__file__).resolve().parent.parent / "build_tools" / "installer.iss"
        ).read_text()

    def test_ships_the_whole_bundle(self):
        """PrintReady.exe cannot run without its sibling files, so the installer
        must recurse rather than copying the exe alone."""
        source = self._iss()
        assert "recursesubdirs" in source
        assert "createallsubdirs" in source
        assert r"..\dist\PrintReady\*" in source or "dist\\PrintReady\\*" in source

    def test_no_admin_prompt(self):
        # PrivilegesRequired=lowest installs under the user's AppData, avoiding
        # a UAC dialog that a non-technical user may not be able to clear.
        assert "PrivilegesRequired=lowest" in self._iss()

    def test_creates_shortcuts_and_uninstaller(self):
        source = self._iss()
        assert "{autodesktop}" in source
        assert "{group}" in source
        assert "{uninstallexe}" in source

    def test_version_is_parameterised(self):
        assert "AppVersion" in self._iss()

    def test_workflow_builds_the_installer(self):
        yaml = pytest.importorskip("yaml")
        from pathlib import Path

        data = yaml.safe_load(
            (
                Path(__file__).resolve().parent.parent
                / ".github" / "workflows" / "build.yml"
            ).read_text()
        )
        steps = data["jobs"]["build"]["steps"]
        runs = " ".join(str(s.get("run", "")) for s in steps)
        assert "innosetup" in runs
        assert "installer.iss" in runs

        upload = [s for s in steps if "upload-artifact" in str(s.get("uses", ""))][0]
        assert "PrintReady-Setup-windows-x64.exe" in upload["with"]["path"]


class TestCrossPlatformOutput:
    def test_vector_eps_uses_lf_endings_everywhere(self, tmp_path):
        """Written with newline='\\n' so Windows does not silently emit CRLF and
        produce byte-different output from the same input."""
        from printready.eps import TracedPath, write_vector_eps
        from printready.spec import PrintSpec

        out = write_vector_eps(
            [TracedPath("M 0 0 L 10 10 Z", (0, 0, 0))],
            tmp_path / "v.eps",
            PrintSpec(1, 1, dpi=72),
            (10, 10),
        )
        assert b"\r\n" not in out.read_bytes()

    def test_raster_eps_uses_lf_endings(self, tmp_path, photo):
        from printready.eps import write_raster_eps
        from printready.spec import PrintSpec

        out = write_raster_eps(photo, tmp_path / "a.eps", PrintSpec(2, 1.5, dpi=32))
        assert b"\r\n" not in out.read_bytes()

    def test_output_paths_are_not_platform_specific(self, photo_file, tmp_path):
        """pathlib everywhere means no hard-coded separators leak into output."""
        from printready.pipeline import JobSettings, process_image
        from printready.spec import PrintSpec

        nested = tmp_path / "a" / "b" / "c.eps"
        result = process_image(
            photo_file,
            nested,
            JobSettings(spec=PrintSpec(2, 1.5, dpi=32), upscaler="lanczos", validate=False),
        )
        assert result.output.exists()
        assert result.output.name == "c.eps"


class TestBundledHandbook:
    """The guide ships with the app, so it cannot be lost in an old email."""

    def test_handbook_files_exist(self):
        from pathlib import Path

        docs = Path(__file__).resolve().parent.parent / "docs"
        for name in ("PrintReady-Handbook.pdf", "PrintReady-Handbook.docx"):
            path = docs / name
            assert path.is_file(), f"{name} is missing"
            assert path.stat().st_size > 10_000, f"{name} looks truncated"

    def test_pdf_is_a_real_pdf(self):
        from pathlib import Path

        pdf = (
            Path(__file__).resolve().parent.parent
            / "docs" / "PrintReady-Handbook.pdf"
        )
        assert pdf.read_bytes()[:5] == b"%PDF-"

    def test_docx_is_a_real_docx(self):
        import zipfile
        from pathlib import Path

        docx = (
            Path(__file__).resolve().parent.parent
            / "docs" / "PrintReady-Handbook.docx"
        )
        with zipfile.ZipFile(docx) as bundle:
            assert "word/document.xml" in bundle.namelist()

    def test_locatable_at_runtime(self):
        from printready.tools import bundled_doc

        assert bundled_doc("PrintReady-Handbook.pdf") is not None

    def test_missing_doc_returns_none(self):
        from printready.tools import bundled_doc

        assert bundled_doc("does-not-exist.pdf") is None

    def test_spec_bundles_the_handbook(self):
        from pathlib import Path

        source = (
            Path(__file__).resolve().parent.parent
            / "build_tools" / "printready.spec"
        ).read_text()
        assert "PrintReady-Handbook.pdf" in source

    def test_installer_adds_a_start_menu_entry(self):
        from pathlib import Path

        source = (
            Path(__file__).resolve().parent.parent
            / "build_tools" / "installer.iss"
        ).read_text()
        assert "PrintReady-Handbook.pdf" in source
        assert "Handbook" in source
