"""Review and save repeated raw measurements independently of a reduction."""

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QWidget,
)

from sans_reduction.app.scan_merge import ScanMergePreview, ScanMergeRow, preview_scan_merge
from sans_reduction.gui.widgets.detector_view import DetectorView
from sans_reduction.gui.widgets.panels import (
    PRIMARY_BUTTON_NAME, heading, page_layout, panel,
)
from sans_reduction.io.ascii_writer import write_merged_scan
from sans_reduction.reduction import ScanSnapshot


class ScanMergePage(QWidget):
    status_changed = Signal(str)

    def __init__(self, start_job: Callable, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._start_job = start_job
        self._paths: tuple[Path, ...] = ()
        self._scan: Optional[ScanSnapshot] = None

        layout = page_layout(self)
        card = panel()
        card_layout = card.layout()
        actions = QHBoxLayout()
        actions.addWidget(heading("原始扫描列表"))
        actions.addStretch()
        add_button = QPushButton("添加扫描文件…", self)
        add_button.clicked.connect(self._add_files)
        actions.addWidget(add_button)
        self.remove_button = QPushButton("移除所选", self)
        self.remove_button.clicked.connect(self._remove_selected)
        actions.addWidget(self.remove_button)
        self.preview_button = QPushButton("校验并预览", self)
        self.preview_button.setObjectName(PRIMARY_BUTTON_NAME)
        self.preview_button.clicked.connect(self._preview)
        actions.addWidget(self.preview_button)
        self.save_button = QPushButton("保存合并扫描…", self)
        self.save_button.clicked.connect(self._save)
        actions.addWidget(self.save_button)
        card_layout.addLayout(actions)

        self.table = QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels([
            "扫描文件", "扫描标题", "电机位置 / mm", "监视器计数", "计数时间 / s", "校验结果",
        ])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._update_selection)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(92)
        for column in (0, 1, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        for column in (2, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        card_layout.addWidget(self.table, 1)
        self.summary = QLabel(self)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        card_layout.addWidget(self.summary)
        layout.addWidget(card, 2)
        self.view = DetectorView(self, controls=True, panel_title="合并预览")
        layout.addWidget(self.view, 3)
        self.reset()

    def reset(self) -> None:
        self._paths = ()
        self._invalidate_preview()

    def _update_selection(self) -> None:
        self.remove_button.setEnabled(bool(self.table.selectionModel().selectedRows()))

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "添加原始扫描", "", "ASCII (*.txt);;所有文件 (*)",
        )
        if paths:
            self._paths += tuple(map(Path, paths))
            self._invalidate_preview()

    def _remove_selected(self) -> None:
        selected = {item.row() for item in self.table.selectionModel().selectedRows()}
        self._paths = tuple(path for i, path in enumerate(self._paths) if i not in selected)
        self._invalidate_preview()

    def _invalidate_preview(self) -> None:
        self._scan = None
        self.status_changed.emit("")
        self.view.clear()
        self.view.hide()
        self.save_button.setEnabled(False)
        self.preview_button.setEnabled(len(self._paths) >= 2)
        self.table.clearSelection()
        self.table.setRowCount(len(self._paths))
        for index, path in enumerate(self._paths):
            self._show_row(index, ScanMergeRow(path), "待校验")
        self._update_selection()
        self.summary.setText(
            "请选择同一样品、同一位置的至少两份原始扫描。"
            if len(self._paths) < 2 else f"已选择 {len(self._paths)} 份扫描，请校验并预览。"
        )

    def _show_row(self, index: int, row: ScanMergeRow, status: str) -> None:
        values = (row.path.name, row.title, row.motor_positions, row.monitor_counts, row.count_time, status)
        for column, value in enumerate(values):
            item = QTableWidgetItem("" if value is None else str(value))
            if column in (3, 4):
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setToolTip(str(row.path) if column == 0 else item.text())
            self.table.setItem(index, column, item)

    def _preview(self) -> None:
        self._invalidate_preview()
        paths = self._paths
        self._start_job(
            lambda job: preview_scan_merge(paths, should_cancel=job.cancel.is_set),
            self._show_preview,
        )

    def _show_preview(self, result: ScanMergePreview) -> None:
        for index, row in enumerate(result.rows):
            self._show_row(index, row, row.error or ("通过" if result.scan else "已读取"))
        self.table.resizeRowsToContents()
        if result.scan is None:
            index = next(i for i, row in enumerate(result.rows) if row.error)
            self.table.selectRow(index)
            self.table.scrollToItem(self.table.item(index, 0))
            row = result.rows[index]
            self.summary.setText(f"第 {index + 1} 行 {row.path.name}：{row.error}")
            self.status_changed.emit("扫描校验失败，请检查列表中的错误。")
            return
        scan = result.scan
        summary = (f"合并预览 · {len(result.rows)} 份扫描    "
                   f"监视器计数 {scan.monitor_counts:,}    计数时间 {scan.count_time:,} s")
        if result.missing_conditions:
            summary += f"\n文件头信息不全，请核对各段的{'、'.join(result.missing_conditions)}是否一致。"
        self.summary.setText(summary)
        self.view.set_detector_data(scan.detector_data, title="合并后的二维计数", unit="counts")
        self.view.show()
        self._scan = scan
        self.save_button.setEnabled(True)
        self.status_changed.emit("合并预览已就绪。")

    def _save(self) -> None:
        scan = self._scan
        if scan is None:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "保存合并扫描", str(self._paths[0].parent / "merged.txt"), "ASCII (*.txt)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if filename:
            self._start_job(
                lambda job: write_merged_scan(scan, filename, should_cancel=job.cancel.is_set),
                lambda path: self.status_changed.emit(f"已保存合并扫描：{path}"),
            )
