"""Dialog that writes the three workflow documents into a directory."""

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


_FILENAMES = ("instrument.yaml", "batch.yaml", "sample_info.yaml")


class SaveConfigDialog(QDialog):
    """Choose the directory and confirm replacing existing files.

    The dialog warns that YAML comments are not preserved, because the
    documents are rebuilt from the in-memory validated configuration.
    """

    def __init__(
            self,
            initial_directory: Optional[Path] = None,
            parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("保存配置")
        self.setMinimumWidth(560)
        self._overwrite = False

        start = Path.cwd() if initial_directory is None else initial_directory
        self.directory = QLineEdit(str(start), self)
        browse = QPushButton("浏览…", self)
        browse.clicked.connect(self._choose_directory)

        self.overwrite = QCheckBox("覆盖同名文件", self)
        names = "、".join(_FILENAMES)
        hint = QLabel(
            f"将写入以下文件：{names}。\n"
            "配置从当前界面内容重建，原 YAML 里的注释不会保留。",
            self,
        )
        hint.setWordWrap(True)
        hint.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        directory_row = QHBoxLayout()
        directory_row.addWidget(QLabel("目标目录", self))
        directory_row.addWidget(self.directory, 1)
        directory_row.addWidget(browse)

        layout = QVBoxLayout(self)
        layout.addLayout(directory_row)
        layout.addWidget(self.overwrite)
        layout.addWidget(hint)
        layout.addWidget(buttons)

    @property
    def replace_existing(self) -> bool:
        """Whether the user agreed to replace existing files."""

        return self._overwrite

    def target_directory(self) -> Path:
        return Path(self.directory.text().strip().strip('"'))

    def _choose_directory(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "选择配置保存目录",
            self.directory.text() or str(Path.cwd()),
        )
        if chosen:
            self.directory.setText(chosen)

    def _accept(self) -> None:
        text = self.directory.text().strip()
        if not text:
            QMessageBox.warning(self, "保存配置", "请填写目标目录。")
            return
        target = self.target_directory()
        self._overwrite = self.overwrite.isChecked()
        existing = [
            name for name in _FILENAMES if (target / name).exists()
        ]
        if existing and not self._overwrite:
            names = "、".join(existing)
            answer = QMessageBox.question(
                self,
                "保存配置",
                f"目标目录已存在：{names}。是否覆盖？",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self._overwrite = True
        self.accept()


__all__ = [
    "SaveConfigDialog",
]
