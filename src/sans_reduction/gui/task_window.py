"""Desktop task workbench with explicit file selection and geometry review."""

from dataclasses import replace
import json
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel,
    QPushButton, QLineEdit, QListWidget, QStackedWidget, QTableWidget,
    QTableWidgetItem, QAbstractItemView, QFileDialog, QMessageBox,
    QComboBox, QCheckBox, QPlainTextEdit, QScrollArea, QSplitter, QHeaderView,
    QDockWidget, QProgressBar, QButtonGroup, QRadioButton, QFrame, QSizePolicy,
)

from sans_reduction.models.task import InstrumentProfile, MeasurementDraft, TaskDraft, ROLES
from sans_reduction.app.tasks import (
    apply_calibration, run_calibration, freeze_task, calibration_mismatch,
    import_legacy_instrument, mask_definition, mask_digest,
)
from sans_reduction.app import BatchRunner, BatchRequest, BatchReport
from sans_reduction.calibration import (
    SILVER_BEHENATE_D_SPACING_ANGSTROM, SILVER_STEARATE_D_SPACING_ANGSTROM,
)
from sans_reduction.io import read_ascii_scan, read_instrument_config, read_sensitivity_map
from sans_reduction.io.task_config import (
    read_measurements, write_measurements, read_settings, write_settings, read_mask, write_mask, write_document,
)
from sans_reduction.reduction.mask import compile_valid_pixel_mask
from sans_reduction.gui.pages.instrument_page import InstrumentPage
from sans_reduction.gui.pages.settings_page import SettingsPage
from sans_reduction.gui.pages.results_page import ResultsPage
from sans_reduction.gui.pages.scan_merge_page import ScanMergePage
from sans_reduction.gui.widgets.detector_view import DetectorView, DetectorSplitter
from sans_reduction.gui.widgets.panels import (
    PAGE_SPACING, PRIMARY_BUTTON_NAME, heading, page_layout, panel, style_value_controls,
)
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
        self._default_instrument_path = Path(application_directory) / "config" / "carr-sans-30m.yaml"
        self._displayed_profile = None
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
        toolbar.addStretch()
        self.config_label = QLabel("参数未保存", self)
        toolbar.addWidget(self.config_label)
        layout.addWidget(self.toolbar)
        self.nav = QListWidget(self)
        self.nav.setFixedWidth(145)
        self.pages = QStackedWidget(self)
        self.measurements_page = self.build_measurements()
        self.merge_page = ScanMergePage(self.start_job, self)
        self.instrument_page = self.build_instrument()
        self.calibration_page = self.build_calibration()
        self.mask_page = self.build_mask()
        self.settings_page = self.build_settings()
        self.results_page = ResultsPage(self.controller, self)
        for title, page in (
                ("测量", self.measurements_page), ("原始扫描合并", self.merge_page),
                ("谱仪配置", self.instrument_page), ("几何标定", self.calibration_page),
                ("MASK", self.mask_page), ("规约设置", self.settings_page), ("结果", self.results_page),
        ):
            self.nav.addItem(title)
            self.pages.addWidget(page)
        style_value_controls(self.pages)
        body = QHBoxLayout()
        body.addWidget(self.nav)
        body.addWidget(self.pages, 1)
        layout.addLayout(body, 1)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(0)

        self.batch_output = QWidget(self)
        output = QHBoxLayout(self.batch_output)
        output.setContentsMargins(0, 0, 0, 0)
        self.output_directory = QLineEdit(str(Path(application_directory) / "output"), self)
        output.addWidget(QLabel("输出目录"))
        output.addWidget(self.output_directory)
        output.addWidget(self.button("选择…", self.choose_output))
        self.overwrite = QCheckBox("允许覆盖结果", self)
        output.addWidget(self.overwrite)
        layout.addWidget(self.batch_output)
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
        self.status = QLabel(self)
        self.statusBar().addWidget(self.status, 1)
        self.merge_page.status_changed.connect(self.status.setText)
        self.pages.currentChanged.connect(self._update_job_controls)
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
        self._load_default_task()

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
        layout = page_layout(page)
        list_card = panel()
        list_layout = list_card.layout()
        list_header = QHBoxLayout()
        list_header.setSpacing(8)
        list_header.addWidget(heading("测量列表"))
        list_header.addStretch()
        for text, fn in (("添加测量", self.add_measurement), ("复制所选属性", self.copy_measurement),
                         ("移除所选", self.remove_measurements), ("查看样品数据", self.preview_sample),
                         ("导入测量…", self.import_measurements), ("导出测量…", self.export_measurements)):
            button = self.button(text, fn)
            if text == "添加测量":
                button.setObjectName(PRIMARY_BUTTON_NAME)
            list_header.addWidget(button)
        list_layout.addLayout(list_header)
        self.table = QTableWidget(0, 9, self)
        self.table.setHorizontalHeaderLabels(["样品名", "样品散射", "空 Cell 散射", "厚度 / mm", "波长 / Å",
                                             "dtz / mm", "几何状态", "执行状态", "实际距离 / mm"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(60)
        header.setStretchLastSection(False)
        for column in (0, 1, 2):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        for column in (3, 4, 5, 6, 7, 8):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.itemSelectionChanged.connect(self.show_details)
        list_layout.addWidget(self.table, 1)
        details = QWidget(self)
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(6)
        self.fields = {}
        short = QGridLayout()
        short.setHorizontalSpacing(12)
        short.setVerticalSpacing(6)
        short.setColumnStretch(1, 1)
        short.setColumnStretch(3, 1)
        for index, (key, label) in enumerate((("sample_name", "样品名"),
                                              ("sample_thickness_mm", "厚度 / mm"),
                                              ("wavelength_angstrom", "波长 / Å"),
                                              ("sample_aperture_diameter_mm", "光阑 / mm"))):
            edit = QLineEdit(self)
            edit.editingFinished.connect(self.edit_details)
            self.fields[key] = edit
            row, column = divmod(index, 2)
            short.addWidget(QLabel(label, self), row, column * 2)
            short.addWidget(edit, row, column * 2 + 1)
        details_layout.addLayout(short)
        attenuator = QFormLayout()
        attenuator.setVerticalSpacing(6)
        for key, label in (("air_direct_attenuator_transmission", "空气直射束衰减片透过率"),
                           ("air_direct_attenuator_relative_standard_uncertainty", "衰减片相对标准不确定度")):
            edit = QLineEdit(self)
            edit.editingFinished.connect(self.edit_details)
            self.fields[key] = edit
            attenuator.addRow(label, edit)
        details_layout.addLayout(attenuator)
        roles = QGridLayout()
        roles.setHorizontalSpacing(12)
        roles.setVerticalSpacing(4)
        roles.setColumnStretch(1, 1)
        self.role_labels = {}
        for offset, role in enumerate(ROLES):
            label = QLineEdit(self)
            label.setReadOnly(True)
            self.role_labels[role] = label
            roles.addWidget(QLabel(ROLE_LABELS[role], self), offset, 0)
            roles.addWidget(label, offset, 1)
            roles.addWidget(self.button("选择文件…", lambda checked=False, role=role: self.choose_scans(role)),
                           offset, 2)
            roles.addWidget(self.button("清空", lambda checked=False, role=role: self.clear_scans(role)),
                           offset, 3)
        details_layout.addLayout(roles)
        details_layout.addStretch(1)
        scroll = QScrollArea(self)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(details)
        scroll.viewport().setAutoFillBackground(False)
        details.setAutoFillBackground(False)
        details_card = panel()
        details_card.layout().setSpacing(10)
        details_header = QHBoxLayout()
        details_header.setSpacing(6)
        details_header.addWidget(heading("样品与扫描文件"))
        details_header.addStretch()
        details_header.addWidget(self.button("将实验条件和厚度应用到所选测量", self.apply_shared_fields))
        details_card.layout().addLayout(details_header)
        details_card.layout().addWidget(scroll, 1)
        self.sample_view = DetectorView(self, controls=True, panel_title="样品预览",
                                        empty_text="选择样品散射文件后可查看二维计数。")
        splitter = DetectorSplitter(self.sample_view, details_card, parent=self)
        vertical = QSplitter(Qt.Orientation.Vertical, page)
        vertical.setHandleWidth(PAGE_SPACING)
        vertical.setChildrenCollapsible(False)
        vertical.addWidget(list_card)
        vertical.addWidget(splitter)
        vertical.setStretchFactor(0, 2)
        vertical.setStretchFactor(1, 3)
        vertical.setSizes([200, 470])
        layout.addWidget(vertical, 1)
        return page

    def build_instrument(self):
        page = InstrumentPage(self)
        self.profile_fields = page.profile_fields
        page.choose_instrument.clicked.connect(self.load_instrument)
        page.apply_profile.clicked.connect(self.apply_profile)
        page.choose_sensitivity.clicked.connect(self.load_sensitivity)
        page.apply_sensitivity.toggled.connect(self.toggle_sensitivity)
        return page

    def toggle_sensitivity(self, checked):
        self.store.update_batch(apply_sensitivity=checked)
        self.config_label.setText("参数未保存")

    def build_settings(self):
        self.options_page = SettingsPage(self.store, self)
        page = QScrollArea(self)
        page.setFrameShape(QFrame.Shape.NoFrame)
        page.setWidgetResizable(True)
        page.setWidget(self.options_page)
        return page

    def build_mask(self):
        page = QWidget(self)
        layout = page_layout(page)
        card = panel()
        card_layout = card.layout()
        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.addWidget(heading("固定 MASK"))
        controls.addStretch()
        for label, fn in (("加载独立 MASK", self.load_mask), ("从仪器 YAML 导入 MASK", self.import_mask),
                          ("导出 MASK", self.export_mask), ("清除固定 MASK", self.clear_mask)):
            controls.addWidget(self.button(label, fn))
        card_layout.addLayout(controls)
        self.mask_summary = QLabel(self)
        self.mask_summary.setWordWrap(True)
        card_layout.addWidget(self.mask_summary)
        note = QLabel("固定 MASK 的矩形坐标为零起始且包含两端；最终 MASK 和束挡阴影保存在规约快照中。", self)
        note.setWordWrap(True)
        card_layout.addWidget(note)
        layout.addWidget(card)
        self.mask_view = DetectorView(self, colorbar=False, panel_title="MASK 预览",
                                      empty_text="请先在谱仪配置页设置探测器参数。")
        layout.addWidget(self.mask_view, 1)
        return page

    def build_calibration(self):
        page = QScrollArea(self)
        page.setWidgetResizable(True)
        page.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget(self)
        page.setWidget(body)
        layout = page_layout(body)
        card = panel()
        card_layout = card.layout()
        header = QHBoxLayout()
        header.addWidget(heading("标定方法与输入"))
        self.calibration_sensitivity = QLabel(self)
        self.calibration_sensitivity.setWordWrap(True)
        self.calibration_sensitivity.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.calibration_sensitivity, 1)
        card_layout.addLayout(header)
        inputs = QGridLayout()
        inputs.setHorizontalSpacing(12)
        inputs.setVerticalSpacing(8)
        inputs.setColumnStretch(1, 1)
        inputs.setColumnStretch(3, 1)
        self.method = QComboBox(self)
        for label, value in (("束心：标样衍射环", "ring_center"), ("束心：直射束", "direct_center"),
                             ("样探距：标样衍射环", "ring_distance"), ("样探距：offset + dtz", "offset_plus_dtz")):
            self.method.addItem(label, value)
        self.method.currentIndexChanged.connect(self.invalidate_candidate)
        inputs.addWidget(QLabel("方法"), 0, 0)
        inputs.addWidget(self.method, 0, 1)
        self.cal_files = QLabel("未选择", self)
        self.bg_files = QLabel("未选择（可选）", self)
        for row, label, files, callback in (
                (1, "标定扫描", self.cal_files, self.choose_calibration),
                (2, "环法背景", self.bg_files, self.choose_background)):
            files.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            scans = QHBoxLayout()
            scans.setSpacing(8)
            scans.addWidget(files, 1)
            if files is self.bg_files:
                scans.addWidget(self.button("清除环法背景", self.clear_background))
            inputs.addWidget(self.button(f"选择{label}…", callback), row, 0)
            inputs.addLayout(scans, row, 1)

        self.cal_normalization = QComboBox(self)
        self.cal_normalization.addItems(["none", "monitor", "time"])
        self.cal_normalization.currentTextChanged.connect(self.invalidate_candidate)
        inputs.addWidget(QLabel("环法预处理归一化"), 0, 2)
        inputs.addWidget(self.cal_normalization, 0, 3)
        self.cal_parameters = {}
        for key, label, row, column in (("radius", "环半径范围 / mm", 1, 2),
                                        ("offset", "已核准 offset / mm", 2, 2),
                                        ("roi", "直射束 ROI", 3, 0)):
            edit = QLineEdit(self)
            edit.textChanged.connect(self.invalidate_candidate)
            self.cal_parameters[key] = edit
            inputs.addWidget(QLabel(label), row, column)
            inputs.addWidget(edit, row, column + 1)
        self.cal_parameters["radius"].setPlaceholderText("最小值,最大值（留空自动搜索）")
        self.cal_parameters["roi"].setPlaceholderText("默认全局，或填 x1,x2,y1,y2")
        self.cal_parameters["roi"].setToolTip("留空使用全局。自定义范围按 x最小,x最大,y最小,y最大 填写，包含两端。")
        hint = QLabel("直射束质心法要求 ROI 内束斑完整、未饱和且背景可忽略。统计误差不含背景或遮挡偏差。")
        hint.setWordWrap(True)
        inputs.addWidget(hint, 3, 2, 1, 2)
        spacing = QLineEdit(self)
        spacing.setPlaceholderText("距离环法必填")
        spacing.textChanged.connect(self.invalidate_candidate)
        self.cal_parameters["d"] = spacing
        inputs.addWidget(QLabel("参考晶面间距 / Å"), 4, 0)
        inputs.addWidget(self.build_d_spacing_row(spacing), 4, 1, 1, 3)
        card_layout.addLayout(inputs)
        controls = QHBoxLayout()
        calculate = self.button("计算标定", self.calculate_geometry)
        calculate.setObjectName(PRIMARY_BUTTON_NAME)
        controls.addWidget(calculate)
        self.apply_button = self.button("应用到所选测量", self.apply_geometry)
        self.apply_button.setEnabled(False)
        controls.addWidget(self.apply_button)
        controls.addWidget(self.button("导出标定报告", self.export_calibration))
        controls.addStretch(1)
        card_layout.addLayout(controls)
        layout.addWidget(card)
        self.cal_view = DetectorView(self, colorbar=False, panel_title="标定预览",
                                     empty_text="选择标定扫描后可查看二维计数。")
        self.cal_report = QPlainTextEdit(self)
        self.cal_report.setReadOnly(True)
        self.cal_report.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.cal_report.setPlaceholderText("计算标定后可查看结果，确认后再应用到所选测量。")
        report_card = panel()
        report_card.layout().addWidget(heading("标定报告"))
        report_card.layout().addWidget(self.cal_report, 1)
        splitter = DetectorSplitter(self.cal_view, report_card, detector_first=True, parent=self)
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
                            or (key == "offset" and method == "offset_plus_dtz"))
        for button in self.d_spacing_presets.buttons():
            button.setEnabled(method == "ring_distance")
        self.cal_normalization.setEnabled(method.startswith("ring"))

    def _load_default_task(self):
        task = TaskDraft()
        path = self._default_instrument_path
        self.cal_normalization.setCurrentText("monitor")
        self.cal_parameters["roi"].clear()
        self.config_label.setText("参数未保存")
        try:
            task = import_legacy_instrument(task, path)
        except (OSError, TypeError, ValueError, OverflowError) as error:
            for edit in self.profile_fields.values():
                edit.clear()
            self.error(f"默认仪器配置 {path.name} 加载失败，请在“谱仪配置”页选择仪器配置或手动设置探测器参数。")
            self.log.appendPlainText(str(error))
        else:
            self.status.setText(f"已加载 {path.name}。在“测量”页新建测量，或进入“原始扫描合并”处理分段扫描。")
        self.store.set_task(task)

    def new_task(self):
        if self.store.task.measurements and QMessageBox.question(self, "新建任务", "清空当前任务选择和标定？原始文件和结果保留。") != QMessageBox.StandardButton.Yes:
            return
        self._candidate = None
        self._states.clear()
        self._calibration_paths = ()
        self._background_paths = ()
        self.cal_files.setText("未选择")
        self.cal_files.setToolTip("")
        self.bg_files.setText("未选择（可选）")
        self.bg_files.setToolTip("")
        self.cal_report.clear()
        self.sample_view.clear()
        self.merge_page.reset()
        self.cal_view.clear()
        self._load_default_task()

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
        task = self.store.task
        current = task.profile
        try:
            values = self.profile_fields
            shape = (int(values["height"].text()), int(values["width"].text()))
            pixel_x = float(values["pixel_size_x_mm"].text())
            pixel_y = float(values["pixel_size_y_mm"].text())
            if current and (shape, pixel_x, pixel_y) == (
                    current.detector_shape, current.pixel_size_x_mm, current.pixel_size_y_mm):
                self.status.setText("探测器参数已生效，无需重复应用。")
                return
            profile = InstrumentProfile(shape, pixel_x, pixel_y, "手动输入", 0)
        except (TypeError, ValueError) as error:
            self.error(f"探测器参数无效：{error}")
            return
        if self._apply_settings(profile, task.options):
            self.config_label.setText("参数未保存")
            message = "已将探测器参数应用到当前任务。"
            if any(row.center or row.distance for row in task.measurements):
                message += "请重新标定与新参数不匹配的测量。"
            self.status.setText(message)

    def _apply_settings(self, profile, options):
        task = self.store.task
        if task.mask and task.mask.detector_shape != profile.detector_shape:
            self.error("固定 MASK 尺寸与探测器不符。请先在 MASK 页清除固定 MASK，或导入匹配的仪器配置。")
            return False
        self.store.set_task(replace(task, profile=profile, options=options))
        return True

    def load_settings(self):
        path, _ = QFileDialog.getOpenFileName(self, "读取规约配置", "", "YAML (*.yaml *.yml)")
        if path:
            self.start_job(lambda job: read_settings(path), lambda values: self._loaded_settings(values, path))

    def _loaded_settings(self, values, path):
        if not self._apply_settings(*values):
            return
        name = Path(path).name
        self.config_label.setText(name)
        self.status.setText(f"已读取规约配置：{name}")

    def save_settings(self):
        if self.store.task.profile is None:
            self.error("请先在“谱仪配置”页选择仪器配置或应用探测器参数。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存规约配置", "", "YAML (*.yaml)")
        if path:
            task = self.store.task
            self.start_job(lambda job: write_settings(task.profile, task.options, path, overwrite=True),
                           lambda result: self.config_label.setText(Path(result).name))

    def load_instrument(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择仪器配置", str(self._default_instrument_path), "YAML (*.yaml *.yml)")
        if not path:
            return
        task = self.store.task

        def completed(updated):
            if updated.profile != task.profile:
                self.config_label.setText("参数未保存")
            self.store.set_task(updated)
            self.status.setText(f"已导入仪器配置：{Path(path).name}")

        self.start_job(lambda job: import_legacy_instrument(task, path), completed)

    def load_sensitivity(self):
        task = self.store.task
        if task.profile is None:
            self.error("请先在“谱仪配置”页确认探测器参数。")
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "选择探测器效率矩阵",
            task.profile.sensitivity_file or str(self._default_instrument_path.parent),
            "ASCII 乘法系数矩阵 (*.mask)",
        )
        if not path:
            return

        def load(job):
            mask = compile_valid_pixel_mask(mask_definition(task), detector_shape=task.profile.detector_shape)
            return read_sensitivity_map(path, valid_pixel_mask=mask)

        def completed(calibration):
            profile = replace(task.profile, sensitivity_file=calibration.source_file)
            # Matrix selection leaves pending edits to detector dimensions intact.
            self._displayed_profile = profile
            self.store.set_task(replace(task, profile=profile))
            self.config_label.setText("参数未保存")
            count = int(calibration.valid_pixel_mask.sum())
            state = "已启用" if task.options.apply_sensitivity else "尚未勾选探测器效率校正"
            self.status.setText(f"效率矩阵 {Path(path).name} 含 {count} 个有效系数，{state}。")

        self.start_job(load, completed)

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
            self.cal_files.setToolTip("\n".join(paths))
            self.invalidate_candidate()
            self.start_job(lambda job: read_ascii_scan(paths[0]), lambda scan: self.cal_view.set_detector_data(
                scan.detector_data, title=f"{scan.scan_id} 原始计数"))

    def choose_background(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择环法背景", "", "ASCII (*.txt)")
        if paths:
            self._background_paths = tuple(paths)
            self.bg_files.setText("; ".join(Path(p).name for p in paths))
            self.bg_files.setToolTip("\n".join(paths))
            self.invalidate_candidate()

    def clear_background(self):
        self._background_paths = ()
        self.bg_files.setText("未选择（可选）")
        self.bg_files.setToolTip("")
        self.invalidate_candidate()

    def invalidate_candidate(self, *args):
        self._candidate = None
        if hasattr(self, "apply_button"):
            self.apply_button.setEnabled(False)

    def _direct_beam_roi(self, task: TaskDraft) -> tuple[int, int, int, int]:
        text = self.cal_parameters["roi"].text().strip()
        if not text:
            if task.profile is None:
                raise ValueError("请先在“谱仪配置”页设置探测器参数。")
            height, width = task.profile.detector_shape
            return 0, width - 1, 0, height - 1
        try:
            x_min, x_max, y_min, y_max = map(int, text.split(","))
        except ValueError as error:
            raise ValueError("直射束 ROI 请按 x最小,x最大,y最小,y最大 填写四个整数，或留空使用全局。") from error
        return x_min, x_max, y_min, y_max

    def calculate_geometry(self):
        try:
            task, row = self.store.task, self.current_row()
            method = self.method.currentData()
            p = self.cal_parameters
            roi = self._direct_beam_roi(task) if method == "direct_center" else None
            radius = (tuple(float(v.strip()) for v in p["radius"].text().split(","))
                      if method.startswith("ring") and p["radius"].text().strip() else None)
            kwargs = dict(paths=self._calibration_paths if method != "offset_plus_dtz" else (),
                          background_paths=self._background_paths if method.startswith("ring") else (),
                          roi=roi, radius_range=radius,
                          d_spacing=float(p["d"].text()) if method == "ring_distance" else None,
                          ring_order=int(p["order"].text()) if method == "ring_distance" else 1,
                          normalization_mode=self.cal_normalization.currentText())
            if method == "offset_plus_dtz":
                kwargs.update(offset=float(p["offset"].text()), offset_source="手动输入")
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
        if record.apply_sensitivity:
            lines.append(f"探测器效率校正  {Path(record.profile.sensitivity_file).name}")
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
                self.nav.setCurrentRow(self.pages.indexOf(self.results_page))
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
        self._update_job_controls()
        self.status.setText("正在处理…")
        job.start()

    def _update_job_controls(self):
        busy = self._job is not None
        merging = self.pages.currentWidget() is self.merge_page
        for widget in (self.toolbar, self.measurements_page, self.merge_page, self.instrument_page,
                       self.calibration_page, self.mask_page, self.settings_page):
            widget.setEnabled(not busy)
        self.batch_output.setVisible(not merging)
        for widget in (self.preflight_button, self.selected_button, self.all_button):
            widget.setVisible(not merging)
            widget.setEnabled(not busy)
        self.progress.setVisible(not merging)
        self.cancel_button.setVisible(not merging or busy)
        self.cancel_button.setEnabled(busy)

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
        self._update_job_controls()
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
                mismatch = calibration_mismatch(record, self.store.task)
                if mismatch:
                    return f"失效：{mismatch}"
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
                item.setToolTip(item.text())
                item.setData(Qt.ItemDataRole.UserRole, row.id)
                self.table.setItem(i, j, item)
            if row.id in ids:
                for j in range(self.table.columnCount()):
                    self.table.item(i, j).setSelected(True)
        self.table.blockSignals(False)
        self._refreshing = False
        profile = self.store.task.profile
        if profile and profile is not self._displayed_profile:
            values = dict(height=profile.detector_shape[0], width=profile.detector_shape[1],
                          pixel_size_x_mm=profile.pixel_size_x_mm, pixel_size_y_mm=profile.pixel_size_y_mm)
            for key, value in values.items():
                self.profile_fields[key].setText(str(value))
        self._displayed_profile = profile
        sensitivity_file = profile.sensitivity_file if profile else None
        state = "未启用"
        if self.store.batch.apply_sensitivity:
            state = Path(sensitivity_file).name if sensitivity_file else "缺少效率矩阵"
        self.calibration_sensitivity.setText(
            f"探测器效率校正（束心和环法测距）  {state}。标定前请在“谱仪配置”中确认。"
        )
        mask = None
        if profile:
            try:
                mask = compile_valid_pixel_mask(mask_definition(self.store.task), detector_shape=profile.detector_shape)
                source = self.store.task.mask_path or ("内存 MASK" if self.store.task.mask else "未加载固定 MASK")
                self.mask_summary.setText(f"{source}    有效像素 {int(mask.sum()):,} / {mask.size:,}")
                self.mask_view.set_detector_data(mask.astype(float), mask=~mask, title="固定 MASK：红色为无效像素")
            except ValueError as error:
                self.mask_summary.setText(str(error))
        else:
            self.mask_summary.setText("请先设置探测器参数；未加载固定 MASK 时使用全部像素。")
            self.mask_view.clear()
        self.instrument_page.refresh(profile, self.store.batch.apply_sensitivity, mask)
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
            edit.setToolTip("\n".join(getattr(row, role)))
        self.apply_button.setText(f"应用到所选 {len(self.selected_ids())} 条测量")
        self._refreshing = False

    def closeEvent(self, event):
        if self._job is not None:
            self.cancel_job()
            event.ignore()
            return
        logging.getLogger().removeHandler(self._log_handler)
        super().closeEvent(event)
