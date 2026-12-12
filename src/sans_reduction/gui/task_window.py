"""Desktop task workbench with explicit file selection and geometry review."""

from dataclasses import replace
import json
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QPushButton, QLineEdit, QListWidget, QStackedWidget, QTableWidget,
    QTableWidgetItem, QAbstractItemView, QFileDialog, QMessageBox,
    QComboBox, QCheckBox, QPlainTextEdit, QScrollArea,
    QDockWidget, QProgressBar, QGroupBox, QMenu, QButtonGroup, QRadioButton,
)

from sans_reduction.models.task import InstrumentProfile, MeasurementDraft, TaskDraft, ROLES
from sans_reduction.app.tasks import (
    apply_calibration, run_calibration, freeze_task,
    import_legacy_instrument, import_legacy_batch, import_legacy_sample_info,
    mask_definition, mask_digest,
)
from sans_reduction.app import BatchRunner, BatchRequest, BatchReport
from sans_reduction.calibration import (
    SILVER_BEHENATE_D_SPACING_ANGSTROM, SILVER_STEARATE_D_SPACING_ANGSTROM,
)
from sans_reduction.io import read_ascii_scan, read_instrument_config
from sans_reduction.io.task_config import (
    read_measurements, write_measurements, read_settings, write_settings, read_mask, write_mask, write_document,
)
from sans_reduction.reduction.mask import compile_valid_pixel_mask
from sans_reduction.gui.pages.settings_page import SettingsPage
from sans_reduction.gui.pages.results_page import ResultsPage
from sans_reduction.gui.widgets.detector_view import DetectorView, DetectorSplitter
from sans_reduction.gui.workers.log_bridge import QtLogHandler
import logging


ROLE_LABELS = dict(zip(ROLES, ("样品散射", "空 Cell 散射", "样品直射束", "空 Cell 直射束", "空气直射束")))


class TaskStore(QObject):
    changed = Signal()
    batch_changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        from matplotlib import font_manager, rcParams
        available = {font.name for font in font_manager.fontManager.ttflist}
        for family in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC"):
            if family in available:
                rcParams["font.family"] = [family, "DejaVu Sans"]
                break
        self.task = TaskDraft()
        self.revision = 0

    @property
    def batch(self):
        return self.task.options

    def set_task(self, task):
        self.task = task
        self.revision += 1
        self.changed.emit()
        self.batch_changed.emit(task.options)

    def update_batch(self, **changes):
        self.set_task(replace(self.task, options=replace(self.batch, **changes)))


