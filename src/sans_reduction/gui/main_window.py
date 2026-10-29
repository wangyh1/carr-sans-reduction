"""Main window of the desktop front end."""

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSettings, Qt, Slot
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QDockWidget,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from sans_reduction.app.errors import describe_exception
from sans_reduction.gui.config_store import ConfigStore
from sans_reduction.gui.pages.calibration_page import CalibrationPage
from sans_reduction.gui.pages.measurements_page import MeasurementsPage
from sans_reduction.gui.pages.results_page import ResultsPage
from sans_reduction.gui.pages.run_page import RunPage
from sans_reduction.gui.pages.settings_page import SettingsPage
from sans_reduction.gui.pages.sources_page import SourcesPage
from sans_reduction.gui.run_controller import RunController
from sans_reduction.gui.save_config_dialog import SaveConfigDialog
from sans_reduction.gui.workers.log_bridge import QtLogHandler


logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """Compose the pages and wire them to one configuration store."""

    def __init__(
            self,
            application_directory: Path,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._application_directory = Path(application_directory)
        self._settings = QSettings("CARR", "sans-reduce-gui")
        self.store = ConfigStore(self)
        self.controller = RunController(self)

        self.sources_page = SourcesPage(self.store, self)
        self.measurements_page = MeasurementsPage(self.store, self)
        self.settings_page = SettingsPage(self.store, self)
        self.run_page = RunPage(self.store, self.controller, self)
        self.results_page = ResultsPage(self.controller, self)
        self.calibration_page = CalibrationPage(self.store, self)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self.sources_page, "数据源")
        self.tabs.addTab(self.measurements_page, "测量")
        self.tabs.addTab(self.settings_page, "参数")
        self.tabs.addTab(self.run_page, "运行")
        self.tabs.addTab(self.results_page, "结果")
        self.tabs.addTab(self.calibration_page, "标定")
        self.setCentralWidget(self.tabs)

        self.log_dock = self._build_log_dock()
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.log_dock)

        self.status_label = QLabel("就绪。", self)
        self.statusBar().addWidget(self.status_label)

        self._build_menus()
        self._connect_pages()
        self._restore_state()
        self._default_paths()

        self._log_handler = QtLogHandler()
        logging.getLogger().addHandler(self._log_handler)
        self._log_handler.message.connect(self._on_log_message)

    # -- construction ---------------------------------------------------

    def _build_log_dock(self) -> QDockWidget:
        dock = QDockWidget("日志", self)
        dock.setObjectName("logDock")
        self.log_view = QPlainTextEdit(dock)
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(20_000)
        dock.setWidget(self.log_view)
        return dock

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("文件(&F)")
        load_action = QAction("加载配置(&L)…", self)
        load_action.setShortcut(QKeySequence.StandardKey.Open)
        load_action.triggered.connect(self._activate_sources_page)
        file_menu.addAction(load_action)
        self.save_action = QAction("配置另存为(&S)…", self)
        self.save_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_action.setEnabled(False)
        self.save_action.triggered.connect(self._save_configuration)
        file_menu.addAction(self.save_action)
        file_menu.addSeparator()
        quit_action = QAction("退出(&Q)", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        help_menu = self.menuBar().addMenu("帮助(&H)")
        about_action = QAction("关于(&A)", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

    def _connect_pages(self) -> None:
        self.sources_page.load_requested.connect(self._load_configuration)
        self.run_page.status.connect(self.status_label.setText)
        self.measurements_page.status.connect(self.status_label.setText)
        self.measurements_page.save_requested.connect(
            self._save_configuration
        )
        self.store.loaded.connect(self._on_loaded)
        self.store.load_failed.connect(self._on_load_failed)
        self.store.batch_changed.connect(self.settings_page.refresh)
        self.store.measurements_replaced.connect(
            self.settings_page.refresh
        )

    def _default_paths(self) -> None:
        base = self._application_directory
        for picker, default in (
            (self.sources_page.instrument,
             base / "config" / "carr-sans-30m.yaml"),
            (self.sources_page.batch,
             base / "config" / "batch.yaml"),
            (self.sources_page.sample_info,
             base / "config" / "sample_info.yaml"),
        ):
            if picker.edit.text().strip() in {"", "."} or not Path(
                picker.edit.text()
            ).exists():
                if default.exists():
                    picker.edit.setText(str(default))
        if not self.run_page.output_directory.text().strip():
            self.run_page.output_directory.setText(str(base / "output"))

    # -- slots ----------------------------------------------------------

    @Slot()
    def _activate_sources_page(self) -> None:
        self.tabs.setCurrentWidget(self.sources_page)

    @Slot(object, object, object)
    def _load_configuration(
            self,
            instrument: Path,
            batch: Path,
            sample_info: Path,
    ) -> None:
        self.sources_page.set_busy(True)
        self.status_label.setText("正在加载配置…")
        self.store.load(instrument, batch, sample_info)

    @Slot()
    def _on_loaded(self) -> None:
        self.sources_page.set_busy(False)
        self.save_action.setEnabled(True)
        self.status_label.setText("配置已加载并校验通过。")
        self.tabs.setCurrentWidget(self.measurements_page)

    @Slot(str)
    def _on_load_failed(self, message: str) -> None:
        self.sources_page.set_busy(False)
        self.save_action.setEnabled(False)
        self.status_label.setText("配置加载失败。")
        logger.error("Configuration load failed: %s", message)

    @Slot()
    def _save_configuration(self) -> None:
        if not self.store.is_loaded:
            self.status_label.setText("请先加载三份 YAML 配置。")
            return
        recipe = self.store.recipe
        if recipe is None:
            return
        dialog = SaveConfigDialog(
            recipe.sample_info_path.resolve().parent,
            self,
        )
        if dialog.exec() != SaveConfigDialog.DialogCode.Accepted:
            return
        target = dialog.target_directory()
        overwrite = dialog.replace_existing
        try:
            saved = self.store.save_to_directory(
                target, overwrite=overwrite,
            )
        except (OSError, TypeError, ValueError) as error:
            logger.error("Saving configuration failed: %s", error)
            QMessageBox.critical(
                self,
                "保存配置失败",
                describe_exception(error),
            )
            self.status_label.setText("配置保存失败。")
            return
        self.sources_page.set_paths(
            saved.instrument_config,
            saved.batch_config,
            saved.sample_info,
        )
        self.status_label.setText(
            f"配置已保存到 {saved.directory}"
        )
        logger.info("Configuration saved to %s", saved.directory)
        answer = QMessageBox.question(
            self,
            "配置已保存",
            f"配置已写入：\n{saved.directory}\n\n"
            "是否立即用新文件重新加载，以便后续运行使用保存后的配置？",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._load_configuration(
                saved.instrument_config,
                saved.batch_config,
                saved.sample_info,
            )

    @Slot(str, int)
    def _on_log_message(self, text: str, level: int) -> None:
        self.run_page.append_log(text, level)
        self.log_view.appendPlainText(text)

    def _show_about(self) -> None:
        from sans_reduction import __version__

        QMessageBox.about(
            self,
            "关于 CARR SANS 数据规约",
            "CARR SANS 数据规约桌面端\n\n"
            f"版本 {__version__}\n"
            f"工作目录：{self._application_directory}",
        )

    # -- persistence ----------------------------------------------------

    def _restore_state(self) -> None:
        geometry = self._settings.value("windowGeometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        else:
            self.resize(1180, 820)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._settings.setValue("windowGeometry", self.saveGeometry())
        self.controller.shutdown()
        logging.getLogger().removeHandler(self._log_handler)
        super().closeEvent(event)


__all__ = [
    "MainWindow",
]
