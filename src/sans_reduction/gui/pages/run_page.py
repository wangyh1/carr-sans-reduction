"""Run page: destination, progress, live log and per-measurement results."""

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sans_reduction.app import BatchEvent, BatchReport, BatchRequest
from sans_reduction.app.errors import describe_exception
from sans_reduction.gui.config_store import ConfigStore
from sans_reduction.gui.run_controller import RunController


_STAGE_LABELS = {
    "prepare": "准备",
    "transmit": "透射率",
    "calibrate": "绝对标定",
    "reduce": "规约",
    "write": "写盘",
}


class RunPage(QWidget):
    """Start one batch reduction and show what happened."""

    status = Signal(str)

    def __init__(
            self,
            store: ConfigStore,
            controller: RunController,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._controller = controller
        self._output_stems: dict[int, str] = {}

        self.output_directory = QLineEdit(
            str(Path.cwd() / "output"), self,
        )
        browse = QPushButton("浏览…", self)
        browse.clicked.connect(self._choose_output_directory)
        self.overwrite = QCheckBox("允许覆盖已有结果", self)
        self.run_button = QPushButton("开始规约", self)
        self.run_button.clicked.connect(self._start)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setFormat("%v / %m")
        self.status_label = QLabel("尚未开始。", self)

        destination = QGroupBox("输出", self)
        destination_layout = QVBoxLayout(destination)
        directory_row = QHBoxLayout()
        directory_row.addWidget(QLabel("结果目录", self))
        directory_row.addWidget(self.output_directory, 1)
        directory_row.addWidget(browse)
        destination_layout.addLayout(directory_row)
        destination_layout.addWidget(self.overwrite)

        controls = QHBoxLayout()
        controls.addWidget(self.run_button)
        controls.addWidget(self.cancel_button)
        controls.addWidget(self.progress, 1)

        self.log = QPlainTextEdit(self)
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5_000)
        self.log.setFont(QFont("Consolas", 9))
        self.log.setPlaceholderText("规约日志会实时显示在这里。")

        self.results = QTableWidget(0, 4, self)
        self.results.setHorizontalHeaderLabels(
            ["测量", "样品", "q 点数", "输出文件"],
        )
        self.results.horizontalHeader().setStretchLastSection(True)
        self.results.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )

        layout = QVBoxLayout(self)
        layout.addWidget(destination)
        layout.addLayout(controls)
        layout.addWidget(self.status_label)
        layout.addWidget(QLabel("运行日志", self))
        layout.addWidget(self.log, 2)
        layout.addWidget(QLabel("结果", self))
        layout.addWidget(self.results, 1)

        controller.started.connect(self._on_started)
        controller.progressed.connect(self._on_progress)
        controller.finished.connect(self._on_finished)
        controller.failed.connect(self._on_failed)
        controller.cancelled.connect(self._on_cancelled)
        controller.idle.connect(self._on_idle)
        store.measurements_replaced.connect(self._reset_results)

    # -- actions --------------------------------------------------------

    def _choose_output_directory(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self,
            "选择结果目录",
            self.output_directory.text() or str(Path.cwd()),
        )
        if directory:
            self.output_directory.setText(directory)

    def _start(self) -> None:
        if not self._store.is_loaded:
            self.status.emit("请先在「数据源」页加载三份 YAML 配置。")
            return
        try:
            request = self._build_request()
        except (TypeError, ValueError) as error:
            self.status.emit(describe_exception(error))
            return
        self._reset_results()
        self.log.clear()
        self._controller.start(request)

    def _build_request(self) -> BatchRequest:
        directory_text = self.output_directory.text().strip()
        if not directory_text:
            raise ValueError("请填写结果目录。")
        sources = self._store.recipe
        if sources is None:
            raise ValueError("尚未加载配置。")
        return BatchRequest(
            instrument_config=sources.instrument_config_path,
            batch_config=sources.batch_config_path,
            sample_info=sources.sample_info_path,
            output_dir=Path(directory_text),
            overwrite=self.overwrite.isChecked(),
            command_line=(
                "sans-reduce-gui",
                f"--instrument-config={sources.instrument_config_path}",
                f"--batch-config={sources.batch_config_path}",
                f"--sample-info={sources.sample_info_path}",
                f"--output-dir={directory_text}",
            ),
        )

    def _cancel(self) -> None:
        self._controller.request_cancel()
        self.cancel_button.setEnabled(False)
        self.status_label.setText("正在取消，等待当前测量完成…")

    # -- controller signals --------------------------------------------

    def _on_started(self) -> None:
        total = len(self._store.measurements)
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(0)
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.status_label.setText("规约进行中…")
        self.status.emit("规约开始。")

    def _on_progress(self, event: BatchEvent) -> None:
        self._output_stems[event.index] = event.output_stem
        if event.stage.value == "write":
            self.progress.setValue(event.index + 1)
            self._append_result_row(event)
            if self.progress.value() >= self.progress.maximum() - 0:
                self.cancel_button.setEnabled(False)
        label = _STAGE_LABELS.get(event.stage.value, event.stage.value)
        self.status_label.setText(
            f"{label}：第 {event.index + 1} / {event.total} 条 "
            f"（{event.sample_name}）"
        )

    def _on_finished(self, report: BatchReport) -> None:
        self.status_label.setText(
            f"完成：成功写入 {len(report.outcomes)} 条测量。"
        )
        self.status.emit("规约完成。")
        self._append_log("规约完成。")

    def _on_failed(self, summary: str, detail: str) -> None:
        self.status_label.setText("规约失败。")
        self._append_log(f"规约失败：\n{summary}")
        self._append_log(detail)
        self.status.emit("规约失败，详情见运行日志。")

    def _on_cancelled(self) -> None:
        self.status_label.setText("已取消；已完成的结果保留在磁盘上。")
        self._append_log("已取消。")
        self.status.emit("已取消。")

    def _on_idle(self) -> None:
        self.run_button.setEnabled(True)
        self.cancel_button.setEnabled(False)

    # -- helpers --------------------------------------------------------

    def _reset_results(self) -> None:
        self.results.setRowCount(0)
        self._output_stems.clear()
        self.progress.setValue(0)

    def _append_result_row(self, event: BatchEvent) -> None:
        row = self.results.rowCount()
        self.results.insertRow(row)
        stem = self._output_stems.get(event.index, event.output_stem)
        values = [
            str(event.index),
            event.sample_name,
            "",
            stem,
        ]
        for column, text in enumerate(values):
            item = QTableWidgetItem(text)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.results.setItem(row, column, item)

    def append_log(self, text: str, level: int = 20) -> None:
        """Append one log line, colouring warnings and errors."""

        self._append_log(text, level)

    def _append_log(self, text: str, level: int = 20) -> None:
        if level >= 40:
            self.log.appendHtml(
                f'<span style="color:#b00020;">{_escape(text)}</span>'
            )
        elif level >= 30:
            self.log.appendHtml(
                f'<span style="color:#a06000;">{_escape(text)}</span>'
            )
        else:
            self.log.appendPlainText(text)


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


__all__ = [
    "RunPage",
]
