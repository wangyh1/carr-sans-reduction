"""Matplotlib canvas used for I(q) curves."""

from typing import Optional

import numpy as np
from matplotlib.backends.backend_qtagg import (
    FigureCanvasQTAgg,
    NavigationToolbar2QT,
)
from matplotlib.figure import Figure
from PySide6.QtWidgets import QVBoxLayout, QWidget

from sans_reduction.models.iq_curve import IqCurve


class IqCurveCanvas(QWidget):
    """Show one or more I(q) curves with their uncertainty bars."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._figure = Figure(figsize=(6.0, 4.0), layout="constrained")
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._axes = self._figure.add_subplot(111)
        self._toolbar = NavigationToolbar2QT(self._canvas, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._toolbar)
        layout.addWidget(self._canvas)
        self._log_scale = False
        self.clear()

    def set_log_scale(self, enabled: bool) -> None:
        """Switch the intensity axis between linear and logarithmic."""

        self._log_scale = enabled
        self.redraw()

    @property
    def log_scale(self) -> bool:
        return self._log_scale

    def clear(self) -> None:
        """Empty the canvas and draw axis labels only."""

        self._curves: list[tuple[str, IqCurve]] = []
        self.redraw()

    def set_curves(self, curves: list[tuple[str, IqCurve]]) -> None:
        """Replace the displayed curves; labels are curve legends."""

        self._curves = list(curves)
        self.redraw()

    def redraw(self) -> None:
        """Render the current state."""

        axes = self._axes
        axes.clear()
        if not self._curves:
            axes.set_xlabel("Q (1/angstrom)")
            axes.set_ylabel("I(Q)")
            axes.grid(True, alpha=0.3)
            self._canvas.draw_idle()
            return
        unit = self._curves[0][1].intensity_unit
        for label, curve in self._curves:
            q = np.asarray(curve.q, dtype=float)
            intensity = np.asarray(curve.intensity, dtype=float)
            uncertainty = np.asarray(curve.uncertainty, dtype=float)
            if self._log_scale:
                positive = (intensity > 0) & (uncertainty > 0)
                q = q[positive]
                intensity = intensity[positive]
                uncertainty = uncertainty[positive]
            axes.errorbar(
                q,
                intensity,
                yerr=uncertainty,
                marker="o",
                markersize=3.0,
                linewidth=1.0,
                capsize=2.0,
                label=label,
            )
        if self._log_scale:
            axes.set_yscale("log")
        axes.set_xlabel(f"Q ({self._curves[0][1].q_unit})")
        axes.set_ylabel(f"I(Q) ({unit})")
        axes.grid(True, alpha=0.3)
        if len(self._curves) > 1:
            axes.legend(fontsize=8)
        self._canvas.draw_idle()


__all__ = [
    "IqCurveCanvas",
]
