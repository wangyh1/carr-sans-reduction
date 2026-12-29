"""Result page: I(q) curves of the measurements written in this session."""

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
    QPlainTextEdit,
)

from sans_reduction.app import BatchReport
from sans_reduction.io.iq_writer import write_iq_curve
from sans_reduction.gui.run_controller import RunController
from sans_reduction.gui.widgets.iq_curve_canvas import IqCurveCanvas
from sans_reduction.gui.widgets.panels import PAGE_SPACING, heading, page_layout, panel


class ResultsPage(QWidget):
    """Browse the curves of one finished batch."""

    def __init__(
            self,
            controller: RunController,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._curves: dict[str, tuple[str, object]] = {}
        self._outcomes = {}
        layout = page_layout(self)

        self.tree = QTreeWidget(self)
        self.tree.setHeaderLabels(["输出名", "样品", "q 点数"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.tree.setMinimumWidth(240)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)

        self.canvas = IqCurveCanvas(self)
        self.log_scale = QCheckBox("对数强度轴", self)
        self.log_scale.stateChanged.connect(self._on_log_toggled)
        self.export_button = QPushButton("另存当前曲线 DAT…", self)
        self.export_button.clicked.connect(self._export_curve)
        self.export_button.setEnabled(False)

        toolbar = QHBoxLayout()
        toolbar.addWidget(heading("I(q) 曲线"))
        toolbar.addStretch(1)
        toolbar.addWidget(self.log_scale)
        toolbar.addWidget(self.export_button)

        right = panel()
        right_layout = right.layout()
        right_layout.addLayout(toolbar)
        right_layout.addWidget(self.canvas, 1)
        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(150)

        right_layout.addWidget(self.details)

        tree_card = panel()
        tree_layout = tree_card.layout()
        tree_layout.addWidget(heading("输出曲线"))
        tree_layout.addWidget(self.tree, 1)

        self._splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self._splitter.setHandleWidth(PAGE_SPACING)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.addWidget(tree_card)
        self._splitter.addWidget(right)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setSizes([340, 800])
        self._splitter.hide()

        self._empty = panel()
        self._empty.layout().addWidget(heading("输出曲线"))
        message = QLabel("完成一次规约后，这里会列出每条测量的 I(q) 曲线。")
        message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.layout().addWidget(message, 1)
        layout.addWidget(self._empty)
        layout.addWidget(self._splitter, 1)

        controller.finished.connect(self.load_report)

    def load_report(self, report: BatchReport) -> None:
        """Populate the page from one finished batch."""

        self._curves.clear()
        self._outcomes.clear()
        self.tree.clear()
        for outcome in report.outcomes:
            curve = outcome.result.iq_curve
            label = outcome.output_stem
            self._outcomes[label] = outcome
            sample_name = outcome.measurement.sample_name
            self._curves[label] = (sample_name, curve)
            item = QTreeWidgetItem(
                [label, sample_name, str(len(curve.q))]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, label)
            item.setToolTip(0, label)
            item.setToolTip(1, sample_name)
            self.tree.addTopLevelItem(item)
        self._splitter.setVisible(bool(self._curves))
        if self._curves:
            self._empty.setVisible(False)
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        else:
            self._empty.setVisible(True)
        self.export_button.setEnabled(bool(self._curves))

    def _on_selection_changed(self) -> None:
        selected = []
        for item in self.tree.selectedItems():
            label = item.data(0, Qt.ItemDataRole.UserRole)
            if label in self._curves:
                selected.append(
                    (f"{self._curves[label][0]} ({label})",
                     self._curves[label][1])
                )
        self.canvas.set_curves(selected)
        items = self.tree.selectedItems()
        if not items:
            self.details.clear()
            return
        label = items[0].data(0, Qt.ItemDataRole.UserRole)
        outcome = self._outcomes[label]
        result = outcome.result
        config = result.config
        corrections = (["探测器效率"] if config.apply_sensitivity else [])
        corrections.append("相对立体角")
        corrections.extend(label for key, label in (
            ("apply_transmission", "透射率"), ("subtract_empty_cell", "空 Cell 扣除"),
            ("apply_thickness", "厚度归一化"), ("apply_absolute_calibration", "绝对标定"),
        ) if getattr(config, key))
        curve = result.iq_curve
        self.details.setPlainText(
            f"样品  {outcome.measurement.sample_name}    完成  {result.completed_at}\n"
            f"波长  {config.wavelength_angstrom:g} Å    样探距  {config.detector_distance_mm:.4f} mm    "
            f"束心  ({config.beam_center_x_pixel:.4f}, {config.beam_center_y_pixel:.4f}) pixel\n"
            f"归一化  {config.normalization_mode}    校正  {'、'.join(corrections)}\n"
            f"Q  {curve.q[0]:.5g} – {curve.q[-1]:.5g} Å⁻¹    点数  {len(curve.q)}    "
            f"强度单位  {curve.intensity_unit}\n"
            f"曲线  {outcome.user_output}\n快照  {outcome.snapshot_output}")

    def _on_log_toggled(self) -> None:
        self.canvas.set_log_scale(self.log_scale.isChecked())

    def _export_curve(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        selected = self.tree.selectedItems()
        if not selected:
            return
        label = selected[0].data(0, Qt.ItemDataRole.UserRole)
        if label not in self._curves:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "另存曲线 DAT",
            str(Path.cwd() / f"{label}.dat"),
            "DAT (*.dat)",
        )
        if not path:
            return
        try:
            write_iq_curve(self._outcomes[label].result, path, overwrite=True)
        except (OSError, TypeError, ValueError) as error:
            QMessageBox.warning(self, "导出失败", str(error))


__all__ = [
    "ResultsPage",
]
