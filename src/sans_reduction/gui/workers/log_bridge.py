"""Logging handler that forwards records to the Qt event loop."""

import logging

from PySide6.QtCore import QObject, Signal


class QtLogHandler(logging.Handler, QObject):
    """Emit one signal per log record so the GUI thread can render it.

    ``emit`` runs in whichever thread produced the record; Qt queues the
    signal delivery to the receiver's thread, so appending to a widget from
    the connected slot is safe.
    """

    message = Signal(str, int)

    def __init__(self) -> None:
        QObject.__init__(self)
        logging.Handler.__init__(self)
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.message.emit(self.format(record), record.levelno)
        except Exception:  # noqa: BLE001 - logging must never raise
            self.handleError(record)


__all__ = [
    "QtLogHandler",
]
