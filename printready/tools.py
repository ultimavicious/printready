"""Discovery of external binaries, with per-OS install instructions.

Nothing here raises on import. Callers ask for a tool when they need it and get
either a path or a ``MissingToolError`` carrying instructions the user can act
on. ``check_environment()`` powers both the CLI ``doctor`` command and the GUI's
startup check.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .errors import MissingToolError

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"


def _bundle_root() -> Path:
    """Directory to search for binaries we ship alongside the app.

    Under PyInstaller this is the unpacked bundle (``sys._MEIPASS``); in a source
    checkout it is the repo root, so ``vendor/`` works in development too.
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def _vendor_dirs() -> list[Path]:
    root = _bundle_root()
    return [root / "vendor", root / "vendor" / "realesrgan", root]


def _exe(name: str) -> str:
    return f"{name}.exe" if IS_WINDOWS else name


def find_binary(name: str, extra_env: str | None = None) -> str | None:
    """Locate ``name``: explicit env override, then vendor dirs, then PATH."""
    if extra_env:
        override = os.environ.get(extra_env)
        if override and Path(override).exists():
            return override

    filename = _exe(name)
    for directory in _vendor_dirs():
        candidate = directory / filename
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)

    return shutil.which(name)


# --------------------------------------------------------------------------
# Install instructions
# --------------------------------------------------------------------------

_GHOSTSCRIPT_HELP = {
    "darwin": (
        "Install Ghostscript with Homebrew:\n"
        "    brew install ghostscript\n\n"
        "If you do not have Homebrew, get it from https://brew.sh first."
    ),
    "win32": (
        "Download the Ghostscript installer for Windows from\n"
        "    https://ghostscript.com/releases/gsdnld.html\n"
        "Choose the 64-bit 'AGPL Release'. After installing, either add the\n"
        "Ghostscript 'bin' folder to your PATH, or set the environment variable\n"
        "    PRINTREADY_GS=C:\\Program Files\\gs\\gs10.07.1\\bin\\gswin64c.exe"
    ),
    "linux": (
        "Install Ghostscript with your package manager:\n"
        "    sudo apt install ghostscript      # Debian / Ubuntu\n"
        "    sudo dnf install ghostscript      # Fedora"
    ),
}

_POTRACE_HELP = {
    "darwin": "Install potrace with Homebrew:\n    brew install potrace",
    "win32": (
        "Download potrace for Windows from https://potrace.sourceforge.net/#downloading\n"
        "and place potrace.exe on your PATH, or set PRINTREADY_POTRACE to its full path."
    ),
    "linux": "Install potrace:\n    sudo apt install potrace",
}

_REALESRGAN_HELP = (
    "PrintReady ships the Real-ESRGAN upscaler as a self-contained binary.\n"
    "It appears to be missing from this installation.\n\n"
    "To restore it, run:\n"
    "    python -m build_tools.fetch_vendor\n\n"
    "or download 'realesrgan-ncnn-vulkan' for your platform from\n"
    "    https://github.com/xinntao/Real-ESRGAN/releases\n"
    "and unzip it into the application's 'vendor/realesrgan' folder.\n\n"
    "Without it, AI Upscale mode falls back to high-quality Lanczos resampling,\n"
    "which is still perfectly usable for moderate enlargements."
)


def _help_for(table: dict[str, str]) -> str:
    key = "win32" if IS_WINDOWS else ("darwin" if IS_MACOS else "linux")
    return table.get(key, table["linux"])


# --------------------------------------------------------------------------
# Individual tool accessors
# --------------------------------------------------------------------------


def ghostscript_path() -> str | None:
    """Ghostscript's console binary. Named differently on Windows."""
    if IS_WINDOWS:
        for name in ("gswin64c", "gswin32c", "gs"):
            found = find_binary(name, "PRINTREADY_GS")
            if found:
                return found
        return None
    return find_binary("gs", "PRINTREADY_GS")


def require_ghostscript() -> str:
    path = ghostscript_path()
    if not path:
        raise MissingToolError(
            "ghostscript",
            "Ghostscript is not installed, or PrintReady cannot find it.",
            _help_for(_GHOSTSCRIPT_HELP),
        )
    return path


