"""In-memory workflow configuration shared by every page."""

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional, Union

from PySide6.QtCore import QObject, Signal

from sans_reduction.io import (
    load_workflow_context,
    read_batch_config,
    read_instrument_config,
    read_sample_info,
)
from sans_reduction.io.workflow_config_writer import (
    write_batch_config,
    write_instrument_config,
    write_sample_info,
)
from sans_reduction.models.workflow import (
    BatchConfig,
    InstrumentConfig,
    MeasurementInfo,
    SampleInfo,
)


@dataclass(frozen=True)
class SavedConfiguration:
    """Paths of the three documents written by ``save_to_directory``."""

    instrument_config: Path
    batch_config: Path
    sample_info: Path

    @property
    def directory(self) -> Path:
        return self.sample_info.parent


class ConfigStore(QObject):
    """Hold the three frozen workflow documents and broadcast changes.

    Every edit produces a new immutable dataclass instance, so pages can treat
    the values they receive as stable snapshots.
    """

    instrument_changed = Signal(object)
    batch_changed = Signal(object)
    sample_info_changed = Signal(object)
    measurement_changed = Signal(int, object)
    measurements_replaced = Signal()
    loaded = Signal()
    load_failed = Signal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._instrument: Optional[InstrumentConfig] = None
        self._batch: Optional[BatchConfig] = None
        self._sample_info: Optional[SampleInfo] = None
        self._recipe = None

    # -- access ---------------------------------------------------------

    @property
    def instrument(self) -> Optional[InstrumentConfig]:
        return self._instrument

    @property
    def batch(self) -> Optional[BatchConfig]:
        return self._batch

    @property
    def sample_info(self) -> Optional[SampleInfo]:
        return self._sample_info

    @property
    def recipe(self):
        """Return the compiled workflow context of the last load."""

        return self._recipe

    @property
    def is_loaded(self) -> bool:
        return self._recipe is not None

    @property
    def measurements(self) -> tuple[MeasurementInfo, ...]:
        if self._sample_info is None:
            return ()
        return self._sample_info.measurements

    # -- loading --------------------------------------------------------

    def load(
            self,
            instrument_path: Union[str, Path],
            batch_path: Union[str, Path],
            sample_info_path: Union[str, Path],
    ) -> None:
        """Load and cross-check the three YAML documents."""

        try:
            recipe = load_workflow_context(
                instrument_path,
                batch_path,
                sample_info_path,
            )
        except Exception as error:  # noqa: BLE001 - reported to the pages
            self._recipe = None
            self.load_failed.emit(str(error))
            return
        self._recipe = recipe
        self._instrument = recipe.instrument
        self._batch = recipe.batch
        self._sample_info = recipe.sample_info
        self.instrument_changed.emit(self._instrument)
        self.batch_changed.emit(self._batch)
        self.sample_info_changed.emit(self._sample_info)
        self.measurements_replaced.emit()
        self.loaded.emit()

    # -- editing --------------------------------------------------------

    def update_batch(self, **changes) -> None:
        """Replace batch fields and rebuild the compiled workflow."""

        if self._batch is None:
            return
        updated = replace(self._batch, **changes)
        self._batch = updated
        if self._recipe is not None:
            self._recipe = replace(self._recipe, batch=updated)
        self.batch_changed.emit(updated)

    def update_measurement(
            self,
            index: int,
            measurement: MeasurementInfo,
    ) -> None:
        """Replace one measurement and rebuild the compiled workflow."""

        if self._sample_info is None:
            return
        measurements = list(self._sample_info.measurements)
        measurements[index] = measurement
        self._set_measurements(tuple(measurements))
        self.measurement_changed.emit(index, measurement)

    def replace_measurements(
            self,
            measurements: tuple[MeasurementInfo, ...],
    ) -> None:
        """Replace the full measurement list."""

        self._set_measurements(tuple(measurements))
        self.measurements_replaced.emit()

    def set_conditions(self, conditions) -> None:
        """Replace the shared experimental conditions."""

        if self._sample_info is None:
            return
        updated = replace(
            self._sample_info,
            experimental_conditions=conditions,
        )
        self._sample_info = updated
        if self._recipe is not None:
            self._recipe = replace(
                self._recipe,
                sample_info=updated,
            )
        self.sample_info_changed.emit(updated)

    # -- persistence ----------------------------------------------------

    def save_to_directory(
            self,
            directory: Union[str, Path],
            *,
            overwrite: bool = False,
    ) -> "SavedConfiguration":
        """Write the three documents into ``directory`` and keep editing them.

        Relative scan references of the loaded sample information are resolved
        against the directory of the document they came from, so the saved
        copies stay valid wherever they are written.  On success the store is
        rebound to the new files.
        """

        if self._recipe is None:
            raise ValueError("没有可保存的配置：请先加载三份 YAML。")
        if self._instrument is None or self._batch is None:
            raise ValueError("没有可保存的配置：请先加载三份 YAML。")
        if self._sample_info is None:
            raise ValueError("没有可保存的配置：请先加载三份 YAML。")

        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        instrument_path = target / "instrument.yaml"
        batch_path = target / "batch.yaml"
        sample_info_path = target / "sample_info.yaml"
        source_directory = self._recipe.sample_info_path.resolve().parent

        written = []
        written.append(write_instrument_config(
            self._instrument, instrument_path, overwrite=overwrite,
        ))
        written.append(write_batch_config(
            self._batch, batch_path, overwrite=overwrite,
        ))
        written.append(write_sample_info(
            self._sample_info,
            sample_info_path,
            overwrite=overwrite,
            base_directory=target,
            scan_base_directory=source_directory,
        ))

        self._recipe = replace(
            self._recipe,
            instrument_config_path=instrument_path,
            batch_config_path=batch_path,
            sample_info_path=sample_info_path,
        )
        return SavedConfiguration(
            instrument_config=instrument_path,
            batch_config=batch_path,
            sample_info=sample_info_path,
        )

    def _set_measurements(
            self,
            measurements: tuple[MeasurementInfo, ...],
    ) -> None:
        if self._sample_info is None:
            return
        updated = replace(self._sample_info, measurements=measurements)
        self._sample_info = updated
        if self._recipe is not None:
            self._recipe = replace(
                self._recipe,
                sample_info=updated,
            )
        self.sample_info_changed.emit(updated)


__all__ = [
    "ConfigStore",
]
