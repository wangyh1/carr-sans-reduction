"""Dialog that edits the scan-file group of one measurement role."""

from pathlib import Path
from typing import Iterable, Optional

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sans_reduction.models.workflow import ScanReference


class ScanReferenceDialog(QDialog):
    """Edit an ordered list of scan numbers or file paths."""

    def __init__(
            self,
            title: str,
            references: Iterable[ScanReference] = (),
            *,
            base_directory: Optional[Path] = None,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 320)
        self._base_directory = base_directory
        self._list = QListWidget(self)
        for reference in references:
            self._list.addItem(str(reference))
        self._add_files = QPushButton("添加文件…", self)
        self._add_number = QPushButton("添加扫描号…", self)
        self._remove = QPushButton("移除所选", self)
        self._add_files.clicked.connect(self._choose_files)
        self._add_number.clicked.connect(self._add_scan_number)
        self._remove.clicked.connect(self._remove_selected)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        hint = QLabel(
            "扫描号是整数（按 <编号>.txt 解析）；文件路径相对样品信息 "
            "YAML 所在目录。多个扫描会按列表顺序合并。",
            self,
        )
        hint.setWordWrap(True)

        button_row = QHBoxLayout()
        button_row.addWidget(self._add_files)
        button_row.addWidget(self._add_number)
        button_row.addWidget(self._remove)
        button_row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self._list, 1)
        layout.addLayout(button_row)
        layout.addWidget(buttons)

    def references(self) -> tuple[ScanReference, ...]:
        """Return the edited references in list order."""

        result: list[ScanReference] = []
        for row in range(self._list.count()):
            text = self._list.item(row).text().strip()
            if not text:
                continue
            result.append(int(text) if text.isdigit() else text)
        return tuple(result)

    def _choose_files(self) -> None:
        start = (
            str(self._base_directory)
            if self._base_directory is not None
            else str(Path.cwd())
        )
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "选择扫描文件",
            start,
            "ASCII 扫描 (*.txt);;所有文件 (*)",
        )
        for path in paths:
            self._list.addItem(self._as_reference(path))

    def _as_reference(self, path: str) -> str:
        if self._base_directory is None:
            return path
        try:
            return Path(path).relative_to(
                self._base_directory
            ).as_posix()
        except ValueError:
            return path

    def _add_scan_number(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        value, accepted = QInputDialog.getInt(
            self, "扫描号", "整数扫描号：", 0, 0, 10_000_000, 1,
        )
        if accepted:
            self._list.addItem(str(value))

    def _remove_selected(self) -> None:
        for item in self._list.selectedItems():
            self._list.takeItem(self._list.row(item))


__all__ = [
    "ScanReferenceDialog",
]