def potrace_path() -> str | None:
    return find_binary("potrace", "PRINTREADY_POTRACE")


def require_potrace() -> str:
    path = potrace_path()
    if not path:
        raise MissingToolError(
            "potrace",
            "potrace is not installed, or PrintReady cannot find it.",
            _help_for(_POTRACE_HELP),
        )
    return path


def realesrgan_path() -> str | None:
    return find_binary("realesrgan-ncnn-vulkan", "PRINTREADY_REALESRGAN")


def require_realesrgan() -> str:
    path = realesrgan_path()
    if not path:
        raise MissingToolError("realesrgan", "Real-ESRGAN binary not found.", _REALESRGAN_HELP)
    return path


def realesrgan_models_dir() -> Path | None:
    """Directory holding the ``.param``/``.bin`` model pairs."""
    binary = realesrgan_path()
    if binary:
        sibling = Path(binary).parent / "models"
        if sibling.is_dir():
            return sibling
    for directory in _vendor_dirs():
        candidate = directory / "models"
        if candidate.is_dir():
            return candidate
    return None


def bundled_doc(filename: str) -> Path | None:
    """Find a document shipped with the application.

    Under PyInstaller these land in ``docs/`` inside the bundle; in a source
    checkout they are in the repo's ``docs/`` folder.
    """
    for directory in (_bundle_root() / "docs", _bundle_root()):
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return None


def vtracer_available() -> bool:
    try:
        import vtracer  # noqa: F401
    except Exception:
        return False
    return True


# --------------------------------------------------------------------------
# Environment report
# --------------------------------------------------------------------------


@dataclass
class ToolStatus:
    name: str
    found: bool
    path: str | None
    version: str | None
    required: bool
    note: str

    @property
    def symbol(self) -> str:
        if self.found:
            return "OK"
        return "MISSING" if self.required else "optional, not found"


def _probe_version(path: str, args: list[str]) -> str | None:
    try:
        result = subprocess.run(
            [path, *args],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (result.stdout or result.stderr or "").strip()
    return output.splitlines()[0][:80] if output else None


def check_environment() -> list[ToolStatus]:
    """Report on every external dependency. Never raises."""
    statuses: list[ToolStatus] = []

    gs = ghostscript_path()
    statuses.append(
        ToolStatus(
            name="Ghostscript",
            found=bool(gs),
            path=gs,
            version=_probe_version(gs, ["--version"]) if gs else None,
            required=False,
            note=(
                "Needed for CMYK conversion, EPS validation and SVG->EPS. "
                "Raster EPS export works without it."
            ),
        )
    )

    esr = realesrgan_path()
    statuses.append(
        ToolStatus(
            name="Real-ESRGAN",
            found=bool(esr),
            path=esr,
            version=None,
            required=False,
            note="AI upscaling. Falls back to Lanczos resampling if absent.",
        )
    )

    statuses.append(
        ToolStatus(
            name="vtracer",
            found=vtracer_available(),
            path=None,
            version=None,
            required=False,
            note="Colour vector tracing. Install with: pip install vtracer",
        )
    )

    pot = potrace_path()
    statuses.append(
        ToolStatus(
            name="potrace",
            found=bool(pot),
            path=pot,
            version=_probe_version(pot, ["--version"]) if pot else None,
            required=False,
            note="Black-and-white vector tracing fallback.",
        )
    )

    return statuses


def format_environment_report(statuses: list[ToolStatus] | None = None) -> str:
    statuses = statuses if statuses is not None else check_environment()
    lines = ["PrintReady environment check", "=" * 60]
    for status in statuses:
        lines.append(f"{status.name:<14} {status.symbol}")
        if status.path:
            lines.append(f"{'':<14} path:    {status.path}")
        if status.version:
            lines.append(f"{'':<14} version: {status.version}")
        if not status.found:
            lines.append(f"{'':<14} {status.note}")
        lines.append("")
    return "\n".join(lines)
