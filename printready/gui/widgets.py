"""Reusable widgets: drop zone, preview panes, labelled sliders."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QImage, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..imageio import is_supported

__all__ = ["DropZone", "ImagePane", "ComparePane", "LabelledSlider", "pil_to_pixmap"]


def pil_to_pixmap(image: Image.Image) -> QPixmap:
    """Convert a Pillow image to a QPixmap without going through disk."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimage = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
    # QImage does not copy the buffer, so hand back an owned copy.
    return QPixmap.fromImage(qimage.copy())


class DropZone(QFrame):
    """Drag-and-drop target that also reports clicks for the file dialog."""

    filesDropped = Signal(list)
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setObjectName("dropZone")
        self.setMinimumHeight(96)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(4)

        self._title = QLabel("Drop an image here")
        self._title.setObjectName("dropTitle")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._subtitle = QLabel("or click to browse — PNG, JPG, WEBP, TIFF, BMP")
        self._subtitle.setObjectName("dropSubtitle")
        self._subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(self._title)
        layout.addWidget(self._subtitle)

    def set_loaded(self, path: Path, size: tuple[int, int]) -> None:
        self._title.setText(path.name)
        self._subtitle.setText(f"{size[0]:,} x {size[1]:,} px  —  click to change")

    def reset(self) -> None:
        self._title.setText("Drop an image here")
        self._subtitle.setText("or click to browse — PNG, JPG, WEBP, TIFF, BMP")

    # -- events -----------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.setProperty("dragging", True)
            self._restyle()

    def dragLeaveEvent(self, event: object) -> None:  # noqa: N802
        self.setProperty("dragging", False)
        self._restyle()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self.setProperty("dragging", False)
        self._restyle()
        paths: list[Path] = []
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if not local:
                continue
            path = Path(local)
            if path.is_dir() or is_supported(path):
                paths.append(path)
        if paths:
            self.filesDropped.emit(paths)
            event.acceptProposedAction()

    def mousePressEvent(self, event: object) -> None:  # noqa: N802
        self.clicked.emit()

    def _restyle(self) -> None:
        self.style().unpolish(self)
        self.style().polish(self)


class ImagePane(QFrame):
    """One captioned image panel that scales its contents to fit."""

    def __init__(self, caption: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("imagePane")
        self._pixmap: QPixmap | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)

        self._caption = QLabel(caption)
        self._caption.setObjectName("paneCaption")
        self._caption.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._view = QLabel("No preview yet")
        self._view.setObjectName("paneView")
        self._view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._view.setMinimumSize(180, 180)
        self._view.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored
        )

        self._detail = QLabel("")
        self._detail.setObjectName("paneDetail")
        self._detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._detail.setWordWrap(True)

        layout.addWidget(self._caption)
        layout.addWidget(self._view, 1)
        layout.addWidget(self._detail)

    def set_image(self, image: Image.Image | None, detail: str = "") -> None:
        self._detail.setText(detail)
        if image is None:
            self._pixmap = None
            self._view.setText("No preview yet")
            return
        self._pixmap = pil_to_pixmap(image)
        self._rescale()

    def set_message(self, text: str) -> None:
        self._pixmap = None
        self._view.setText(text)

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._rescale()

    def _rescale(self) -> None:
        if self._pixmap is None:
            return
        target = self._view.size()
        if target.width() < 8 or target.height() < 8:
            return
        self._view.setPixmap(
            self._pixmap.scaled(
                target,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )


class ComparePane(QWidget):
    """Side-by-side before/after."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.before = ImagePane("Source — actual pixels")
        self.after = ImagePane("PrintReady output")
        layout.addWidget(self.before, 1)
        layout.addWidget(self.after, 1)

    def clear(self, message: str = "Load an image to preview") -> None:
        for pane in (self.before, self.after):
            pane.set_image(None)
            pane.set_message(message)


class LabelledSlider(QWidget):
    """A slider with a name and a live value readout."""

    valueChanged = Signal(int)

    def __init__(
        self,
        label: str,
        minimum: int,
        maximum: int,
        value: int,
        suffix: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._suffix = suffix

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self._label = QLabel(label)
        self._value = QLabel(f"{value}{suffix}")
        self._value.setObjectName("sliderValue")
        self._value.setAlignment(Qt.AlignmentFlag.AlignRight)
        row.addWidget(self._label)
        row.addStretch(1)
        row.addWidget(self._value)

        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(minimum, maximum)
        self._slider.setValue(value)
        self._slider.valueChanged.connect(self._on_change)

        layout.addLayout(row)
        layout.addWidget(self._slider)

    def _on_change(self, value: int) -> None:
        self._value.setText(f"{value}{self._suffix}")
        self.valueChanged.emit(value)

    def value(self) -> int:
        return self._slider.value()

    def setValue(self, value: int) -> None:  # noqa: N802 - Qt naming
        self._slider.setValue(value)
