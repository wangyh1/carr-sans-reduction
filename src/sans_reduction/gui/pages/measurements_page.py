"""Measurement table with scan-group editing."""

from dataclasses import replace
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QDoubleSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from sans_reduction.gui.config_store import ConfigStore
from sans_reduction.gui.models.measurement_table_model import (
    SCAN_ROLES,
    MeasurementTableModel,
)
from sans_reduction.gui.models.scan_reference_dialog import (
    ScanReferenceDialog,
)
from sans_reduction.models.workflow import (
    ExperimentalConditions,
    MeasurementInfo,
)


class MeasurementsPage(QWidget):
    """Edit measurements and the shared experimental conditions."""

    status = Signal(str)
    save_requested = Signal()

    def __init__(
            self,
            store: ConfigStore,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._base_directory: Optional[Path] = None
        self.model = MeasurementTableModel(self)

        self.table = QTableView(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive
        )
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(24)

        self.aperture = QDoubleSpinBox(self)
        self.aperture.setDecimals(3)
        self.aperture.setRange(0.001, 1_000.0)
        self.aperture.setSuffix(" mm")
        self.wavelength = QDoubleSpinBox(self)
        self.wavelength.setDecimals(4)
        self.wavelength.setRange(0.0001, 100.0)
        self.wavelength.setSuffix(" Å")

        edit_scan = QPushButton("编辑所选扫描组…", self)
        edit_scan.clicked.connect(self._edit_scan_group)
        add_row = QPushButton("新增测量", self)
        add_row.clicked.connect(self._add_measurement)
        remove_row = QPushButton("删除所选测量", self)
        remove_row.clicked.connect(self._remove_measurement)
        save_button = QPushButton("保存配置…", self)
        save_button.clicked.connect(self.save_requested)

        conditions_box = QGroupBox("实验条件（全部测量共用）", self)
        conditions_form = QFormLayout(conditions_box)
        conditions_form.addRow("样品光阑直径", self.aperture)
        conditions_form.addRow("波长", self.wavelength)

        toolbar = QHBoxLayout()
        toolbar.addWidget(edit_scan)
        toolbar.addWidget(add_row)
        toolbar.addWidget(remove_row)
        toolbar.addStretch(1)
        toolbar.addWidget(save_button)

        hint = QLabel(
            "扫描单元格可双击直接编辑；复数扫描请用「编辑所选扫描组」。"
            "文件路径相对样品信息 YAML 所在目录。",
            self,
        )
        hint.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(conditions_box)
        layout.addLayout(toolbar)
        layout.addWidget(self.table, 1)
        layout.addWidget(hint)

        store.measurements_replaced.connect(self._refresh)
        store.loaded.connect(self._refresh)
        self.model.measurement_edited.connect(self._on_edited)
        self.model.edit_rejected.connect(self.status.emit)
        self.aperture.valueChanged.connect(self._emit_conditions)
        self.wavelength.valueChanged.connect(self._emit_conditions)

    # -- population -----------------------------------------------------

    def _refresh(self) -> None:
        sample_info = self._store.sample_info
        if sample_info is None:
            return
        recipe = self._store.recipe
        if recipe is not None:
            self._base_directory = recipe.sample_info_path.resolve().parent
        conditions = sample_info.experimental_conditions
        self.aperture.blockSignals(True)
        self.wavelength.blockSignals(True)
        self.aperture.setValue(conditions.sample_aperture_diameter_mm)
        self.wavelength.setValue(conditions.wavelength_angstrom)
        self.aperture.blockSignals(False)
        self.wavelength.blockSignals(False)
        self.model.set_measurements(
            sample_info.measurements,
            base_directory=self._base_directory,
        )
        self.table.resizeColumnsToContents()

    # -- editing --------------------------------------------------------

    def _on_edited(self, index: int, measurement: MeasurementInfo) -> None:
        self._store.update_measurement(index, measurement)

    def _current_row(self) -> int:
        selection = self.table.selectionModel().selectedRows()
        if not selection:
            raise ValueError("请先在表格中选择一条测量。")
        return selection[0].row()

    def _edit_scan_group(self) -> None:
        try:
            row = self._current_row()
        except ValueError as error:
            self.status.emit(str(error))
            return
        if not SCAN_ROLES:
            return
        role, accepted = self._choose_role()
        if not accepted:
            return
        dialog = ScanReferenceDialog(
            f"编辑 {role} 扫描组",
            self.model.scan_references(row, role),
            base_directory=self._base_directory,
            parent=self,
        )
        if dialog.exec() != ScanReferenceDialog.DialogCode.Accepted:
            return
        references = dialog.references()
        if not references:
            self.status.emit("扫描组至少需要一个文件或扫描号。")
            return
        if self.model.set_scan_references(row, role, references):
            self.status.emit(f"已更新第 {row + 1} 条测量的 {role}。")

    def _choose_role(self) -> tuple[str, bool]:
        from PySide6.QtWidgets import QInputDialog

        labels = [role for role in SCAN_ROLES]
        choice, accepted = QInputDialog.getItem(
            self,
            "选择扫描角色",
            "角色：",
            labels,
            0,
            False,
        )
        return choice, accepted

    def _add_measurement(self) -> None:
        sample_info = self._store.sample_info
        if sample_info is None:
            self.status.emit("请先加载样品信息。")
            return
        template = sample_info.measurements[-1]
        try:
            measurement = replace(
                template,
                sample_name="NewSample",
            )
        except (TypeError, ValueError) as error:
            QMessageBox.warning(self, "无法新增", str(error))
            return
        self.model.add_measurement(measurement)
        self._store.replace_measurements(self.model.measurements())
        self.table.resizeColumnsToContents()
        self.status.emit("已复制最后一条测量，请修改样品名与扫描路径。")

    def _remove_measurement(self) -> None:
        try:
            row = self._current_row()
        except ValueError as error:
            self.status.emit(str(error))
            return
        if self.model.rowCount() <= 1:
            self.status.emit("样品信息至少需要一条测量。")
            return
        answer = QMessageBox.question(
            self,
            "删除测量",
            f"确定删除第 {row + 1} 条测量？",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.model.remove_measurement(row)
        self._store.replace_measurements(self.model.measurements())

    def _emit_conditions(self) -> None:
        if self._store.sample_info is None:
            return
        conditions = ExperimentalConditions(
            sample_aperture_diameter_mm=self.aperture.value(),
            wavelength_angstrom=self.wavelength.value(),
        )
        self._store.set_conditions(conditions)


__all__ = [
    "MeasurementsPage",
]
