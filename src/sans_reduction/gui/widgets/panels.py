"""Card panels, headings and control styling shared by the workbench pages."""

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QBoxLayout, QComboBox, QFrame, QLabel,
    QStyleFactory, QVBoxLayout, QWidget,
)

PAGE_SPACING = 16
PANEL_MARGINS = (20, 18, 20, 18)
PANEL_OBJECT_NAME = "workbenchPanel"
DETECTOR_OBJECT_NAME = "detectorPanel"
PRIMARY_BUTTON_NAME = "apply"

STYLE_SHEET = """
QFrame#workbenchPanel, QWidget#detectorPanel {
    background: palette(base); border: 1px solid palette(midlight);
    border-radius: 8px;
}
QLineEdit, QPlainTextEdit { padding: 5px 7px; border: 1px solid palette(mid); border-radius: 4px; }
QLineEdit:focus, QPlainTextEdit:focus { border-color: palette(highlight); }
QLineEdit:read-only, QLineEdit:disabled { background: palette(alternate-base); }
QComboBox, QSpinBox, QDoubleSpinBox { min-height: 28px; }
QSplitter::handle { background: transparent; }
QPushButton {
    min-height: 28px; padding: 0 10px; background: palette(base);
    border: 1px solid palette(midlight); border-radius: 4px;
}
QPushButton:enabled:hover, QPushButton:focus { border-color: palette(highlight); }
QPushButton:pressed { background: palette(alternate-base); }
QPushButton#apply:enabled {
    background: palette(highlight); color: palette(highlighted-text);
    border-color: palette(highlight);
}
QPushButton#apply:hover, QPushButton#apply:focus { border-color: palette(text); }
QPushButton#apply:pressed { background: palette(dark); }
QProgressBar { border: none; background: palette(midlight); border-radius: 4px; }
QProgressBar::chunk { background: palette(highlight); border-radius: 4px; }
"""


def page_layout(widget: QWidget, *, horizontal: bool = False) -> QBoxLayout:
    """Give each page body the same outer margins and space between cards."""

    apply_style(widget)
    direction = QBoxLayout.Direction
    layout = QBoxLayout(direction.LeftToRight if horizontal else direction.TopToBottom, widget)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(PAGE_SPACING)
    return layout


def panel() -> QFrame:
    """Return a card frame using the shared margins and spacing."""

    frame = QFrame()
    frame.setObjectName(PANEL_OBJECT_NAME)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*PANEL_MARGINS)
    layout.setSpacing(14)
    return frame


def style_heading(widget: QWidget) -> None:
    """Use the same title font for labels and checkable headings."""

    font = widget.font()
    font.setBold(True)
    font.setPointSizeF(font.pointSizeF() + 2)
    widget.setFont(font)


def heading(text: str, parent: Optional[QWidget] = None) -> QLabel:
    """Return a bold section title."""

    label = QLabel(text, parent)
    style_heading(label)
    return label


def apply_style(widget: QWidget) -> None:
    """Apply the shared card and control styling to one page."""

    widget.setStyleSheet(STYLE_SHEET)


def style_value_controls(pages: QWidget) -> None:
    """Keep combo and spin arrows intact under the Windows 11 stylesheet engine."""

    if QApplication.style().name().lower() != "windows11":
        return
    style = QStyleFactory.create("Fusion")
    if style is not None:
        style.setParent(pages)
        for kind in (QComboBox, QAbstractSpinBox):
            for editor in pages.findChildren(kind):
                editor.setStyle(style)


def style_detector_view(view: QWidget) -> None:
    """Draw a detector preview as a card without changing its parent."""

    view.setObjectName(DETECTOR_OBJECT_NAME)
    view.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    view.layout().setContentsMargins(*PANEL_MARGINS)
    view.layout().setSpacing(8)


__all__ = [
    "DETECTOR_OBJECT_NAME",
    "PAGE_SPACING",
    "PANEL_OBJECT_NAME",
    "PRIMARY_BUTTON_NAME",
    "STYLE_SHEET",
    "apply_style",
    "heading",
    "page_layout",
    "panel",
    "style_detector_view",
    "style_heading",
    "style_value_controls",
]
