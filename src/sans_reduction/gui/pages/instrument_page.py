"""Detector geometry, efficiency selection and calibration preview."""

from pathlib import Path
from typing import Optional

import numpy as np
from PySide6.QtCore import QObject, QSignalBlocker, QThreadPool, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QBoxLayout, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from sans_reduction.gui.widgets.detector_view import DetectorView
from sans_reduction.gui.widgets.panels import (
    PAGE_SPACING, PRIMARY_BUTTON_NAME, heading, page_layout, panel, style_heading,
)
from sans_reduction.io import read_sensitivity_map
from sans_reduction.models.task import InstrumentProfile


class _PreviewRequest(QObject):
    """Read the optional file separately from task validation and execution."""

    finished = Signal(object, object)

    def __init__(self, path: str) -> None:
        super().__init__()
        self.path = path

    def run(self) -> None:
        try:
            result = read_sensitivity_map(self.path)
        except (OSError, TypeError, ValueError) as error:
            result = str(error)
        self.finished.emit(self, result)


class InstrumentPage(QScrollArea):
    """Keep editable detector settings alongside the selected coefficient map."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._profile = None
        self._request = None
        self._calibration = None
        self._fixed_mask = None
        body = QWidget()
        self.setWidget(body)
        self.columns = page_layout(body, horizontal=True)
        controls = QVBoxLayout()
        controls.setSpacing(PAGE_SPACING)
        controls.addWidget(self._build_detector())
        controls.addWidget(self._build_efficiency())
        controls.addWidget(self._build_coverage())
        controls.addStretch()
        self.columns.addLayout(controls, 5)
        self.preview_panel = self._build_preview()
        self.columns.addWidget(self.preview_panel, 6)

    def _build_detector(self) -> QWidget:
        card = panel()
        layout = card.layout()
        header = QHBoxLayout()
        header.addWidget(heading("探测器参数"))
        self.source = QLabel()
        self.source.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.source.setTextFormat(Qt.TextFormat.PlainText)
        self.source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.source, 1)
        layout.addLayout(header)
        self.profile_fields = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(7)
        for index, (name, text) in enumerate((
            ("width", "宽度 / 像素"), ("height", "高度 / 像素"),
            ("pixel_size_x_mm", "X 像素尺寸 / mm"), ("pixel_size_y_mm", "Y 像素尺寸 / mm"),
        )):
            row, col = divmod(index, 2)
            edit = QLineEdit()
            edit.setAccessibleName(text)
            label = QLabel(text)
            label.setBuddy(edit)
            self.profile_fields[name] = edit
            grid.addWidget(label, row * 2, col)
            grid.addWidget(edit, row * 2 + 1, col)
        self.choose_instrument = QPushButton("选择仪器配置")
        self.choose_instrument.setToolTip("从仪器 YAML 加载探测器参数、固定 MASK 和效率矩阵路径。")
        self.apply_profile = QPushButton("应用探测器参数")
        self.apply_profile.setObjectName(PRIMARY_BUTTON_NAME)
        grid.setRowMinimumHeight(4, 2)
        grid.addWidget(self.choose_instrument, 5, 0)
        grid.addWidget(self.apply_profile, 5, 1)
        layout.addLayout(grid)
        note = QLabel("dtz 取扫描头 motor positions 的第一项，单位为 mm。")
        note.setWordWrap(True)
        layout.addWidget(note)
        return card

    def _build_efficiency(self) -> QWidget:
        card = panel()
        layout = card.layout()
        self.apply_sensitivity = QCheckBox("探测器效率校正")
        style_heading(self.apply_sensitivity)
        layout.addWidget(self.apply_sensitivity)
        self.sensitivity_file = QLineEdit()
        self.sensitivity_file.setReadOnly(True)
        self.sensitivity_file.setAccessibleName("效率矩阵路径")
        self.sensitivity_file.setPlaceholderText("未选择 .mask 文件")
        self.choose_sensitivity = QPushButton("选择效率矩阵…")
        files = QHBoxLayout()
        files.addWidget(self.sensitivity_file, 1)
        files.addWidget(self.choose_sensitivity)
        layout.addLayout(files)
        note = QLabel("归一化前校正散射、直射束和标定扫描。\n更改开关或矩阵后，请重新标定束心和环法样探距。")
        note.setWordWrap(True)
        layout.addWidget(note)
        return card

    def _build_coverage(self) -> QWidget:
        card = panel()
        layout = card.layout()
        header = QHBoxLayout()
        header.addWidget(heading("可用像素"))
        header.addStretch()
        self.coverage_count = QLabel()
        header.addWidget(self.coverage_count)
        layout.addLayout(header)
        self.coverage = QProgressBar()
        self.coverage.setAccessibleName("束挡检测前可用像素比例")
        self.coverage.setTextVisible(False)
        self.coverage.setFixedHeight(8)
        layout.addWidget(self.coverage)
        self.exclusions = QLabel()
        self.exclusions.setWordWrap(True)
        layout.addWidget(self.exclusions)
        return card

    def _update_coverage(self) -> None:
        fixed = self._fixed_mask
        enabled = self.apply_sensitivity.isChecked()
        if enabled:
            self.state.setText("已启用" if self._calibration is not None else "尚无有效矩阵")
        else:
            self.state.setText("仅预览，未启用")
        self.coverage_count.clear()
        self.coverage.setValue(0)
        if fixed is None:
            self.exclusions.setText("请先确认探测器和固定 MASK。")
            return
        count = fixed_count = int(fixed.sum())
        if enabled:
            if self._calibration is None:
                self.exclusions.setText("等待有效的效率矩阵。")
                return
            try:
                count = int(self._calibration.combine_mask(fixed).sum())
            except ValueError:
                self.exclusions.setText("固定 MASK 与效率矩阵合并后没有可用像素。")
                return
        self.coverage_count.setText(f"{count:,} / {fixed.size:,}   ({count / fixed.size:.1%})")
        self.coverage.setValue(round(100 * count / fixed.size))
        self.exclusions.setText(
            f"固定 MASK 排除 {fixed.size - fixed_count:,} 个，效率校正另排除 {fixed_count - count:,} 个。"
            "未计入束挡阴影。"
        )

    def _build_preview(self) -> QWidget:
        card = panel()
        layout = card.layout()
        header = QHBoxLayout()
        header.addWidget(heading("校正矩阵预览"))
        header.addStretch()
        self.state = QLabel()
        header.addWidget(self.state)
        layout.addLayout(header)
        self.preview = DetectorView(mask_color="#d8dfe7")
        self.preview.intensity_scale.setCurrentText("线性")
        self.preview.setMinimumHeight(260)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.message, 1)
        layout.addWidget(self.preview, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        return card

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        narrow = self.width() < 780
        self.columns.setDirection(QBoxLayout.Direction.TopToBottom if narrow
                                  else QBoxLayout.Direction.LeftToRight)
        self.preview.setMinimumHeight(min(440, self.width() // 2) if narrow else 260)

    def refresh(self, profile: Optional[InstrumentProfile], enabled: bool,
                fixed_mask: Optional[np.ndarray]) -> None:
        self._fixed_mask = fixed_mask
        with QSignalBlocker(self.apply_sensitivity):
            self.apply_sensitivity.setChecked(enabled)
        self.choose_sensitivity.setEnabled(profile is not None)
        path = profile.sensitivity_file if profile else None
        self.sensitivity_file.setText(path or "")
        self.sensitivity_file.setToolTip(path or "")
        source = profile.source if profile else "未配置"
        self.source.setText(Path(source).name)
        self.source.setToolTip(source)
        if self._profile is not profile:
            self._profile = profile
            self._request = None
            self._calibration = None
            if self.isVisible():
                self._load_preview()
        self._update_coverage()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._load_preview()

    def _load_preview(self) -> None:
        self._request = None
        self._calibration = None
        self._update_coverage()
        self.preview.hide()
        self.summary.hide()
        self.message.show()
        if self._profile is None or not self._profile.sensitivity_file:
            self.message.setText("选择效率矩阵后可查看系数分布和无标定区域。")
            return
        self.message.setText("正在读取效率矩阵…")
        self._request = _PreviewRequest(self._profile.sensitivity_file)
        self._request.finished.connect(self._show_preview)
        QThreadPool.globalInstance().start(self._request.run)

    @Slot(object, object)
    def _show_preview(self, request, result) -> None:
        if request is not self._request:
            return
        self._request = None
        if isinstance(result, str):
            self.message.setText(f"无法预览效率矩阵\n{result}")
            return
        if result.coefficients.shape != self._profile.detector_shape:
            self.message.setText("效率矩阵尺寸与已应用的探测器参数不符，请重新选择。")
            return
        self._calibration = result
        self._update_coverage()
        valid = result.valid_pixel_mask
        values = result.coefficients[valid]
        self.message.hide()
        self.preview.show()
        self.preview.set_detector_data(result.correction_factor, mask=~valid, unit="C")
        self.summary.setText(
            f"系数范围  {values.min():.4f} – {values.max():.4f}      有效系数  {values.size:,}\n"
            f"灰色区域表示 {valid.size - values.size:,} 个无标定像素。"
        )
        self.summary.show()
