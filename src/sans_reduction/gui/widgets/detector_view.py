"""Two-dimensional detector preview."""

from typing import Optional

import matplotlib
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
import numpy as np
from PySide6.QtWidgets import QVBoxLayout, QWidget


class DetectorView(QWidget):
    """Show one detector matrix with a logarithmic colour scale."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._figure = Figure(figsize=(4.0, 4.0), layout="constrained")
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._axes = self._figure.add_subplot(111)
        self._image = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._canvas)
        self.clear()

    def clear(self) -> None:
        """Remove the current image."""

        self._axes.clear()
        self._axes.set_axis_off()
        self._canvas.draw_idle()

    def set_detector_data(
            self,
            data: np.ndarray,
            *,
            mask: Optional[np.ndarray] = None,
            title: str = "",
    ) -> None:
        """Render a detector matrix, optionally darkening masked pixels."""

        values = np.asarray(data, dtype=float)
        if values.ndim != 2:
            raise ValueError("detector data must be a 2D array.")
        display = np.log1p(np.clip(values, 0.0, None))
        self._axes.clear()
        self._axes.set_axis_on()
        image = self._axes.imshow(
            display,
            origin="lower",
            cmap="viridis",
            interpolation="nearest",
        )
        if mask is not None:
            masked = np.asarray(mask, dtype=bool)
            if masked.shape == values.shape:
                overlay = np.ma.masked_where(~masked, masked)
                self._axes.imshow(
                    overlay,
                    origin="lower",
                    cmap=matplotlib.colors.ListedColormap(["#d62728"]),
                    interpolation="nearest",
                    alpha=0.55,
                    vmin=0,
                    vmax=1,
                )
        # The colour axis is logarithmic in the original counts.
        ticks = np.linspace(display.min(), display.max(), 5)
        self._axes.figure.colorbar(
            image,
            ax=self._axes,
            label="log(1 + counts)",
            ticks=ticks,
        )
        self._axes.set_title(title, fontsize=9)
        self._axes.set_xlabel("detector x / pixel", fontsize=8)
        self._axes.set_ylabel("detector y / pixel", fontsize=8)
        self._canvas.draw_idle()


__all__ = [
    "DetectorView",
]
