"""Batch-wide reduction parameters as an editable form."""

from dataclasses import replace
from typing import Any, Optional

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from sans_reduction.gui.config_store import ConfigStore
from sans_reduction.models.workflow import BatchConfig


_UNSUPPORTED = ("subtract_blocked_beam", "subtract_dark_current",
                "apply_sensitivity")


class SettingsPage(QWidget):
    """Edit :class:`BatchConfig` fields through widgets."""

    def __init__(
            self,
            store: ConfigStore,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._refreshing = False

        self.normalization = QComboBox(self)
        self.normalization.addItems(["monitor", "time", "none"])
        self.q_binning = QComboBox(self)
        self.q_binning.addItems(["log", "linear"])
        self.q_bin_count = QSpinBox(self)
        self.q_bin_count.setRange(2, 100_000)
        self.q_min_auto = QCheckBox("自动", self)
        self.q_min = self._double_spin(0.0, 1e6, 4)
        self.q_max_auto = QCheckBox("自动", self)
        self.q_max = self._double_spin(0.0, 1e6, 4)

        self.subtract_empty_cell = QCheckBox("扣除空 Cell", self)
        self.auto_mask_beamstop = QCheckBox("自动检测束挡阴影", self)
        self.apply_transmission = QCheckBox("透射率校正", self)
        self.apply_thickness = QCheckBox("厚度归一化", self)
        self.absolute_enabled = QCheckBox("启用直射束 I0 绝对标定", self)

        self._unsupported: dict[str, QCheckBox] = {}
        for field_name, label in (
            ("subtract_blocked_beam", "扣除 blocked beam（未实现）"),
            ("subtract_dark_current", "扣除暗电流（未实现）"),
            ("apply_sensitivity", "探测器灵敏度（未实现）"),
        ):
            box = QCheckBox(label, self)
            box.setEnabled(False)
            self._unsupported[field_name] = box

        self.transmission_threshold = self._double_spin(0.01, 0.99, 3)
        self.transmission_morphology = QSpinBox(self)
        self.transmission_morphology.setRange(1, 99)
        self.transmission_smoothing = self._double_spin(0.0, 100.0, 3)
        self.transmission_dilation = QSpinBox(self)
        self.transmission_dilation.setRange(0, 99)

        self.absolute_threshold = self._double_spin(0.01, 0.99, 3)
        self.absolute_morphology = QSpinBox(self)
        self.absolute_morphology.setRange(1, 99)
        self.absolute_smoothing = self._double_spin(0.0, 100.0, 3)
        self.absolute_dilation = QSpinBox(self)
        self.absolute_dilation.setRange(0, 99)

        general = QGroupBox("归一化与 q 分箱", self)
        general_form = QFormLayout(general)
        general_form.addRow("归一化方式", self.normalization)
        general_form.addRow("q 分箱", self.q_binning)
        general_form.addRow("q 分箱数", self.q_bin_count)
        general_form.addRow("q 最小值", self._with_auto(self.q_min_auto, self.q_min))
        general_form.addRow("q 最大值", self._with_auto(self.q_max_auto, self.q_max))

        corrections = QGroupBox("校正开关", self)
        corrections_form = QFormLayout(corrections)
        corrections_form.addRow(self.subtract_empty_cell)
        corrections_form.addRow(self.auto_mask_beamstop)
        corrections_form.addRow(self.apply_transmission)
        corrections_form.addRow(self.apply_thickness)
        corrections_form.addRow(self.absolute_enabled)
        for box in self._unsupported.values():
            corrections_form.addRow(box)

        transmission = QGroupBox("透射率 ROI", self)
        transmission_form = QFormLayout(transmission)
        transmission_form.addRow("阈值比例", self.transmission_threshold)
        transmission_form.addRow("形态学尺寸", self.transmission_morphology)
        transmission_form.addRow("平滑 sigma / 像素", self.transmission_smoothing)
        transmission_form.addRow("ROI 膨胀次数", self.transmission_dilation)

        absolute = QGroupBox("绝对标定 I0 ROI", self)
        absolute_form = QFormLayout(absolute)
        absolute_form.addRow("阈值比例", self.absolute_threshold)
        absolute_form.addRow("形态学尺寸", self.absolute_morphology)
        absolute_form.addRow("平滑 sigma / 像素", self.absolute_smoothing)
        absolute_form.addRow("ROI 膨胀次数", self.absolute_dilation)

        self._hint = QLabel("", self)
        self._hint.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(general)
        layout.addWidget(corrections)
        layout.addWidget(transmission)
        layout.addWidget(absolute)
        layout.addWidget(self._hint)
        layout.addStretch(1)

        for combo in (self.normalization, self.q_binning):
            combo.currentIndexChanged.connect(self._emit_changes)
        for box in (
            self.subtract_empty_cell,
            self.auto_mask_beamstop,
            self.apply_transmission,
            self.apply_thickness,
            self.absolute_enabled,
            self.q_min_auto,
            self.q_max_auto,
        ):
            box.stateChanged.connect(self._emit_changes)
        for spin in (
            self.q_bin_count,
            self.transmission_morphology,
            self.transmission_dilation,
            self.absolute_morphology,
            self.absolute_dilation,
        ):
            spin.valueChanged.connect(self._emit_changes)
        for spin in (
            self.q_min,
            self.q_max,
            self.transmission_threshold,
            self.transmission_smoothing,
            self.absolute_threshold,
            self.absolute_smoothing,
        ):
            spin.valueChanged.connect(self._emit_changes)
        self.q_min_auto.stateChanged.connect(self._on_auto_toggled)
        self.q_max_auto.stateChanged.connect(self._on_auto_toggled)

        store.batch_changed.connect(self.refresh)
        for widget_type in (QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit):
            for widget in self.findChildren(widget_type):
                widget.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            ancestor = watched.parentWidget()
            while ancestor is not None:
                if isinstance(ancestor, QAbstractScrollArea):
                    viewport = ancestor.viewport()
                    forwarded = QWheelEvent(
                        QPointF(viewport.mapFromGlobal(event.globalPosition().toPoint())),
                        event.globalPosition(), event.pixelDelta(), event.angleDelta(),
                        event.buttons(), event.modifiers(), event.phase(), event.inverted(),
                        event.source(), event.pointingDevice(),
                    )
                    QCoreApplication.sendEvent(viewport, forwarded)
                    break
                ancestor = ancestor.parentWidget()
            return True
        return super().eventFilter(watched, event)

    def _double_spin(
            self,
            minimum: float,
            maximum: float,
            decimals: int,
    ) -> QDoubleSpinBox:
        spin = QDoubleSpinBox(self)
        spin.setDecimals(decimals)
        spin.setRange(minimum, maximum)
        spin.setSingleStep(10 ** (-decimals) * 10)
        return spin

    def _with_auto(self, box: QCheckBox, spin: QDoubleSpinBox) -> QWidget:
        from PySide6.QtWidgets import QHBoxLayout

        container = QWidget(self)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(box)
        layout.addWidget(spin)
        return container

    def refresh(self, batch: Any = None) -> None:
        """Load one batch configuration into the widgets."""

        config = batch if isinstance(batch, BatchConfig) else (
            self._store.batch
        )
        if config is None:
            return
        self._refreshing = True
        try:
            self.normalization.setCurrentText(config.normalization_mode)
            self.q_binning.setCurrentText(config.q_binning)
            self.q_bin_count.setValue(config.q_bin_count)
            self._apply_auto(
                self.q_min_auto, self.q_min, config.q_min_inv_angstrom,
            )
            self._apply_auto(
                self.q_max_auto, self.q_max, config.q_max_inv_angstrom,
            )
            self.subtract_empty_cell.setChecked(config.subtract_empty_cell)
            self.auto_mask_beamstop.setChecked(config.auto_mask_beamstop)
            self.apply_transmission.setChecked(config.apply_transmission)
            self.apply_thickness.setChecked(config.apply_thickness)
            self.absolute_enabled.setChecked(
                config.absolute_calibration.enabled
            )
            self.transmission_threshold.setValue(
                config.transmission_threshold_ratio
            )
            self.transmission_morphology.setValue(
                config.transmission_morphology_size
            )
            self.transmission_smoothing.setValue(
                config.transmission_smoothing_sigma_pixels
            )
            self.transmission_dilation.setValue(
                config.transmission_roi_dilation_iterations
            )
            calibration = config.absolute_calibration
            self.absolute_threshold.setValue(calibration.threshold_ratio)
            self.absolute_morphology.setValue(calibration.morphology_size)
            self.absolute_smoothing.setValue(
                calibration.smoothing_sigma_pixels
            )
            self.absolute_dilation.setValue(
                calibration.roi_dilation_iterations
            )
        finally:
            self._refreshing = False
        self._update_hint()

    def _apply_auto(
            self,
            box: QCheckBox,
            spin: QDoubleSpinBox,
            value: Optional[float],
    ) -> None:
        box.setChecked(value is None)
        spin.setEnabled(value is not None)
        if value is not None:
            spin.setValue(value)

    def _on_auto_toggled(self) -> None:
        self.q_min.setEnabled(not self.q_min_auto.isChecked())
        self.q_max.setEnabled(not self.q_max_auto.isChecked())

    def _update_hint(self) -> None:
        hints = []
        if self.absolute_enabled.isChecked():
            if not self.apply_transmission.isChecked() or (
                not self.apply_thickness.isChecked()
            ):
                hints.append(
                    "绝对标定要求同时开启透射率校正与厚度归一化。"
                )
            hints.append(
                "绝对标定要求每条测量都填写 air_direct 与衰减片透过率。"
            )
        if (
            self.q_binning.currentText() == "log"
            and not self.q_min_auto.isChecked()
            and self.q_min.value() <= 0.0
        ):
            hints.append("log 分箱要求 q 最小值大于零。")
        self._hint.setText("\n".join(hints))
        self._hint.setStyleSheet(
            "color: #b00020;" if hints else ""
        )

    def _emit_changes(self) -> None:
        if self._refreshing or self._store.batch is None:
            return
        self._update_hint()
        changes: dict[str, Any] = {
            "normalization_mode": self.normalization.currentText(),
            "q_binning": self.q_binning.currentText(),
            "q_bin_count": self.q_bin_count.value(),
            "q_min_inv_angstrom": (
                None if self.q_min_auto.isChecked() else self.q_min.value()
            ),
            "q_max_inv_angstrom": (
                None if self.q_max_auto.isChecked() else self.q_max.value()
            ),
            "subtract_empty_cell": self.subtract_empty_cell.isChecked(),
            "auto_mask_beamstop": self.auto_mask_beamstop.isChecked(),
            "apply_transmission": self.apply_transmission.isChecked(),
            "apply_thickness": self.apply_thickness.isChecked(),
            "transmission_threshold_ratio": self.transmission_threshold.value(),
            "transmission_morphology_size": (
                self.transmission_morphology.value()
            ),
            "transmission_smoothing_sigma_pixels": (
                self.transmission_smoothing.value()
            ),
            "transmission_roi_dilation_iterations": (
                self.transmission_dilation.value()
            ),
        }
        from dataclasses import replace as _replace

        calibration = _replace(
            self._store.batch.absolute_calibration,
            enabled=self.absolute_enabled.isChecked(),
            threshold_ratio=self.absolute_threshold.value(),
            morphology_size=self.absolute_morphology.value(),
            smoothing_sigma_pixels=self.absolute_smoothing.value(),
            roi_dilation_iterations=self.absolute_dilation.value(),
        )
        changes["absolute_calibration"] = calibration
        try:
            self._store.update_batch(**changes)
        except (TypeError, ValueError) as error:
            self.refresh()
            self._hint.setText(str(error))
            self._hint.setStyleSheet("color: #b00020;")

    def set_enabled_for_run(self, enabled: bool) -> None:
        self.setEnabled(enabled)


__all__ = [
    "SettingsPage",
]
