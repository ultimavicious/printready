"""Error types for PrintReady.

Every error carries a human-readable ``message`` plus an actionable ``remedy``.
The GUI shows both; the CLI prints both. Nothing in this package should raise a
bare exception at an API boundary -- if it can fail because of the user's input
or their machine's configuration, it fails as a ``PrintReadyError``.
"""

from __future__ import annotations


class PrintReadyError(Exception):
    """Base class. ``remedy`` tells the user what to actually do about it."""

    def __init__(self, message: str, remedy: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.remedy = remedy

    def __str__(self) -> str:
        if self.remedy:
            return f"{self.message}\n\n{self.remedy}"
        return self.message


class UnsupportedFormatError(PrintReadyError):
    """The input file is not an image we can read."""


class ImageTooLargeError(PrintReadyError):
    """Input or requested output exceeds the configured safety limits."""


class MissingToolError(PrintReadyError):
    """A required external binary is not installed or not on PATH."""

    def __init__(self, tool: str, message: str, remedy: str = "") -> None:
        super().__init__(message, remedy)
        self.tool = tool


class ConversionError(PrintReadyError):
    """An external tool ran but failed, or produced unusable output."""


class SpecError(PrintReadyError):
    """The requested print specification is invalid or unachievable."""


class CancelledError(PrintReadyError):
    """The user cancelled a running job."""

    def __init__(self) -> None:
        super().__init__("Job cancelled.", "")
