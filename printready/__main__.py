"""Entry point for ``python -m printready`` and the packaged executable.

With no arguments (how a double-clicked app bundle starts) it opens the GUI;
with arguments it behaves as the CLI. A file path alone opens that image in the
GUI, so drag-and-drop onto the app icon works.

Imports here are absolute rather than relative: PyInstaller runs this file as a
top-level script with no parent package, so ``from .cli import ...`` would fail
in the frozen app even though it works under ``python -m``.
"""

from __future__ import annotations

import sys
from pathlib import Path

CLI_COMMANDS = {"convert", "batch", "inspect", "doctor", "gui"}


def main() -> int:
    argv = sys.argv[1:]
    wants_cli = bool(argv) and (argv[0] in CLI_COMMANDS or argv[0].startswith("-"))

    if wants_cli:
        from printready.cli import main as cli_main

        return cli_main(argv)

    try:
        from printready.gui.app import main as gui_main
    except ImportError as exc:
        print(
            f"The GUI needs PySide6, which is not installed ({exc}).\n"
            "Install it with:  pip install PySide6\n"
            "Or use the command line:  printready convert --help",
            file=sys.stderr,
        )
        return 1

    # A bare file path means "open this image in the GUI".
    return gui_main([a for a in argv if Path(a).exists()])


if __name__ == "__main__":
    raise SystemExit(main())
