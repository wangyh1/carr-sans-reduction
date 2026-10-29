"""Result page: I(q) curves of the measurements written in this session."""

from pathlib import Path
from typing import Optional

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sans_reduction.app import BatchReport
from sans_reduction.gui.run_controller import RunController
from sans_reduction.gui.widgets.iq_curve_canvas import IqCurveCanvas


class ResultsPage(QWidget):
    """Browse the curves of one finished batch."""

    def __init__(
            self,
            controller: RunController,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._curves: dict[str, tuple[str, object]] = {}

        self.tree = QTreeWidget(self)
        self.tree.setHeaderLabels(["输出名", "样品", "q 点数"])
        self.tree.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)

        self.canvas = IqCurveCanvas(self)
        self.log_scale = QCheckBox("对数强度轴", self)
        self.log_scale.stateChanged.connect(self._on_log_toggled)
        self.export_button = QPushButton("导出当前曲线 CSV…", self)
        self.export_button.clicked.connect(self._export_csv)
        self.export_button.setEnabled(False)

        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(
            ["Q (1/angstrom)", "I(Q)", "dI(Q)", "有效像素数"],
        )
        self.table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )

        toolbar = QHBoxLayout()
        toolbar.addWidget(self.log_scale)
        toolbar.addStretch(1)
        toolbar.addWidget(self.export_button)

        right = QWidget(self)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addLayout(toolbar)
        right_layout.addWidget(self.canvas, 3)
        right_layout.addWidget(self.table, 1)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self.tree)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)

        self._empty = QLabel(
            "完成一次规约后，这里会列出每条测量的 I(q) 曲线。",
            self,
        )
        layout = QVBoxLayout(self)
        layout.addWidget(self._empty)
        layout.addWidget(splitter, 1)

        controller.finished.connect(self.load_report)

    def load_report(self, report: BatchReport) -> None:
        """Populate the page from one finished batch."""

        self._curves.clear()
        self.tree.clear()
        for outcome in report.outcomes:
            curve = outcome.result.iq_curve
            label = outcome.output_stem
            sample_name = outcome.measurement.sample_name
            self._curves[label] = (sample_name, curve)
            item = QTreeWidgetItem(
                [label, sample_name, str(len(curve.q))]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, label)
            self.tree.addTopLevelItem(item)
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
        self._fill_table(selected)

    def _fill_table(self, selected) -> None:
        self.table.setRowCount(0)
        if not selected:
            return
        curve = selected[0][1]
        q = np.asarray(curve.q)
        intensity = np.asarray(curve.intensity)
        uncertainty = np.asarray(curve.uncertainty)
        n_pixels = np.asarray(curve.n_pixels)
        self.table.setRowCount(len(q))
        for row in range(len(q)):
            for column, values in enumerate(
                (q, intensity, uncertainty, n_pixels)
            ):
                text = (
                    f"{values[row]:.6g}"
                    if column < 3
                    else f"{int(values[row])}"
                )
                self.table.setItem(row, column, QTableWidgetItem(text))

    def _on_log_toggled(self) -> None:
        self.canvas.set_log_scale(self.log_scale.isChecked())

    def _export_csv(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        selected = self.tree.selectedItems()
        if not selected:
            return
        label = selected[0].data(0, Qt.ItemDataRole.UserRole)
        if label not in self._curves:
            return
        curve = self._curves[label][1]
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出曲线 CSV",
            str(Path.cwd() / f"{label}.csv"),
            "CSV (*.csv)",
        )
        if not path:
            return
        q = np.asarray(curve.q)
        intensity = np.asarray(curve.intensity)
        uncertainty = np.asarray(curve.uncertainty)
        n_pixels = np.asarray(curve.n_pixels)
        header = f"Q ({curve.q_unit}),I(Q) ({curve.intensity_unit}),dI(Q),n_pixels"
        rows = [header]
        for row in range(len(q)):
            rows.append(
                f"{q[row]:.10g},{intensity[row]:.10g},"
                f"{uncertainty[row]:.10g},{int(n_pixels[row])}"
            )
        Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")


__all__ = [
    "ResultsPage",
]
