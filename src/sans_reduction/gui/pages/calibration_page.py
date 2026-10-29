"""Calibration review page.

Calibration commands are diagnostics: they only write a YAML report and never
rewrite the instrument configuration, so the page runs them on demand and
shows the report text.
"""

from pathlib import Path
import subprocess
import sys
from typing import Optional

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from sans_reduction.gui.config_store import ConfigStore


_COMMANDS = {
    "beam-center": "calibrate-beam-center",
    "transmission": "calculate-transmission",
    "detector-distance": "calibrate-detector-distance",
}


class _CommandWorker(QObject):
    finished = Signal(int, str)
    failed = Signal(str)

    def __init__(self, arguments: list[str]) -> None:
        super().__init__()
        self._arguments = arguments

    @Slot()
    def run(self) -> None:
        try:
            completed = subprocess.run(
                [sys.executable, "-m", "sans_reduction.cli",
                 *self._arguments],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError as error:
            self.failed.emit(str(error))
            return
        output = (completed.stdout or "") + (completed.stderr or "")
        self.finished.emit(completed.returncode, output)


class CalibrationPage(QWidget):
    """Run one calibration diagnostic and review its report."""

    def __init__(
            self,
            store: ConfigStore,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._thread: Optional[QThread] = None
        self._worker: Optional[_CommandWorker] = None

        self.command = QComboBox(self)
        self.command.addItems(list(_COMMANDS))
        self.target = QComboBox(self)
        self.target.addItems(["sample", "empty-cell"])
        self.measurement_index = QSpinBox(self)
        self.measurement_index.setRange(0, 0)
        self.report_path = QLineEdit(self)
        self.report_path.setPlaceholderText(
            "报告 YAML 路径；留空则显示在下方"
        )
        self.run_button = QPushButton("运行标定", self)
        self.run_button.clicked.connect(self._run)
        self.output = QPlainTextEdit(self)
        self.output.setReadOnly(True)
        self.output.setFont(QFont("Consolas", 9))
        self.status_label = QLabel("尚未运行。", self)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("命令", self))
        controls.addWidget(self.command)
        controls.addWidget(QLabel("目标", self))
        controls.addWidget(self.target)
        controls.addWidget(QLabel("测量序号", self))
        controls.addWidget(self.measurement_index)
        controls.addWidget(self.run_button)

        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self.report_path)
        layout.addWidget(self.status_label)
        layout.addWidget(self.output, 1)

        store.loaded.connect(self._on_loaded)

    def _on_loaded(self) -> None:
        count = len(self._store.measurements)
        self.measurement_index.setRange(0, max(count - 1, 0))

    def _run(self) -> None:
        if not self._store.is_loaded:
            self.status_label.setText("请先加载三份 YAML 配置。")
            return
        if self._thread is not None:
            return
        recipe = self._store.recipe
        if recipe is None:
            return
        arguments = [
            _COMMANDS[self.command.currentText()],
            "--instrument-config", str(recipe.instrument_config_path),
            "--batch-config", str(recipe.batch_config_path),
            "--sample-info", str(recipe.sample_info_path),
            "--measurement-index", str(self.measurement_index.value()),
        ]
        if self.command.currentText() == "transmission":
            arguments.extend(
                ["--target", self.target.currentText()],
            )
        report = self.report_path.text().strip()
        if report:
            arguments.extend(["--output", report, "--overwrite"])

        thread = QThread(self)
        worker = _CommandWorker(arguments)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        thread.finished.connect(self._on_thread_finished)
        self._thread = thread
        self._worker = worker
        self.run_button.setEnabled(False)
        self.status_label.setText("正在运行…")
        thread.start()

    def _on_finished(self, code: int, output: str) -> None:
        self.output.setPlainText(output)
        if code == 0:
            self.status_label.setText("完成。")
        else:
            self.status_label.setText(f"失败（退出码 {code}）。")
        self._release()

    def _on_failed(self, message: str) -> None:
        self.status_label.setText(f"无法启动命令：{message}")
        self._release()

    def _on_thread_finished(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
        if self._thread is not None:
            self._thread.deleteLater()
        self._worker = None
        self._thread = None

    def _release(self) -> None:
        if self._thread is not None:
            self._thread.quit()
        self.run_button.setEnabled(True)


__all__ = [
    "CalibrationPage",
]