class Job(QThread):
    succeeded = Signal(object)
    failed = Signal(str)
    progress = Signal(object)

    def __init__(self, operation, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.cancel = Event()
        self.runner = None

    def run(self):
        try:
            result = self.operation(self)
        except Exception as error:
            self.failed.emit(str(error))
        else:
            self.succeeded.emit(result)


class ReportBridge(QObject):
    finished = Signal(object)


class MainWindow(QMainWindow):
    """All edits belong to one task; jobs receive detached immutable values."""

    def __init__(self, application_directory, parent=None):
        super().__init__(parent)
        from PySide6.QtGui import QFont, QFontDatabase
        import os
        if not QFontDatabase.families():
            font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
            if font_path.exists():
                QFontDatabase.addApplicationFont(str(font_path))
        if "Microsoft YaHei" in QFontDatabase.families():
            self.setFont(QFont("Microsoft YaHei", 9))
        self.setWindowTitle("CARR SANS 数据规约")
        self.resize(1320, 900)
        self.store = TaskStore(self)
        self.controller = ReportBridge(self)
        self._job = None
        self._candidate = None
        self._candidate_revision = None
        self._calibration_paths = ()
        self._background_paths = ()
        self._refreshing = False
        self._run_ids = ()
        self._states = {}

        central = QWidget(self)
        layout = QVBoxLayout(central)
        self.toolbar = QWidget(self)
        toolbar = QHBoxLayout(self.toolbar)
        for label, callback in (("新建任务", self.new_task), ("读取规约配置", self.load_settings),
                                ("保存规约配置", self.save_settings)):
            toolbar.addWidget(self.button(label, callback))
        legacy_button = QPushButton("导入旧版 YAML", self.toolbar)
        legacy_menu = QMenu(legacy_button)
        for label, importer in (("仪器配置", import_legacy_instrument),
                                ("批次配置", import_legacy_batch),
                                ("样品信息（替换测量表）", import_legacy_sample_info)):
            action = legacy_menu.addAction(label)
            action.triggered.connect(
                lambda checked=False, label=label, importer=importer: self.load_legacy(label, importer))
        legacy_button.setMenu(legacy_menu)
        toolbar.addWidget(legacy_button)
        toolbar.addStretch()
        self.config_label = QLabel("参数未保存", self)
        toolbar.addWidget(self.config_label)
        layout.addWidget(self.toolbar)
        self.nav = QListWidget(self)
        self.nav.addItems(["测量", "几何标定", "MASK", "规约设置", "结果"])
        self.nav.setFixedWidth(145)
        self.pages = QStackedWidget(self)
        self.measurements_page = self.build_measurements()
        self.calibration_page = self.build_calibration()
        self.mask_page = self.build_mask()
        self.settings_page = self.build_settings()
        self.results_page = ResultsPage(self.controller, self)
        for page in (self.measurements_page, self.calibration_page, self.mask_page,
                     self.settings_page, self.results_page):
            self.pages.addWidget(page)
        body = QHBoxLayout()
        body.addWidget(self.nav)
        body.addWidget(self.pages, 1)
        layout.addLayout(body, 1)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(0)

        output = QHBoxLayout()
        self.output_directory = QLineEdit(str(Path(application_directory) / "output"), self)
        output.addWidget(QLabel("输出目录"))
        output.addWidget(self.output_directory)
        output.addWidget(self.button("选择…", self.choose_output))
        self.overwrite = QCheckBox("允许覆盖结果", self)
        output.addWidget(self.overwrite)
        layout.addLayout(output)
        controls = QHBoxLayout()
        self.preflight_button = self.button("预检所选", lambda: self.start_batch(False, False))
        self.selected_button = self.button("规约所选", lambda: self.start_batch(True, False))
        self.all_button = self.button("规约全部", lambda: self.start_batch(True, True))
        self.cancel_button = self.button("取消", self.cancel_job)
        self.cancel_button.setEnabled(False)
        for widget in (self.preflight_button, self.selected_button, self.all_button, self.cancel_button):
            controls.addWidget(widget)
        self.progress = QProgressBar(self)
        controls.addWidget(self.progress, 1)
        layout.addLayout(controls)
        self.setCentralWidget(central)
        self.status = QLabel("新建测量后，请设置探测器参数并完成几何标定。", self)
        self.statusBar().addWidget(self.status, 1)
        dock = QDockWidget("日志", self)
        self.log = QPlainTextEdit(self)
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        dock.setWidget(self.log)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
        dock.hide()
        self.menuBar().addMenu("视图").addAction(dock.toggleViewAction())
        self._log_handler = QtLogHandler()
        self._log_handler.message.connect(lambda message, level: self.log.appendPlainText(message))
        logging.getLogger().addHandler(self._log_handler)
        self.store.changed.connect(self.refresh)
        self.options_page.refresh()
        self.refresh()

    def button(self, text, callback):
        button = QPushButton(text, self)
        button.clicked.connect(callback)
        return button

    def error(self, message):
        self.status.setText(str(message))
        self.log.appendPlainText(str(message))

    def selected_ids(self):
        return tuple(self.table.item(i.row(), 0).data(Qt.ItemDataRole.UserRole)
                     for i in self.table.selectionModel().selectedRows())

    def current_row(self):
        ids = self.selected_ids()
        if not ids:
            raise ValueError("请先在测量页选择一条测量。")
        return next(r for r in self.store.task.measurements if r.id == ids[0])

    def replace_row(self, updated):
        self.store.set_task(replace(self.store.task, measurements=tuple(
            updated if r.id == updated.id else r for r in self.store.task.measurements)))

    def build_measurements(self):
        page = QWidget(self)
        layout = QVBoxLayout(page)
        actions = QHBoxLayout()
        for text, fn in (("添加测量", self.add_measurement), ("复制所选属性", self.copy_measurement),
                         ("移除所选", self.remove_measurements), ("查看样品数据", self.preview_sample),
                         ("导入测量…", self.import_measurements), ("导出测量…", self.export_measurements)):
            actions.addWidget(self.button(text, fn))
        actions.addStretch()
        layout.addLayout(actions)
        self.table = QTableWidget(0, 9, self)
        self.table.setHorizontalHeaderLabels(["样品名", "样品散射", "空 Cell 散射", "厚度 / mm", "波长 / Å",
                                             "dtz / mm", "几何状态", "执行状态", "实际距离 / mm"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(6, 185)
        self.table.itemSelectionChanged.connect(self.show_details)
        layout.addWidget(self.table, 2)
        details = QWidget(self)
        form = QFormLayout(details)
        self.fields = {}
        for key, label in (("sample_name", "样品名"), ("sample_thickness_mm", "厚度 / mm"),
                           ("wavelength_angstrom", "波长 / Å"), ("sample_aperture_diameter_mm", "光阑 / mm"),
                           ("air_direct_attenuator_transmission", "空气直射束衰减片透过率"),
                           ("air_direct_attenuator_relative_standard_uncertainty", "衰减片相对标准不确定度")):
            self.fields[key] = QLineEdit(self)
            self.fields[key].editingFinished.connect(self.edit_details)
            form.addRow(label, self.fields[key])
        self.role_labels = {}
        for role in ROLES:
            row = QHBoxLayout()
            label = QLineEdit(self)
            label.setReadOnly(True)
            self.role_labels[role] = label
            row.addWidget(label)
            row.addWidget(self.button("选择文件…", lambda checked=False, role=role: self.choose_scans(role)))
            row.addWidget(self.button("清空", lambda checked=False, role=role: self.clear_scans(role)))
            form.addRow(ROLE_LABELS[role], row)
        form.addRow(self.button("将实验条件和厚度应用到所选测量", self.apply_shared_fields))
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(details)
        self.sample_view = DetectorView(self, controls=True)
        splitter = DetectorSplitter(self.sample_view, scroll, parent=self)
        layout.addWidget(splitter, 3)
        return page

    def build_settings(self):
        page = QWidget(self)
        layout = QVBoxLayout(page)
        box = QGroupBox("探测器基础参数（dtz = 头信息 motor positions 第一项，mm）", self)
        form = QFormLayout(box)
        self.profile_fields = {}
        for key, label in (("height", "高度 / 像素"), ("width", "宽度 / 像素"),
                           ("pixel_size_x_mm", "X 像素尺寸 / mm"), ("pixel_size_y_mm", "Y 像素尺寸 / mm"),
                           ("source", "参数来源")):
            edit = QLineEdit(self)
            self.profile_fields[key] = edit
            form.addRow(label, edit)
        form.addRow(self.button("应用探测器参数", self.apply_profile))
        layout.addWidget(box)
        self.options_page = SettingsPage(self.store, self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.options_page)
        layout.addWidget(scroll)
        layout.addWidget(QLabel("相对立体角修正始终执行；径向平均采用有效像素算术平均。"))
        return page

    def build_mask(self):
        page = QWidget(self)
        layout = QVBoxLayout(page)
        controls = QHBoxLayout()
        for label, fn in (("加载独立 MASK", self.load_mask), ("从仪器 YAML 导入 MASK", self.import_mask),
                          ("导出 MASK", self.export_mask), ("清除固定 MASK", self.clear_mask)):
            controls.addWidget(self.button(label, fn))
        layout.addLayout(controls)
        self.mask_summary = QLabel(self)
        self.mask_summary.setWordWrap(True)
        layout.addWidget(self.mask_summary)
        layout.addWidget(QLabel("固定 MASK 的矩形坐标为零起始且包含两端；最终 MASK 和束挡阴影保存在规约快照中。"))
        self.mask_view = DetectorView(self, colorbar=False)
        layout.addWidget(self.mask_view, 1)
        return page

    def build_calibration(self):
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("应用范围为测量页所选行；标定文件可以独立选择。计算完成后请检查图像和报告，再应用。"))
        form = QFormLayout()
        self.method = QComboBox(self)
        for label, value in (("束心：标样衍射环", "ring_center"), ("束心：直射束", "direct_center"),
                             ("样探距：标样衍射环", "ring_distance"), ("样探距：offset + dtz", "offset_plus_dtz")):
            self.method.addItem(label, value)
        self.method.currentIndexChanged.connect(self.invalidate_candidate)
        form.addRow("方法", self.method)
        self.cal_files = QLabel("未选择", self)
        form.addRow(self.button("选择标定扫描…", self.choose_calibration), self.cal_files)
        self.bg_files = QLabel("未选择（可选）", self)
        form.addRow(self.button("选择环法背景…", self.choose_background), self.bg_files)
        form.addRow(self.button("清除环法背景", self.clear_background))
        self.cal_normalization = QComboBox(self)
        self.cal_normalization.addItems(["none", "monitor", "time"])
        self.cal_normalization.currentTextChanged.connect(self.invalidate_candidate)
        form.addRow("环法预处理归一化", self.cal_normalization)
        self.cal_parameters = {}
        for key, label in (("roi", "直射束 ROI：x最小,x最大,y最小,y最大"),
                           ("radius", "环半径范围 / mm（可留空自动搜索）"),
                           ("d", "参考晶面间距 / Å（距离环法必填）"),
                           ("offset", "已核准 offset / mm"), ("source", "offset 来源")):
            edit = QLineEdit(self)
            edit.textChanged.connect(self.invalidate_candidate)
            self.cal_parameters[key] = edit
            form.addRow(label, self.build_d_spacing_row(edit) if key == "d" else edit)
        layout.addLayout(form)
        hint = QLabel("直射束法使用 ROI 内原始计数质心：需完整、未饱和、背景可忽略的束斑。统计误差不含背景或遮挡偏差。", self)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        controls = QHBoxLayout()
        controls.addWidget(self.button("计算标定", self.calculate_geometry))
        self.apply_button = self.button("应用到所选测量", self.apply_geometry)
        self.apply_button.setEnabled(False)
        controls.addWidget(self.apply_button)
        controls.addWidget(self.button("导出标定报告", self.export_calibration))
        layout.addLayout(controls)
        self.cal_view = DetectorView(self, colorbar=False)
        self.cal_report = QPlainTextEdit(self)
        self.cal_report.setReadOnly(True)
        splitter = DetectorSplitter(self.cal_view, self.cal_report, detector_first=True, parent=self)
        layout.addWidget(splitter, 1)
        self.method.currentIndexChanged.connect(self.update_calibration_fields)
        self.update_calibration_fields()
        return page

    def build_d_spacing_row(self, edit):
        row = QWidget(self)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(edit, 1)
        self.d_spacing_presets = QButtonGroup(row)
        for label, spacing in (
                ("山嵛酸银 AgBh", SILVER_BEHENATE_D_SPACING_ANGSTROM),
                ("硬脂酸银 AgSt", SILVER_STEARATE_D_SPACING_ANGSTROM)):
            button = QRadioButton(label, row)
            button.setToolTip(f"d₀₀₁ = {spacing} Å")
            button.clicked.connect(lambda checked, spacing=spacing: edit.setText(str(spacing)))
            self.d_spacing_presets.addButton(button)
            layout.addWidget(button)
        edit.textEdited.connect(self.clear_d_spacing_preset)
        order = QLineEdit("1", row)
        order.setMaximumWidth(72)
        order.textChanged.connect(self.invalidate_candidate)
        self.cal_parameters["order"] = order
        order_label = QLabel("环级次", row)
        order_label.setBuddy(order)
        layout.addWidget(order_label)
        layout.addWidget(order)
        return row

    def clear_d_spacing_preset(self):
        button = self.d_spacing_presets.checkedButton()
        if button is not None:
            self.d_spacing_presets.setExclusive(False)
            button.setChecked(False)
            self.d_spacing_presets.setExclusive(True)

    def update_calibration_fields(self, *args):
        method = self.method.currentData()
        for key, edit in self.cal_parameters.items():
            edit.setEnabled((key == "roi" and method == "direct_center")
                            or (key == "radius" and method.startswith("ring"))
                            or (key in ("d", "order") and method == "ring_distance")
                            or (key in ("offset", "source") and method == "offset_plus_dtz"))
        for button in self.d_spacing_presets.buttons():
            button.setEnabled(method == "ring_distance")
        self.cal_normalization.setEnabled(method.startswith("ring"))

    def new_task(self):
        if self.store.task.measurements and QMessageBox.question(self, "新建任务", "清空当前任务选择和标定？原始文件和结果保留。") != QMessageBox.StandardButton.Yes:
            return
        self.store.set_task(TaskDraft())
        self._candidate = None
        self._states.clear()
        self._calibration_paths = ()
        self._background_paths = ()
        self.cal_files.setText("未选择")
        self.bg_files.setText("未选择（可选）")
        self.cal_report.clear()
        self.sample_view.clear()
        self.cal_view.clear()
        for edit in self.profile_fields.values():
            edit.clear()
        self.config_label.setText("参数未保存")

    def add_measurement(self):
        row = MeasurementDraft()
        self.store.set_task(replace(self.store.task, measurements=(*self.store.task.measurements, row)))
        self.table.selectRow(len(self.store.task.measurements) - 1)

    def copy_measurement(self):
        try:
            source = self.current_row()
            row = MeasurementDraft(
                sample_name=source.sample_name + "_copy",
                sample_thickness_mm=source.sample_thickness_mm,
                wavelength_angstrom=source.wavelength_angstrom,
                sample_aperture_diameter_mm=source.sample_aperture_diameter_mm,
                air_direct_attenuator_transmission=source.air_direct_attenuator_transmission,
                air_direct_attenuator_relative_standard_uncertainty=(
                    source.air_direct_attenuator_relative_standard_uncertainty
                ),
                **{role: getattr(source, role) for role in ROLES},
            )
            self.store.set_task(replace(self.store.task, measurements=(*self.store.task.measurements, row)))
            self.table.selectRow(len(self.store.task.measurements) - 1)
        except ValueError as error:
            self.error(error)

    def remove_measurements(self):
        ids = set(self.selected_ids())
        self.store.set_task(replace(self.store.task, measurements=tuple(r for r in self.store.task.measurements if r.id not in ids)))

    def import_measurements(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入测量", "", "YAML (*.yaml *.yml)")
        if not path:
            return

        def completed(rows):
            if self._job.cancel.is_set():
                self.status.setText("已取消导入测量。")
                return
            task = self.store.task
            self.store.set_task(replace(task, measurements=(*task.measurements, *rows)))
            self.sample_view.clear()
            self.table.selectRow(len(task.measurements))
            self.status.setText(f"已导入 {len(rows)} 条测量：{Path(path).name}")

        self.start_job(lambda job: read_measurements(path), completed)

    def export_measurements(self):
        selected = set(self.selected_ids())
        rows = tuple(row for row in self.store.task.measurements if not selected or row.id in selected)
        if not rows:
            self.error("没有可导出的测量。")
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "导出测量", "measurements.yaml", "YAML (*.yaml *.yml)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not filename:
            return
        path = Path(filename)
        if not path.suffix:
            path = path.with_suffix(".yaml")
        overwrite = path.exists()
        if overwrite and QMessageBox.question(
                self, "替换测量文件", f"是否替换已有文件？\n{path}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.start_job(lambda job: write_measurements(rows, path, overwrite=overwrite),
                       lambda saved: self.status.setText(f"已导出 {len(rows)} 条测量：{saved.name}"))

    def edit_details(self):
        if self._refreshing:
            return
        try:
            row = self.current_row()
            values = {key: (edit.text().strip() if key == "sample_name" else
                            float(edit.text()) if edit.text().strip() else None)
                      for key, edit in self.fields.items()}
            if values["air_direct_attenuator_relative_standard_uncertainty"] is None:
                values["air_direct_attenuator_relative_standard_uncertainty"] = 0.
            self.replace_row(replace(row, **values))
        except (TypeError, ValueError) as error:
            self.show_details()
            self.error(error)

    def apply_shared_fields(self):
        try:
            row = self.current_row()
            keys = ("sample_thickness_mm", "wavelength_angstrom", "sample_aperture_diameter_mm")
            ids = self.selected_ids()
            self.store.set_task(replace(self.store.task, measurements=tuple(
                replace(r, **{key: getattr(row, key) for key in keys}) if r.id in ids else r
                for r in self.store.task.measurements)))
        except ValueError as error:
            self.error(error)

    def choose_scans(self, role):
        try:
            row = self.current_row()
            paths, _ = QFileDialog.getOpenFileNames(self, ROLE_LABELS[role], "", "ASCII (*.txt);;所有文件 (*)")
            if paths:
                self.replace_row(replace(row, **{role: tuple(paths)}))
                if role == "sample_scattering":
                    self.preview_sample()
        except (TypeError, ValueError) as error:
            self.error(error)

    def clear_scans(self, role):
        try:
            self.replace_row(replace(self.current_row(), **{role: ()}))
        except ValueError as error:
            self.error(error)

    def preview_sample(self):
        try:
            row = self.current_row()
            if not row.sample_scattering:
                raise ValueError("请先选择样品散射文件。")
            self.start_job(lambda job: read_ascii_scan(row.sample_scattering[0]), self.show_sample)
        except ValueError as error:
            self.error(error)

    def show_sample(self, scan):
        self.sample_view.set_detector_data(scan.detector_data, title=scan.scan_id, unit="counts")
        if self.store.task.profile is None:
            self.profile_fields["height"].setText(str(scan.detector_shape[0]))
            self.profile_fields["width"].setText(str(scan.detector_shape[1]))
        self.status.setText(f"尺寸 {scan.detector_shape}；dtz = {scan.motor_positions[0] if scan.motor_positions else '缺失'} mm")

    def apply_profile(self):
        try:
            values = self.profile_fields
            profile = InstrumentProfile((int(values["height"].text()), int(values["width"].text())),
                                        float(values["pixel_size_x_mm"].text()), float(values["pixel_size_y_mm"].text()),
                                        values["source"].text(), 0)
            if self.store.task.mask and self.store.task.mask.detector_shape != profile.detector_shape:
                raise ValueError("已加载 MASK 的尺寸与探测器不符。")
            self.store.set_task(replace(self.store.task, profile=profile))
        except (TypeError, ValueError) as error:
            self.error(error)

    def load_settings(self):
        path, _ = QFileDialog.getOpenFileName(self, "读取规约配置", "", "YAML (*.yaml *.yml)")
        if path:
            self.start_job(lambda job: read_settings(path), lambda values: self._loaded_settings(values, path))

    def _loaded_settings(self, values, path):
        self.store.set_task(replace(self.store.task, profile=values[0], options=values[1]))
        name = Path(path).name
        self.config_label.setText(name)
        self.status.setText(f"已读取规约配置：{name}")

    def save_settings(self):
        if self.store.task.profile is None:
            self.error("请先应用探测器参数。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存规约配置", "", "YAML (*.yaml)")
        if path:
            task = self.store.task
            self.start_job(lambda job: write_settings(task.profile, task.options, path, overwrite=True),
                           lambda result: self.config_label.setText(Path(result).name))

    def load_legacy(self, label, importer):
        path, _ = QFileDialog.getOpenFileName(self, f"导入旧版{label}", "", "YAML (*.yaml *.yml)")
        if not path:
            return
        task = self.store.task

        def completed(updated):
            if updated.measurements != task.measurements:
                self._states.clear()
                self.sample_view.clear()
            if updated.profile != task.profile or updated.options != task.options:
                self.config_label.setText("参数未保存")
            self.store.set_task(updated)
            self.status.setText(f"已导入旧版{label}：{Path(path).name}")

        self.start_job(lambda job: importer(task, path), completed)

    def load_mask(self):
        path, _ = QFileDialog.getOpenFileName(self, "独立 MASK", "", "YAML (*.yaml *.yml)")
        if path:
            self.start_job(lambda job: read_mask(path), lambda mask: self.set_mask(mask, path))

    def import_mask(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择包含 MASK 的仪器 YAML", "", "YAML (*.yaml *.yml)")
        if path:
            self.start_job(lambda job: read_instrument_config(path).mask_definition, lambda mask: self.set_mask(mask, None))

    def set_mask(self, mask, path):
        if self.store.task.profile and mask.detector_shape != self.store.task.profile.detector_shape:
            self.error("MASK 尺寸与探测器不符。")
            return
        self.store.set_task(replace(self.store.task, mask=mask, mask_path=path))

    def clear_mask(self):
        self.store.set_task(replace(self.store.task, mask=None, mask_path=None))

    def export_mask(self):
        try:
            mask = mask_definition(self.store.task)
        except ValueError as error:
            self.error(error)
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出 MASK", "", "YAML (*.yaml)")
        if path:
            self.start_job(lambda job: write_mask(mask, path, overwrite=True), lambda result: self.status.setText(f"已保存 {result}"))

    def choose_calibration(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择标定扫描", "", "ASCII (*.txt)")
        if paths:
            self._calibration_paths = tuple(paths)
            self.cal_files.setText("; ".join(Path(p).name for p in paths))
            self.invalidate_candidate()
            self.start_job(lambda job: read_ascii_scan(paths[0]), lambda scan: self.cal_view.set_detector_data(scan.detector_data, title=scan.scan_id))

    def choose_background(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择环法背景", "", "ASCII (*.txt)")
        if paths:
            self._background_paths = tuple(paths)
            self.bg_files.setText("; ".join(Path(p).name for p in paths))
            self.invalidate_candidate()

    def clear_background(self):
        self._background_paths = ()
        self.bg_files.setText("未选择（可选）")
        self.invalidate_candidate()

    def invalidate_candidate(self, *args):
        self._candidate = None
        if hasattr(self, "apply_button"):
            self.apply_button.setEnabled(False)

    def calculate_geometry(self):
        try:
            task, row = self.store.task, self.current_row()
            method = self.method.currentData()
            p = self.cal_parameters
            roi = tuple(int(v.strip()) for v in p["roi"].text().split(",")) if method == "direct_center" else None
            radius = (tuple(float(v.strip()) for v in p["radius"].text().split(","))
                      if method.startswith("ring") and p["radius"].text().strip() else None)
            kwargs = dict(paths=self._calibration_paths if method != "offset_plus_dtz" else (),
                          background_paths=self._background_paths if method.startswith("ring") else (),
                          roi=roi, radius_range=radius,
                          d_spacing=float(p["d"].text()) if method == "ring_distance" else None,
                          ring_order=int(p["order"].text()) if method == "ring_distance" else 1,
                          offset=float(p["offset"].text()) if method == "offset_plus_dtz" else None,
                          offset_source=p["source"].text(), normalization_mode=self.cal_normalization.currentText())
            self._candidate_revision = self.store.revision
            self.start_job(lambda job: run_calibration(task, row, method, **kwargs), self.show_calibration)
        except (TypeError, ValueError) as error:
            self.error(error)

    def show_calibration(self, record):
        self._candidate = record
        report = json.loads(record.report_json)
        methods = dict(direct_center="直射束质心", ring_center="标样环束心",
                       ring_distance="标样环样探距", offset_plus_dtz="offset + dtz")
        lines = [f"方法  {methods.get(record.method, record.method)}", f"适用 dtz  {record.motor_position_mm} mm"]
        if record.kind == "center":
            lines.append(f"束心 (x, y)  ({record.values[0]:.4f}, {record.values[1]:.4f}) pixel")
            errors = report.get("beam_center", report)
            if "standard_error_x_pixel" in errors:
                lines.append(f"统计标准误差 (x, y)  ({errors['standard_error_x_pixel']:.4g}, "
                             f"{errors['standard_error_y_pixel']:.4g}) pixel")
        else:
            lines.append(f"样探距  {record.values[0]:.4f} mm")
            lines.append(f"offset  {record.values[0] - record.motor_position_mm:.4f} mm")
            calibration = report.get("calibration", {})
            if "statistical_standard_error_mm" in calibration:
                lines.append(f"统计标准误差  {calibration['statistical_standard_error_mm']:.4g} mm")
            reference = report.get("reference", {})
            if reference:
                lines.append(f"参考间距  {reference['d_spacing_angstrom']:g} Å    "
                             f"环级次  {reference['ring_order']}")
        ring = report.get("ring_fit", {})
        if ring:
            lines.append(f"环半径  {ring['radius_mm']:.4f} mm    "
                         f"峰信噪比  {ring['peak_signal_to_noise']:.3g}")
        self.cal_report.setPlainText("\n".join(lines))
        if record.kind == "center":
            self.cal_view.show_geometry(record.values, report.get("ring_fit", {}).get("radius_mm"),
                                        (record.profile.pixel_size_x_mm, record.profile.pixel_size_y_mm))
        else:
            row = self.current_row()
            if row.center:
                self.cal_view.show_geometry(row.center.values, report.get("ring_fit", {}).get("radius_mm"),
                                            (record.profile.pixel_size_x_mm, record.profile.pixel_size_y_mm))
        self.apply_button.setEnabled(self._candidate_revision == self.store.revision)

    def apply_geometry(self):
        try:
            if self._candidate is None or self._candidate_revision != self.store.revision:
                raise ValueError("标定输入或任务已变化，请重新计算。")
            task, record, ids = self.store.task, self._candidate, self.selected_ids()
            self.start_job(lambda job: apply_calibration(task, record, ids), self.store.set_task)
        except (TypeError, ValueError) as error:
            self.error(error)

    def export_calibration(self):
        if self._candidate is None:
            self.error("请先完成标定计算。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出标定报告", "", "YAML (*.yaml)")
        if path:
            record = self._candidate
            self.start_job(lambda job: write_document(json.loads(record.report_json), path, overwrite=True),
                           lambda result: self.status.setText(f"已保存 {result}"))

    def choose_output(self):
        path = QFileDialog.getExistingDirectory(self, "输出目录", self.output_directory.text())
        if path:
            self.output_directory.setText(path)

    def start_batch(self, execute, all_rows):
        task = self.store.task
        selected = set(self.selected_ids())
        ids = tuple(r.id for r in task.measurements if all_rows or r.id in selected)
        if not ids:
            self.error("请选择测量。")
            return
        if not self.output_directory.text().strip():
            self.error("请选择输出目录。")
            return
        self._run_ids = ids
        output = Path(self.output_directory.text())
        overwrite = self.overwrite.isChecked()
        for id_ in ids:
            self._states[id_] = "待处理"
        def operation(job):
            snapshot = freeze_task(task, ids)
            request = BatchRequest(snapshot=snapshot, output_dir=output, overwrite=overwrite,
                                   command_line=("sans-reduce-gui",))
            job.runner = BatchRunner(request, on_event=job.progress.emit, should_cancel=job.cancel.is_set)
            return job.runner.run() if execute else job.runner.preflight()
        def completed(result):
            if execute:
                self.controller.finished.emit(result)
                self.status.setText(f"完成：{len(result.outcomes)} 条测量。")
                self.nav.setCurrentRow(4)
            else:
                self.status.setText(f"预检通过：{len(result)} 条测量，尚未写入结果。")
                for id_ in ids:
                    self._states[id_] = "预检通过"
                self.refresh()
        self.start_job(operation, completed)

    def start_job(self, operation, completed):
        if self._job is not None:
            self.error("请等待当前操作完成。")
            return
        job = Job(operation, self)
        job.succeeded.connect(completed)
        job.failed.connect(self.job_failed)
        job.progress.connect(self.on_progress)
        job.finished.connect(self.job_finished)
        self._job = job
        for widget in (self.toolbar, self.measurements_page, self.calibration_page, self.mask_page,
                       self.settings_page, self.preflight_button, self.selected_button, self.all_button):
            widget.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.status.setText("正在处理…")
        job.start()

    def on_progress(self, event):
        self.progress.setRange(0, event.total)
        self.progress.setValue(event.index + (1 if event.stage.value == "write" else 0))
        self.status.setText(f"{event.sample_name}：{event.stage.value}，{event.index + 1}/{event.total}")
        if event.index < len(self._run_ids):
            self._states[self._run_ids[event.index]] = "已完成" if event.stage.value == "write" else event.stage.value
        self.refresh()

    def job_failed(self, message):
        self.error(message)
        if self._job and self._job.runner:
            report = BatchReport(self._job.runner.outcomes, cancelled=self._job.cancel.is_set())
            for id_ in self._run_ids[len(report.outcomes):]:
                self._states[id_] = "已取消" if report.cancelled else "未完成"
            self.refresh()
            self.controller.finished.emit(report)
            self.status.setText(f"{'已取消' if report.cancelled else '失败'}；已完成 {len(report.outcomes)} 条并保留输出。{message}")

    def job_finished(self):
        job = self._job
        self._job = None
        for widget in (self.toolbar, self.measurements_page, self.calibration_page, self.mask_page,
                       self.settings_page, self.preflight_button, self.selected_button, self.all_button):
            widget.setEnabled(True)
        self.cancel_button.setEnabled(False)
        if job:
            job.deleteLater()

    def cancel_job(self):
        if self._job:
            self._job.cancel.set()
            self.status.setText("正在取消；等待当前计算安全完成。")

    def geometry_status(self, row):
        if row.center is None or row.distance is None:
            return "缺少束心" if row.center is None else "缺少距离"
        try:
            digest = mask_digest(self.store.task)
            for record in (row.center, row.distance):
                if record.profile != self.store.task.profile:
                    return "失效：探测器参数"
                if record.method != "offset_plus_dtz" and record.mask_digest != digest:
                    return "失效：MASK"
                if record.wavelength_angstrom is not None and record.wavelength_angstrom != row.wavelength_angstrom:
                    return "失效：波长"
                if record.beam_center_id and record.beam_center_id != row.center.id:
                    return "失效：束心"
            return "已应用，执行前核验"
        except ValueError:
            return "待核验"

    def refresh(self):
        ids = set(self.selected_ids()) if self.table.rowCount() else set()
        self._refreshing = True
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.store.task.measurements))
        for i, row in enumerate(self.store.task.measurements):
            def files(role):
                paths = getattr(row, role)
                return "" if not paths else Path(paths[0]).name + (f" +{len(paths)-1}" if len(paths)>1 else "")
            values = (row.sample_name, files("sample_scattering"), files("empty_cell_scattering"),
                      row.sample_thickness_mm, row.wavelength_angstrom,
                      row.center.motor_position_mm if row.center else "",
                      self.geometry_status(row), self._states.get(row.id, "待处理"),
                      row.distance.values[0] if row.distance else "")
            for j, value in enumerate(values):
                item = QTableWidgetItem("" if value is None else str(value))
                item.setData(Qt.ItemDataRole.UserRole, row.id)
                self.table.setItem(i, j, item)
            if row.id in ids:
                for j in range(self.table.columnCount()):
                    self.table.item(i, j).setSelected(True)
        self.table.blockSignals(False)
        self._refreshing = False
        profile = self.store.task.profile
        if profile:
            values = dict(height=profile.detector_shape[0], width=profile.detector_shape[1],
                          pixel_size_x_mm=profile.pixel_size_x_mm, pixel_size_y_mm=profile.pixel_size_y_mm, source=profile.source)
            for key, value in values.items():
                self.profile_fields[key].setText(str(value))
            try:
                mask = compile_valid_pixel_mask(mask_definition(self.store.task), detector_shape=profile.detector_shape)
                self.mask_summary.setText(f"{self.store.task.mask_path or ('内存 MASK' if self.store.task.mask else '未加载固定 MASK：全像素有效')}\n有效 {int(mask.sum())}/{mask.size}")
                self.mask_view.set_detector_data(mask.astype(float), mask=~mask, title="固定 MASK：红色为无效像素")
            except ValueError as error:
                self.mask_summary.setText(str(error))
        else:
            self.mask_summary.setText("请先设置探测器参数；未加载固定 MASK 时使用全部像素。")
            self.mask_view.clear()
        self.show_details()
        if self._candidate_revision != self.store.revision:
            self.apply_button.setEnabled(False)

    def show_details(self):
        if self._refreshing:
            return
        self._refreshing = True
        try:
            row = self.current_row()
        except ValueError:
            row = MeasurementDraft()
        for key, edit in self.fields.items():
            value = getattr(row, key)
            edit.setText("" if value is None else str(value))
        for role, edit in self.role_labels.items():
            edit.setText("; ".join(getattr(row, role)))
        self.apply_button.setText(f"应用到所选 {len(self.selected_ids())} 条测量")
        self._refreshing = False

    def closeEvent(self, event):
        if self._job is not None:
            self.cancel_job()
            event.ignore()
            return
        logging.getLogger().removeHandler(self._log_handler)
        super().closeEvent(event)
