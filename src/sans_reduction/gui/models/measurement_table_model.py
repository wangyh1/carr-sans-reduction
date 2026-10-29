"""Table model over the sample-information measurements."""

from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal

from sans_reduction.models.workflow import MeasurementInfo, ScanReference


SCAN_ROLES = (
    "sample_scattering",
    "empty_cell_scattering",
    "sample_direct",
    "empty_cell_direct",
    "air_direct",
)

_ROLE_LABELS = {
    "sample_scattering": "样品散射",
    "empty_cell_scattering": "空 Cell 散射",
    "sample_direct": "样品直射束",
    "empty_cell_direct": "空 Cell 直射束",
    "air_direct": "空气直射束",
}

_COLUMNS = (
    ("sample_name", "样品"),
    ("sample_thickness_mm", "厚度 / mm"),
    *[(role, _ROLE_LABELS[role]) for role in SCAN_ROLES],
    ("air_direct_attenuator_transmission", "衰减片透过率"),
)


class MeasurementTableModel(QAbstractTableModel):
    """Expose ``MeasurementInfo`` rows as an editable table.

    Edits produce new frozen instances; the model never mutates the objects
    handed to it.
    """

    measurement_edited = Signal(int, object)
    edit_rejected = Signal(str)

    def __init__(
            self,
            parent: Optional[Any] = None,
            *,
            base_directory: Optional[Path] = None,
    ) -> None:
        super().__init__(parent)
        self._measurements: tuple[MeasurementInfo, ...] = ()
        self._base_directory = base_directory

    # -- Qt model interface ---------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._measurements)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return _COLUMNS[section][1]
        return section + 1

    def flags(self, index: QModelIndex):
        base = super().flags(index)
        if not index.isValid():
            return base
        return base | Qt.ItemFlag.ItemIsEditable

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        measurement = self._measurements[index.row()]
        field = _COLUMNS[index.column()][0]
        if role in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.EditRole,
        ):
            return self._format(measurement, field)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip(measurement, field)
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):  # noqa: N802
        if not index.isValid() or role != Qt.ItemDataRole.EditRole:
            return False
        measurement = self._measurements[index.row()]
        field = _COLUMNS[index.column()][0]
        try:
            updated = self._apply_edit(measurement, field, value)
        except (TypeError, ValueError) as error:
            self.edit_rejected.emit(str(error))
            return False
        measurements = list(self._measurements)
        measurements[index.row()] = updated
        self._measurements = tuple(measurements)
        self.dataChanged.emit(
            index,
            index,
            [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole],
        )
        self.measurement_edited.emit(index.row(), updated)
        return True

    # -- population -----------------------------------------------------

    def set_measurements(
            self,
            measurements: tuple[MeasurementInfo, ...],
            *,
            base_directory: Optional[Path] = None,
    ) -> None:
        """Replace every row, optionally changing the relative-path base."""

        self.beginResetModel()
        self._measurements = tuple(measurements)
        self._base_directory = base_directory
        self.endResetModel()

    def measurements(self) -> tuple[MeasurementInfo, ...]:
        return self._measurements

    def scan_references(
            self,
            row: int,
            role: str,
    ) -> tuple[ScanReference, ...]:
        return tuple(getattr(self._measurements[row], role))

    def set_scan_references(
            self,
            row: int,
            role: str,
            references: tuple[ScanReference, ...],
    ) -> bool:
        """Replace one scan-role list for one measurement."""

        measurement = self._measurements[row]
        try:
            updated = replace(measurement, **{role: references})
        except (TypeError, ValueError) as error:
            self.edit_rejected.emit(str(error))
            return False
        measurements = list(self._measurements)
        measurements[row] = updated
        self._measurements = tuple(measurements)
        column = self._column_of(role)
        left = self.index(row, column)
        right = self.index(row, column)
        self.dataChanged.emit(left, right)
        self.measurement_edited.emit(row, updated)
        return True

    def add_measurement(self, measurement: MeasurementInfo) -> None:
        """Append one row."""

        row = len(self._measurements)
        self.beginInsertRows(QModelIndex(), row, row)
        self._measurements = (*self._measurements, measurement)
        self.endInsertRows()

    def remove_measurement(self, row: int) -> None:
        """Remove one row."""

        self.beginRemoveRows(QModelIndex(), row, row)
        measurements = list(self._measurements)
        del measurements[row]
        self._measurements = tuple(measurements)
        self.endRemoveRows()

    # -- formatting -----------------------------------------------------

    def _format(self, measurement: MeasurementInfo, field: str) -> Any:
        if field == "sample_name":
            return measurement.sample_name
        if field == "sample_thickness_mm":
            return measurement.sample_thickness_mm
        if field == "air_direct_attenuator_transmission":
            value = measurement.air_direct_attenuator_transmission
            return "" if value is None else value
        references = getattr(measurement, field)
        return _join_references(references)

    def _tooltip(self, measurement: MeasurementInfo, field: str) -> str:
        if field not in SCAN_ROLES:
            return ""
        references = getattr(measurement, field)
        lines = []
        for reference in references:
            resolved = self._resolve(reference)
            exists = "" if resolved is None else (
                "（存在）" if resolved.exists() else "（缺失）"
            )
            lines.append(f"{reference}\n{resolved}{exists}")
        return "\n\n".join(lines)

    def _resolve(self, reference: ScanReference) -> Optional[Path]:
        if self._base_directory is None:
            return None
        text = f"{reference}.txt" if isinstance(reference, int) else reference
        path = Path(text)
        return path if path.is_absolute() else self._base_directory / path

    def _apply_edit(
            self,
            measurement: MeasurementInfo,
            field: str,
            value: Any,
    ) -> MeasurementInfo:
        if field == "sample_name":
            return replace(measurement, sample_name=str(value).strip())
        if field == "sample_thickness_mm":
            return replace(
                measurement,
                sample_thickness_mm=_as_float(value, "样品厚度"),
            )
        if field == "air_direct_attenuator_transmission":
            text = str(value).strip()
            if not text:
                return replace(
                    measurement,
                    air_direct_attenuator_transmission=None,
                )
            return replace(
                measurement,
                air_direct_attenuator_transmission=_as_float(
                    text, "衰减片透过率",
                ),
            )
        raise ValueError("该列由扫描对话框编辑。")

    def _column_of(self, role: str) -> int:
        for index, (field, _) in enumerate(_COLUMNS):
            if field == role:
                return index
        raise KeyError(role)


def _as_float(value: Any, label: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label}必须是数字，收到 {value!r}。") from error


def _join_references(references: tuple[ScanReference, ...]) -> str:
    if not references:
        return ""
    if len(references) == 1:
        return str(references[0])
    return f"{references[0]} （共 {len(references)} 个）"


__all__ = [
    "MeasurementTableModel",
    "SCAN_ROLES",
]
