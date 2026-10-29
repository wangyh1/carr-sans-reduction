"""Where the three workflow YAML documents are chosen and validated."""

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sans_reduction.gui.config_store import ConfigStore


class _PathPicker(QWidget):
    """A line edit with a browse button."""

    def __init__(
            self,
            label: str,
            default: str,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.edit = QLineEdit(default, self)
        self.edit.setPlaceholderText(label)
        browse = QPushButton("浏览…", self)
        browse.clicked.connect(self._browse)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit, 1)
        layout.addWidget(browse)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 YAML 配置",
            self.edit.text() or str(Path.cwd()),
            "YAML (*.yaml *.yml);;所有文件 (*)",
        )
        if path:
            self.edit.setText(path)

    def path(self) -> Path:
        text = self.edit.text().strip().strip('"')
        return Path(text) if text else Path()


class SourcesPage(QWidget):
    """Collect the three YAML paths and show what was loaded."""

    load_requested = Signal(object, object, object)

    def __init__(
            self,
            store: ConfigStore,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self.instrument = _PathPicker("仪器配置", "config/carr-sans-30m.yaml")
        self.batch = _PathPicker("批次配置", "config/batch.yaml")
        self.sample_info = _PathPicker(
            "样品信息", "config/sample_info.yaml",
        )
        form = QFormLayout()
        form.addRow("仪器配置 YAML", self.instrument)
        form.addRow("批次配置 YAML", self.batch)
        form.addRow("样品信息 YAML", self.sample_info)

        self._load_button = QPushButton("加载并校验", self)
        self._load_button.clicked.connect(self._emit_load)
        self._summary = QLabel("尚未加载配置。", self)
        self._summary.setWordWrap(True)
        self._summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        summary_box = QGroupBox("校验摘要", self)
        summary_layout = QVBoxLayout(summary_box)
        summary_layout.addWidget(self._summary)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "三份 YAML 的 instrument_id 必须一致；加载后会校验全部扫描路径。",
            self,
        ))
        layout.addLayout(form)
        layout.addWidget(self._load_button)
        layout.addWidget(summary_box)
        layout.addStretch(1)

        store.loaded.connect(self._on_loaded)
        store.load_failed.connect(self._on_failed)
        store.batch_changed.connect(self._on_batch_changed)

    def _emit_load(self) -> None:
        self.load_requested.emit(
            self.instrument.path(),
            self.batch.path(),
            self.sample_info.path(),
        )

    def _on_loaded(self) -> None:
        instrument = self._store.instrument
        batch = self._store.batch
        sample_info = self._store.sample_info
        if instrument is None or batch is None or sample_info is None:
            return
        recipe = self._store.recipe
        valid_pixels = 0
        if recipe is not None:
            valid_pixels = int(recipe.valid_pixel_mask.sum())
        total_pixels = (
            instrument.detector_shape[0] * instrument.detector_shape[1]
        )
        absolute = "开启" if batch.absolute_calibration.enabled else "关闭"
        lines = [
            f"instrument_id：{instrument.instrument_id}（三者一致）",
            f"探测器形状：{instrument.detector_shape[0]} × "
            f"{instrument.detector_shape[1]}",
            f"有效像素：{valid_pixels} / {total_pixels}"
            f"（掩膜 {total_pixels - valid_pixels}）",
            f"测量条数：{len(sample_info.measurements)}",
            f"波长：{sample_info.experimental_conditions.wavelength_angstrom} Å"
            f"　光阑："
            f"{sample_info.experimental_conditions.sample_aperture_diameter_mm}"
            " mm",
            f"归一化：{batch.normalization_mode}　"
            f"q 分箱：{batch.q_binning} / {batch.q_bin_count}",
            f"绝对标定：{absolute}",
            f"样品信息目录（相对路径基准）："
            f"{self.sample_info.path().resolve().parent}",
        ]
        self._summary.setText("\n".join(lines))
        self._summary.setStyleSheet("")
        self._load_button.setEnabled(True)

    def _on_failed(self, message: str) -> None:
        self._summary.setText(f"加载失败：\n{message}")
        self._summary.setStyleSheet("color: #b00020;")
        self._load_button.setEnabled(True)

    def _on_batch_changed(self, batch) -> None:
        # Keep the summary in sync when the settings page edits the batch.
        if self._store.is_loaded:
            self._on_loaded()

    def set_busy(self, busy: bool) -> None:
        self._load_button.setEnabled(not busy)

    def set_paths(
            self,
            instrument: Path,
            batch: Path,
            sample_info: Path,
    ) -> None:
        """Point the pickers at another set of documents."""

        self.instrument.edit.setText(str(instrument))
        self.batch.edit.setText(str(batch))
        self.sample_info.edit.setText(str(sample_info))


__all__ = [
    "SourcesPage",
]
