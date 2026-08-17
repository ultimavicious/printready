"""PrintReady desktop application."""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, imageio
from ..color import CMYK_WARNING
from ..errors import PrintReadyError
from ..pipeline import (
    JobSettings,
    JobResult,
    make_preview,
    process_batch,
    process_image,
)
from ..spec import PrintSpec, _configured_max_pixels
from ..tools import check_environment
from ..upscale import MODELS
from ..vectorize import TraceSettings
from .style import STYLESHEET
from .widgets import ComparePane, DropZone, LabelledSlider
from .workers import Job, JobRunner, default_output_for, describe_crash

PRESETS: dict[str, tuple[float, float, float]] = {
    "Custom": (0, 0, 0),
    "Banner 96 x 48 in @ 150": (96, 48, 150),
    "Banner 72 x 36 in @ 150": (72, 36, 150),
    "Trade show 90 x 90 in @ 120": (90, 90, 120),
    "Retractable 33 x 80 in @ 150": (33, 80, 150),
    "Yard sign 24 x 18 in @ 300": (24, 18, 300),
    "Vehicle wrap panel 60 x 48 in @ 120": (60, 48, 120),
    "Poster 24 x 36 in @ 300": (24, 36, 300),
    "A1 poster 59.4 x 84.1 cm @ 300": (23.39, 33.11, 300),
}


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"PrintReady {__version__}")
        self.resize(1240, 820)
        self.setMinimumSize(980, 680)

        self.source: Path | None = None
        self.source_image: Image.Image | None = None
        self.batch_files: list[Path] = []
        self.runner = JobRunner()

        self._build_ui()
        self._build_menu()
        self.setStyleSheet(STYLESHEET)
        QTimer.singleShot(300, self._startup_check)

    # -- construction -----------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(14)

        # ---- left: controls ----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setFixedWidth(384)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        panel = QWidget()
        # Leave room for the vertical scrollbar so nothing is clipped.
        panel.setMaximumWidth(368)
        scroll.setWidget(panel)
        controls = QVBoxLayout(panel)
        controls.setContentsMargins(0, 0, 10, 0)
        controls.setSpacing(14)

        self.drop = DropZone()
        self.drop.filesDropped.connect(self._on_dropped)
        self.drop.clicked.connect(self._browse)
        controls.addWidget(self.drop)

        controls.addWidget(self._build_size_group())
        controls.addWidget(self._build_mode_group())
        controls.addWidget(self._build_export_group())
        controls.addStretch(1)

        root.addWidget(scroll)

        # ---- right: preview + actions ----
        right = QVBoxLayout()
        right.setSpacing(10)

        self.compare = ComparePane()
        self.compare.clear()
        right.addWidget(self.compare, 1)

        self.status = QLabel("Ready.")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        right.addWidget(self.status)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        right.addWidget(self.progress)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)

        self.preview_button = QPushButton("Preview")
        self.preview_button.setObjectName("secondary")
        self.preview_button.clicked.connect(self._start_preview)
        self.preview_button.setEnabled(False)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("secondary")
        self.cancel_button.clicked.connect(self._cancel)
        self.cancel_button.setEnabled(False)

        self.export_button = QPushButton("Export EPS")
        self.export_button.setObjectName("primary")
        self.export_button.clicked.connect(self._start_export)
        self.export_button.setEnabled(False)

        buttons.addWidget(self.preview_button)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.export_button)
        right.addLayout(buttons)

        root.addLayout(right, 1)

    def _build_size_group(self) -> QGroupBox:
        group = QGroupBox("Print size")
        layout = QVBoxLayout(group)
        layout.setSpacing(8)

        self.preset = QComboBox()
        self.preset.addItems(PRESETS.keys())
        self.preset.currentTextChanged.connect(self._apply_preset)
        layout.addWidget(self.preset)

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )

        size_row = QHBoxLayout()
        size_row.setSpacing(6)
        self.width_spin = QDoubleSpinBox()
        self.width_spin.setRange(0.1, 5000)
        self.width_spin.setValue(96)
        self.width_spin.setDecimals(2)
        self.width_spin.setMaximumWidth(86)

        self.height_spin = QDoubleSpinBox()
        self.height_spin.setRange(0.1, 5000)
        self.height_spin.setValue(48)
        self.height_spin.setDecimals(2)
        self.height_spin.setMaximumWidth(86)

        self.unit_combo = QComboBox()
        self.unit_combo.addItems(["in", "cm", "mm"])
        self.unit_combo.setMaximumWidth(64)

        size_row.addWidget(self.width_spin)
        size_row.addWidget(QLabel("x"))
        size_row.addWidget(self.height_spin)
        size_row.addWidget(self.unit_combo)
        size_row.addStretch(1)
        form.addRow("Size", size_row)

        self.dpi_spin = QSpinBox()
        self.dpi_spin.setRange(20, 1200)
        self.dpi_spin.setValue(150)
        self.dpi_spin.setSingleStep(10)
        self.dpi_spin.setMaximumWidth(86)
        form.addRow("Target DPI", self.dpi_spin)

        layout.addLayout(form)

        self.lock_aspect = QCheckBox("Match source aspect ratio")
        self.lock_aspect.setChecked(True)
        layout.addWidget(self.lock_aspect)

        self.calc_label = QLabel("—")
        self.calc_label.setObjectName("calc")
        self.calc_label.setWordWrap(True)
        layout.addWidget(self.calc_label)

        for widget in (self.width_spin, self.height_spin, self.dpi_spin):
            widget.valueChanged.connect(self._recalculate)
        self.unit_combo.currentTextChanged.connect(self._recalculate)
        self.lock_aspect.toggled.connect(self._recalculate)

        return group

    def _build_mode_group(self) -> QWidget:
        self.mode_tabs = QTabWidget()

        # --- AI upscale ---
        upscale = QWidget()
        up_layout = QFormLayout(upscale)
        up_layout.setSpacing(8)

        self.model_combo = QComboBox()
        for key, (_stem, _scale, label) in MODELS.items():
            self.model_combo.addItem(label, key)
        up_layout.addRow("Model", self.model_combo)

        self.backend_combo = QComboBox()
        self.backend_combo.addItem("Auto (Real-ESRGAN if available)", "auto")
        self.backend_combo.addItem("Real-ESRGAN (AI)", "realesrgan")
        self.backend_combo.addItem("Lanczos (fast, no AI)", "lanczos")
        up_layout.addRow("Engine", self.backend_combo)

        hint = QLabel(
            "Best for photographs and AI-generated art — anything with "
            "continuous tone or fine texture."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        up_layout.addRow(hint)

        # --- vector trace ---
        vector = QWidget()
        vec_layout = QVBoxLayout(vector)
        vec_layout.setSpacing(8)

        form = QFormLayout()
        form.setSpacing(8)
        self.engine_combo = QComboBox()
        self.engine_combo.addItem("Auto", "auto")
        self.engine_combo.addItem("vtracer (colour)", "vtracer")
        self.engine_combo.addItem("potrace (black & white)", "potrace")
        form.addRow("Engine", self.engine_combo)

        self.curve_combo = QComboBox()
        self.curve_combo.addItem("Smooth curves", "spline")
        self.curve_combo.addItem("Straight lines only", "polygon")
        form.addRow("Curves", self.curve_combo)
        vec_layout.addLayout(form)

        self.colors_slider = LabelledSlider("Colours", 2, 128, 16)
        self.detail_slider = LabelledSlider("Detail", 0, 100, 50)
        self.smooth_slider = LabelledSlider("Corner smoothing", 0, 100, 50)
        vec_layout.addWidget(self.colors_slider)
        vec_layout.addWidget(self.detail_slider)
        vec_layout.addWidget(self.smooth_slider)

        vec_hint = QLabel(
            "Best for logos, line art, text and flat-colour graphics. Output is "
            "true vector paths — infinitely scalable, no DPI at all."
        )
        vec_hint.setObjectName("hint")
        vec_hint.setWordWrap(True)
        vec_layout.addWidget(vec_hint)

        self.mode_tabs.addTab(upscale, "AI Upscale")
        self.mode_tabs.addTab(vector, "Vector Trace")
        self.mode_tabs.currentChanged.connect(self._recalculate)
        return self.mode_tabs

    def _build_export_group(self) -> QGroupBox:
        group = QGroupBox("Export")
        form = QFormLayout(group)
        form.setSpacing(8)

        self.color_combo = QComboBox()
        self.color_combo.addItem("RGB (recommended)", "rgb")
        self.color_combo.addItem("CMYK", "cmyk")
        self.color_combo.addItem("Grayscale", "gray")
        self.color_combo.currentIndexChanged.connect(self._on_color_changed)
        form.addRow("Colour", self.color_combo)

        profile_row = QHBoxLayout()
        self.profile_label = QLabel("None (naive conversion)")
        self.profile_label.setObjectName("hint")
        profile_button = QPushButton("Choose…")
        profile_button.setObjectName("secondary")
        profile_button.clicked.connect(self._choose_profile)
        profile_row.addWidget(self.profile_label, 1)
        profile_row.addWidget(profile_button)
        self.profile_widget = QWidget()
        self.profile_widget.setLayout(profile_row)
        self.profile_widget.setVisible(False)
        self.cmyk_profile: str | None = None
        form.addRow("ICC profile", self.profile_widget)

        self.encoding_combo = QComboBox()
        self.encoding_combo.addItem("Lossless (Flate)", "flate")
        self.encoding_combo.addItem("Compressed (JPEG)", "dct")
        form.addRow("Encoding", self.encoding_combo)

        self.validate_check = QCheckBox("Validate output with Ghostscript")
        self.validate_check.setChecked(True)
        form.addRow("", self.validate_check)

        return group

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("&File")

        open_action = QAction("&Open Image…", self)
        open_action.setShortcut("Ctrl+O")
        open_action.triggered.connect(self._browse)
        file_menu.addAction(open_action)

        batch_action = QAction("Open &Folder (Batch)…", self)
        batch_action.setShortcut("Ctrl+Shift+O")
        batch_action.triggered.connect(self._browse_folder)
        file_menu.addAction(batch_action)

        file_menu.addSeparator()
        export_action = QAction("&Export EPS…", self)
        export_action.setShortcut("Ctrl+E")
        export_action.triggered.connect(self._start_export)
        file_menu.addAction(export_action)

        help_menu = self.menuBar().addMenu("&Help")

        handbook_action = QAction("&Handbook…", self)
        handbook_action.setShortcut("F1")
        handbook_action.triggered.connect(self._open_handbook)
        help_menu.addAction(handbook_action)
        help_menu.addSeparator()

        check_action = QAction("Check &Dependencies…", self)
        check_action.triggered.connect(lambda: self._startup_check(force=True))
        help_menu.addAction(check_action)

        test_action = QAction("&Test AI Upscaling…", self)
        test_action.triggered.connect(self._test_upscaler)
        help_menu.addAction(test_action)

    # -- state ------------------------------------------------------------

    def _apply_preset(self, name: str) -> None:
        width, height, dpi = PRESETS.get(name, (0, 0, 0))
        if not width:
            return
        self.lock_aspect.setChecked(False)
        self.unit_combo.setCurrentText("in")
        self.width_spin.setValue(width)
        self.height_spin.setValue(height)
        self.dpi_spin.setValue(int(dpi))

    def _current_spec(self) -> PrintSpec:
        return PrintSpec(
            width=self.width_spin.value(),
            height=self.height_spin.value(),
            dpi=float(self.dpi_spin.value()),
            unit=self.unit_combo.currentText(),  # type: ignore[arg-type]
        )

    def _current_settings(self) -> JobSettings:
        vector = self.mode_tabs.currentIndex() == 1
        return JobSettings(
            spec=self._current_spec(),
            mode="vector" if vector else "upscale",
            upscale_model=self.model_combo.currentData(),
            upscaler=self.backend_combo.currentData(),
            color_mode=self.color_combo.currentData(),
            cmyk_profile=self.cmyk_profile,
            encoding=self.encoding_combo.currentData(),
            validate=self.validate_check.isChecked(),
            trace=TraceSettings(
                engine=self.engine_combo.currentData(),
                color_count=self.colors_slider.value(),
                detail=self.detail_slider.value(),
                corner_smoothing=self.smooth_slider.value(),
                curve_fitting=self.curve_combo.currentData(),
            ),
        )

    def _recalculate(self) -> None:
        if self.lock_aspect.isChecked() and self.source_image is not None:
            width, height = self.source_image.size
            expected = self.width_spin.value() * height / width
            if abs(expected - self.height_spin.value()) > 0.01:
                self.height_spin.blockSignals(True)
                self.height_spin.setValue(expected)
                self.height_spin.blockSignals(False)

        try:
            spec = self._current_spec()
        except PrintReadyError as error:
            self.calc_label.setText(error.message)
            return

        target_w, target_h = spec.target_px
        megapixels = spec.target_pixel_count / 1e6

        if self.mode_tabs.currentIndex() == 1:
            self.calc_label.setText(
                f"Vector output — resolution independent.\n"
                f"Bounding box {spec.width_pt:.0f} x {spec.height_pt:.0f} pt."
            )
            return

        lines = [f"Required: {target_w:,} x {target_h:,} px  ({megapixels:,.0f} MP)"]
        if self.source_image is not None:
            current = spec.effective_dpi(self.source_image.size)
            scale = spec.scale_needed(self.source_image.size)
            if scale <= 1.0:
                lines.append(
                    f"Source already gives {current:.0f} DPI — no upscaling needed."
                )
            else:
                lines.append(
                    f"Source gives {current:.0f} DPI — needs {scale:.1f}x upscale."
                )
        limit = _configured_max_pixels()
        if spec.target_pixel_count > limit:
            lines.append(
                f"Above the {limit / 1e6:,.0f} MP limit "
                f"({spec.target_pixel_count * 3 / 1e9:.1f} GB) - lower the DPI."
            )
        self.calc_label.setText("\n".join(lines))

    def _on_color_changed(self) -> None:
        is_cmyk = self.color_combo.currentData() == "cmyk"
        self.profile_widget.setVisible(is_cmyk)
        if is_cmyk and not self.cmyk_profile:
            self.status.setText(CMYK_WARNING)

    def _choose_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose CMYK ICC profile", "", "ICC profiles (*.icc *.icm)"
        )
        if path:
            self.cmyk_profile = path
            self.profile_label.setText(Path(path).name)

    # -- loading ----------------------------------------------------------

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open image",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.tif *.tiff *.bmp *.gif)",
        )
        if path:
            self._load(Path(path))

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder of images")
        if folder:
            self._load_batch(Path(folder))

    def _on_dropped(self, paths: list[Path]) -> None:
        if len(paths) == 1 and paths[0].is_dir():
            self._load_batch(paths[0])
        elif len(paths) > 1:
            self.batch_files = [p for p in paths if p.is_file()]
            self._set_batch_status()
        else:
            self._load(paths[0])

    def _load(self, path: Path) -> None:
        try:
            image = imageio.load_image(path)
        except PrintReadyError as error:
            self._show_error(error)
            return

        self.batch_files = []
        self.source = path
        self.source_image = image
        self.drop.set_loaded(path, image.size)
        self.compare.before.set_image(
            imageio.thumbnail(image, 700), f"{image.size[0]:,} x {image.size[1]:,} px"
        )
        self.compare.after.set_message("Press Preview to render a sample")

        if self.lock_aspect.isChecked():
            self.height_spin.blockSignals(True)
            self.height_spin.setValue(
                self.width_spin.value() * image.size[1] / image.size[0]
            )
            self.height_spin.blockSignals(False)

        self.preview_button.setEnabled(True)
        self.export_button.setEnabled(True)
        self.export_button.setText("Export EPS")
        self.status.setText(f"Loaded {path.name}")
        self._recalculate()

    def _load_batch(self, folder: Path) -> None:
        try:
            files = imageio.iter_images(folder)
        except PrintReadyError as error:
            self._show_error(error)
            return
        if not files:
            self.status.setText(f"No supported images found in {folder.name}.")
            return
        # Load the first image so the preview and aspect ratio have something
        # concrete to work from, then restore the full queue (_load clears it).
        self._load(files[0])
        self.batch_files = files
        self._set_batch_status()

    def _set_batch_status(self) -> None:
        count = len(self.batch_files)
        self.export_button.setText(f"Export {count} files")
        self.export_button.setEnabled(True)
        self.status.setText(
            f"Batch: {count} images queued. Settings below apply to all of them; "
            "each image keeps its own aspect ratio."
        )

    # -- jobs -------------------------------------------------------------

    def _busy(self, active: bool) -> None:
        self.export_button.setEnabled(not active and bool(self.source or self.batch_files))
        self.preview_button.setEnabled(not active and self.source is not None)
        self.cancel_button.setEnabled(active)
        if not active:
            self.progress.setValue(0)

    def _on_progress(self, fraction: float, message: str) -> None:
        self.progress.setValue(int(fraction * 1000))
        self.status.setText(message)

    def _start_preview(self) -> None:
        if not self.source:
            return
        try:
            settings = self._current_settings()
        except PrintReadyError as error:
            self._show_error(error)
            return

        self._busy(True)
        self.compare.after.set_message("Rendering preview…")

        def work(progress, is_cancelled, **_):
            return make_preview(self.source, settings, progress=progress)

        job = Job(work)
        job.signals.progress.connect(self._on_progress)
        job.signals.finished.connect(self._preview_done)
        job.signals.failed.connect(self._job_failed)
        job.signals.crashed.connect(self._job_crashed)
        job.signals.cancelled.connect(self._job_cancelled)
        self.runner.start(job)

    def _preview_done(self, result: object) -> None:
        before, after, note = result  # type: ignore[misc]
        self.compare.before.set_image(before, "Source pixels, magnified")
        self.compare.after.set_image(after, note)
        self.status.setText(
            "Preview shows a centre crop at full processing quality. "
            "Export to process the whole image."
        )
        self._busy(False)

    def _start_export(self) -> None:
        if self.batch_files:
            self._start_batch_export()
            return
        if not self.source:
            return
        try:
            settings = self._current_settings()
            settings.spec.validate_output_size(settings.max_output_pixels)
        except PrintReadyError as error:
            self._show_error(error)
            return

        suggested = default_output_for(self.source)
        path, _ = QFileDialog.getSaveFileName(
            self, "Export EPS", str(suggested), "Encapsulated PostScript (*.eps)"
        )
        if not path:
            return

        self._busy(True)

        def work(progress, is_cancelled, **_):
            return process_image(
                self.source, path, settings, progress=progress, is_cancelled=is_cancelled
            )

        job = Job(work)
        job.signals.progress.connect(self._on_progress)
        job.signals.finished.connect(self._export_done)
        job.signals.failed.connect(self._job_failed)
        job.signals.crashed.connect(self._job_crashed)
        job.signals.cancelled.connect(self._job_cancelled)
        self.runner.start(job)

    def _start_batch_export(self) -> None:
        try:
            settings = self._current_settings()
        except PrintReadyError as error:
            self._show_error(error)
            return

        folder = QFileDialog.getExistingDirectory(self, "Choose output folder")
        if not folder:
            return

        files = list(self.batch_files)
        self._busy(True)

        def work(progress, is_cancelled, **_):
            return process_batch(
                files, folder, settings, progress=progress, is_cancelled=is_cancelled
            )

        job = Job(work)
        job.signals.progress.connect(self._on_progress)
        job.signals.finished.connect(self._batch_done)
        job.signals.failed.connect(self._job_failed)
        job.signals.crashed.connect(self._job_crashed)
        job.signals.cancelled.connect(self._job_cancelled)
        self.runner.start(job)

    def _export_done(self, result: object) -> None:
        job: JobResult = result  # type: ignore[assignment]
        self._busy(False)
        self.status.setText(f"Exported {job.output.name}")

        rendered = None
        try:
            from ..pipeline import render_eps

            rendered = render_eps(job.output, dpi=36)
        except Exception:
            rendered = None
        if rendered is not None:
            self.compare.after.set_image(
                rendered,
                f"Exported EPS, rendered back at 36 DPI — "
                f"{job.file_size / 1e6:.1f} MB",
            )

        self._show_result(job)

    def _batch_done(self, result: object) -> None:
        results, failures = result  # type: ignore[misc]
        self._busy(False)
        lines = [f"{len(results)} succeeded, {len(failures)} failed.", ""]
        for item in results:
            lines.append(f"OK    {item.source.name} -> {item.output.name}")
        for source, error in failures:
            lines.append(f"FAIL  {source.name}: {error.message}")
        self._show_text("Batch complete", "\n".join(lines))
        self.status.setText(f"Batch complete: {len(results)} ok, {len(failures)} failed.")

    # -- reporting --------------------------------------------------------

    def _job_failed(self, error: object) -> None:
        self._busy(False)
        self._show_error(error)  # type: ignore[arg-type]

    def _job_crashed(self, text: object) -> None:
        self._busy(False)
        print(text, file=sys.stderr)
        title, remedy = describe_crash(str(text))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("PrintReady")
        box.setText(title)
        box.setInformativeText(remedy)
        box.setDetailedText(str(text))
        box.exec()

    def _job_cancelled(self) -> None:
        self._busy(False)
        self.status.setText("Cancelled.")

    def _cancel(self) -> None:
        self.runner.cancel()
        self.status.setText("Cancelling…")

    def _show_error(self, error: PrintReadyError) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("PrintReady")
        box.setText(getattr(error, "message", str(error)))
        remedy = getattr(error, "remedy", "")
        if remedy:
            box.setInformativeText(remedy)
        box.exec()
        self.status.setText(getattr(error, "message", str(error)))

    def _show_result(self, job: JobResult) -> None:
        box = QMessageBox(self)
        box.setIcon(
            QMessageBox.Icon.Warning if job.warnings else QMessageBox.Icon.Information
        )
        box.setWindowTitle("Export complete")
        box.setText(f"Wrote {job.output.name}")
        box.setInformativeText(job.summary())
        box.exec()

    def _show_text(self, title: str, body: str) -> None:
        dialog = QMessageBox(self)
        dialog.setWindowTitle(title)
        dialog.setText(title)
        dialog.setDetailedText(body)
        dialog.exec()

    def _open_handbook(self) -> None:
        """Open the guide that ships alongside the application."""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from ..tools import bundled_doc

        guide = bundled_doc("PrintReady-Handbook.pdf")
        if guide is None:
            self._show_error(
                PrintReadyError(
                    "The handbook could not be found.",
                    "It should be installed alongside PrintReady, in the 'docs' "
                    "folder. Reinstalling will restore it.",
                )
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(guide)))
        self.status.setText(f"Opened {guide.name}")

    def _test_upscaler(self) -> None:
        """Actually run the AI model once and report the GPU it used.

        The startup check only proves the file is present. This answers the
        question people really have: does the AI work on *this* computer?
        """
        from ..upscale import self_test

        self._busy(True)
        self.status.setText("Testing the AI upscaler…")

        def work(progress, is_cancelled, **_):
            progress(0.3, "Running the AI model on a test image…")
            return self_test()

        job = Job(work)
        job.signals.progress.connect(self._on_progress)
        job.signals.finished.connect(self._upscaler_test_done)
        job.signals.failed.connect(self._job_failed)
        job.signals.crashed.connect(self._job_crashed)
        job.signals.cancelled.connect(self._job_cancelled)
        self.runner.start(job)

    def _upscaler_test_done(self, result: object) -> None:
        outcome = result  # SelfTestResult
        self._busy(False)
        box = QMessageBox(self)
        box.setWindowTitle("AI upscaling test")
        if outcome.ok:  # type: ignore[attr-defined]
            box.setIcon(QMessageBox.Icon.Information)
            box.setText("AI upscaling works on this computer.")
            box.setInformativeText(
                f"Graphics card: {outcome.device}\n"  # type: ignore[attr-defined]
                f"Test completed in {outcome.seconds:.1f} seconds.\n\n"  # type: ignore[attr-defined]
                "Everything runs on this machine - no internet connection or "
                "account is used."
            )
            self.status.setText(
                f"AI upscaling OK ({outcome.device})"  # type: ignore[attr-defined]
            )
        else:
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(outcome.message)  # type: ignore[attr-defined]
            box.setInformativeText(
                outcome.remedy  # type: ignore[attr-defined]
                or "Set the engine to Lanczos to continue without AI upscaling."
            )
            self.status.setText("AI upscaling is not available on this computer.")
        box.exec()

    def _startup_check(self, force: bool = False) -> None:
        statuses = check_environment()
        missing = [s for s in statuses if not s.found]
        if not missing and not force:
            return

        lines = []
        for status in statuses:
            mark = "available" if status.found else "not found"
            lines.append(f"{status.name}: {mark}")
            if not status.found:
                lines.append(f"    {status.note}")
        body = "\n".join(lines)

        if force:
            self._show_text("Dependency check", body)
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("Optional tools missing")
        box.setText(
            f"{len(missing)} optional tool(s) were not found. PrintReady still "
            "works — each missing tool simply disables one feature."
        )
        box.setDetailedText(body)
        box.exec()

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self.runner.cancel()
        self.runner.wait(2000)
        super().closeEvent(event)  # type: ignore[arg-type]


def main(argv: list[str] | None = None) -> int:
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("PrintReady")
    app.setOrganizationName("PrintReady")

    window = MainWindow()
    window.show()

    arguments = argv if argv is not None else sys.argv[1:]
    for argument in arguments:
        candidate = Path(argument)
        if candidate.is_file() and imageio.is_supported(candidate):
            window._load(candidate)
            break

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
