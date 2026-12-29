"""Two-dimensional detector preview."""

from typing import Optional
import math

import matplotlib
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.colors import LogNorm, Normalize, SymLogNorm
from matplotlib.figure import Figure
from matplotlib.ticker import LogFormatterMathtext, NullLocator
import numpy as np
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSplitter, QVBoxLayout, QWidget

from sans_reduction.gui.widgets.panels import PAGE_SPACING, heading, style_detector_view


class DetectorView(QWidget):
    """Show a detector matrix in a centred canvas with a fixed aspect ratio."""

    def __init__(self, parent: Optional[QWidget] = None, *,
                 controls: bool = False, colorbar: bool = True,
                 mask_color: Optional[str] = None, panel_title: str = "",
                 empty_text: str = "") -> None:
        super().__init__(parent)
        self._show_colorbar = colorbar
        self._mask_color = mask_color
        self._data = None
        self._mask = None
        self._title = ""
        self._unit = ""
        self._figure = Figure(figsize=(4.8, 4.0), layout="constrained")
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._image = None
        self._colorbar = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.display_controls = QWidget(self)
        toolbar = QHBoxLayout(self.display_controls)
        toolbar.setContentsMargins(0, 0, 0, 0)
        self.colormap = QComboBox(self)
        self.colormap.addItems(["viridis", "plasma", "inferno", "magma", "cividis", "turbo", "gray", "coolwarm"])
        self.intensity_scale = QComboBox(self)
        self.intensity_scale.addItems(["对数", "线性"])
        self.intensity_scale.setToolTip("含零或负强度时使用带符号的对数色标，零附近线性过渡。")
        toolbar.addWidget(QLabel("色图", self))
        toolbar.addWidget(self.colormap)
        toolbar.addWidget(QLabel("强度轴", self))
        toolbar.addWidget(self.intensity_scale)
        if panel_title:
            style_detector_view(self)
            header = QHBoxLayout()
            header.setSpacing(6)
            header.addWidget(heading(panel_title))
            header.addStretch()
            header.addWidget(self.display_controls)
            layout.addLayout(header)
        else:
            toolbar.addStretch()
            layout.addWidget(self.display_controls)
        self.display_controls.setVisible(controls)
        self._plot_area = QWidget(self)
        self._plot_area.setMinimumSize(180, 180)
        self._canvas.setParent(self._plot_area)
        self._empty = QLabel(empty_text, self._plot_area)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        QVBoxLayout(self._plot_area).addWidget(self._empty)
        self._plot_area.installEventFilter(self)
        layout.addWidget(self._plot_area, 1)
        self.colormap.currentTextChanged.connect(self.redraw)
        self.intensity_scale.currentTextChanged.connect(self.redraw)
        self.clear()

    def eventFilter(self, watched, event):
        if watched is self._plot_area and event.type() == QEvent.Type.Resize:
            ratio = self.aspect_ratio
            width = min(self._plot_area.width(), int(self._plot_area.height() * ratio))
            height = int(width / ratio)
            self._canvas.setGeometry((self._plot_area.width() - width) // 2,
                                     (self._plot_area.height() - height) // 2, width, height)
        return super().eventFilter(watched, event)

    @property
    def aspect_ratio(self) -> float:
        return 1.2 if self._show_colorbar else 1.05

    def clear(self) -> None:
        """Remove the current image."""

        self._data = None
        self._mask = None
        self._image = None
        self._colorbar = None
        self._empty.show()
        self._canvas.hide()
        self._figure.clear()
        self._axes = self._figure.add_subplot(111)
        self._axes.set_axis_off()
        self._canvas.draw_idle()

    def set_detector_data(
            self,
            data: np.ndarray,
            *,
            mask: Optional[np.ndarray] = None,
            title: str = "",
            unit: str = "",
    ) -> None:
        """Render a detector matrix, optionally darkening masked pixels."""

        values = np.asarray(data, dtype=float)
        if values.ndim != 2 or not values.size or not np.all(np.isfinite(values)):
            raise ValueError("detector data must be a nonempty finite 2D array.")
        masked = None if mask is None else np.asarray(mask, dtype=bool)
        if masked is not None and masked.shape != values.shape:
            raise ValueError("display mask shape must match detector data.")
        self._data = values.copy()
        self._mask = None if masked is None else masked.copy()
        self._title = title
        self._unit = unit
        self._empty.hide()
        self._canvas.show()
        self.redraw()

    def redraw(self) -> None:
        """Apply display controls to the stored matrix without changing its values."""
        if self._data is None:
            return
        values = self._data
        visible = values if self._mask is None else values[~self._mask]
        if not visible.size:
            visible = values
        minimum, maximum = float(visible.min()), float(visible.max())
        logarithmic = self.intensity_scale.currentIndex() == 0
        if logarithmic:
            nonzero = np.abs(visible[visible != 0])
            threshold = 1.0 if not nonzero.size else float(nonzero.min())
            lower = -10. ** np.ceil(np.log10(-minimum)) if minimum < 0 else 0.
            if minimum > 0:
                lower = 10. ** np.floor(np.log10(minimum))
            upper = 10. ** np.ceil(np.log10(maximum)) if maximum > 0 else 0.
            if maximum < 0:
                upper = -10. ** np.floor(np.log10(-maximum))
            if upper <= lower:
                upper = lower + max(abs(lower), 1.)
            if minimum > 0:
                norm = LogNorm(vmin=lower, vmax=upper)
            else:
                norm = SymLogNorm(linthresh=threshold, base=10, vmin=lower, vmax=upper)
        else:
            norm = Normalize(vmin=minimum, vmax=maximum if maximum > minimum else minimum + 1.0)
        self._figure.clear()
        self._axes = self._figure.add_subplot(111)
        self._image = self._axes.imshow(
            values,
            origin="lower",
            cmap=self.colormap.currentText(),
            norm=norm,
            interpolation="nearest",
            aspect="equal",
        )
        if self._mask is not None:
            overlay = np.ma.masked_where(~self._mask, self._mask)
            self._axes.imshow(overlay, origin="lower", interpolation="nearest",
                              alpha=1.0 if self._mask_color else 0.55,
                              cmap=matplotlib.colors.ListedColormap([self._mask_color or "#d62728"]),
                              vmin=0, vmax=1)
        self._colorbar = None
        if self._show_colorbar:
            self._colorbar = self._figure.colorbar(self._image, ax=self._axes,
                                                   label=self._unit or "I")
            if logarithmic:
                self._colorbar.set_ticks(self._log_ticks(norm.vmin, norm.vmax))
                self._colorbar.formatter = LogFormatterMathtext(base=10)
                self._colorbar.update_ticks()
                self._colorbar.ax.yaxis.set_minor_locator(NullLocator())
        self._axes.set_anchor("C")
        self._axes.set_title(self._title, fontsize=9, wrap=True)
        self._axes.set_xlabel("detector x / pixel", fontsize=8)
        self._axes.set_ylabel("detector y / pixel", fontsize=8)
        self._canvas.draw_idle()

    @staticmethod
    def _log_ticks(minimum, maximum):
        """Use signed powers of ten and zero as colour-bar ticks."""
        ticks = []
        for sign, lower, upper in ((-1, max(0., -maximum), -minimum),
                                   (1, max(0., minimum), maximum)):
            if upper <= 0:
                continue
            # Bound the number of decades near zero for readable signed scales.
            lower = lower if lower > 0 else upper * 1e-4
            exponents = np.arange(np.ceil(np.log10(lower)), np.floor(np.log10(upper)) + 1)
            ticks.extend(sign * np.power(10., exponents[::max(1, int(np.ceil(len(exponents) / 6)))]))
        if minimum <= 0 <= maximum:
            ticks.append(0.)
        return sorted(ticks)

    def show_geometry(self, center, radius_mm=None, pixel_size=None):
        """Overlay a calibrated centre and optional physical-radius ellipse."""
        self._axes.plot([center[0]], [center[1]], marker="+", color="cyan", markersize=16)
        if radius_mm is not None and pixel_size is not None:
            from matplotlib.patches import Ellipse
            self._axes.add_patch(Ellipse(center, 2 * radius_mm / pixel_size[0],
                                        2 * radius_mm / pixel_size[1], fill=False, color="cyan"))
        self._canvas.draw_idle()


class DetectorSplitter(QSplitter):
    """Resize the detector pane proportionally when dragging its separator."""

    def __init__(self, detector: DetectorView, details: QWidget, *,
                 detector_first: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.detector = detector
        self._detector_first = detector_first
        self._fraction = .52
        self.setHandleWidth(PAGE_SPACING)
        for widget in ((detector, details) if detector_first else (details, detector)):
            self.addWidget(widget)
        self.setChildrenCollapsible(False)
        hint = detector.minimumSizeHint()
        self._minimum_width = math.ceil(max(hint.width(), hint.height() * detector.aspect_ratio))
        self._details_width = max(120, details.minimumSizeHint().width())
        self.setMinimumSize(self._minimum_width + self._details_width + self.handleWidth(),
                            math.ceil(self._minimum_width / detector.aspect_ratio))
        self.splitterMoved.connect(self._on_splitter_moved)

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if event.type() == QEvent.Type.Show:
            # Nested splitters finish laying out their children after the show event.
            QTimer.singleShot(0, self._fit_panel)
        elif event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self._fit_panel()
        return handled

    def _on_splitter_moved(self, position, index):
        self._fraction = self.detector.width() / self.width()
        self._fit_panel()

    def _fit_panel(self):
        available = self.width() - self._details_width - self.handleWidth()
        maximum = min(available, math.floor(self.height() * self.detector.aspect_ratio))
        width = max(self._minimum_width, min(round(self.width() * self._fraction), maximum))
        remaining = self.width() - width - self.handleWidth()
        sizes = [width, remaining] if self._detector_first else [remaining, width]
        if self.sizes() != sizes:
            self.setSizes(sizes)
        # A maximum height on a splitter child would also cap the adjacent card.
        width = self.detector.width()
        self.detector.resize(width, round(width / self.detector.aspect_ratio))


__all__ = ["DetectorView", "DetectorSplitter"]
