"""Background workers.

Every call into the engine happens on a thread pool so the window keeps
repainting during a multi-minute upscale. Signals carry results back to the GUI
thread; nothing here touches a widget directly.
"""

from __future__ import annotations

import threading
import traceback
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..errors import CancelledError, PrintReadyError


class JobSignals(QObject):
    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(object)      # PrintReadyError
    crashed = Signal(str)        # unexpected traceback
    cancelled = Signal()


class Job(QRunnable):
    """Runs ``function(progress=..., is_cancelled=...)`` off the GUI thread.

    The function is handed a progress callback and a cancellation predicate; it
    does not need to know it is on a worker thread.
    """

    def __init__(self, function: Callable[..., Any], **kwargs: Any) -> None:
        super().__init__()
        self.signals = JobSignals()
        self._function = function
        self._kwargs = kwargs
        self._cancel = threading.Event()
        self.setAutoDelete(True)

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:  # noqa: D102 - QRunnable entry point
        try:
            result = self._function(
                progress=self.signals.progress.emit,
                is_cancelled=self._cancel.is_set,
                **self._kwargs,
            )
        except CancelledError:
            self.signals.cancelled.emit()
        except PrintReadyError as error:
            self.signals.failed.emit(error)
        except Exception:  # noqa: BLE001 - surface bugs rather than hanging
            self.signals.crashed.emit(traceback.format_exc())
        else:
            self.signals.finished.emit(result)


class JobRunner:
    """Owns the thread pool and the currently running job."""

    def __init__(self, max_threads: int = 1) -> None:
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(max_threads)
        self._current: Job | None = None

    @property
    def busy(self) -> bool:
        return self._current is not None

    def start(self, job: Job) -> Job:
        # Silence the outgoing job: it is still winding down in the pool, and if
        # its completion signal reached the GUI it would re-enable the buttons
        # while the incoming job is still running.
        self.cancel(silent=True)
        self._current = job
        for signal in (
            job.signals.finished,
            job.signals.failed,
            job.signals.crashed,
            job.signals.cancelled,
        ):
            signal.connect(self._clear)
        self._pool.start(job)
        return job

    def cancel(self, silent: bool = False) -> None:
        """Stop the running job.

        Args:
            silent: Suppress the job's completion signals. Used when superseding
                one job with another; a user-initiated cancel wants the
                ``cancelled`` signal so the UI can return to idle.
        """
        if self._current is None:
            return
        if silent:
            self._current.signals.blockSignals(True)
        self._current.cancel()
        self._current = None

    def _clear(self, *_args: object) -> None:
        self._current = None

    def wait(self, msecs: int = 5000) -> bool:
        return self._pool.waitForDone(msecs)


def describe_crash(text: str) -> tuple[str, str]:
    """Turn a traceback into something a user can act on."""
    lines = [line for line in text.strip().splitlines() if line.strip()]
    last = lines[-1] if lines else "Unknown error"
    if "MemoryError" in text:
        return (
            "Ran out of memory.",
            "The requested output is too large for this machine. Lower the DPI "
            "or the print size and try again.",
        )
    if "Permission" in last or "Errno 13" in text:
        return (
            "Permission denied writing the output file.",
            "Choose a different output folder, or close the file if it is open "
            "in another application.",
        )
    if "No space left" in text or "Errno 28" in text:
        return ("The disk is full.", "Free up space and try again.")
    return (
        f"An unexpected error occurred: {last}",
        "This is a bug in PrintReady. The full details were written to the "
        "console.",
    )


def default_output_for(source: Path, folder: Path | None = None) -> Path:
    """Pick a non-clobbering ``.eps`` path next to ``source``."""
    target_dir = folder or source.parent
    candidate = target_dir / f"{source.stem}.eps"
    index = 2
    while candidate.exists():
        candidate = target_dir / f"{source.stem}-{index}.eps"
        index += 1
    return candidate
