"""Tests for writing the three workflow documents back to YAML."""

import os
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from sans_reduction.io import (
    read_batch_config,
    read_instrument_config,
    read_sample_info,
    resolve_scan_paths,
    write_batch_config,
    write_instrument_config,
    write_sample_info,
)
from sans_reduction.models.workflow import BatchConfig, SampleInfo


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
CONFIG_ROOT = REPOSITORY_ROOT / "config"
SAMPLE_TEMPLATE = CONFIG_ROOT / "sample_info_example.yaml"


@pytest.fixture()
def workdir(tmp_path):
    """A fresh writable directory for one test."""

    target = tmp_path / "written"
    target.mkdir()
    yield target


def _sample_info() -> SampleInfo:
    source = read_sample_info(SAMPLE_TEMPLATE)
    return replace(
        source,
        measurements=tuple(
            replace(
                measurement,
                air_direct_attenuator_transmission=1.0,
            )
            for measurement in source.measurements
        ),
    )


def _normalise(path: Path) -> Path:
    """Normalise ``..`` segments without requiring the file to exist."""

    return Path(os.path.normpath(str(path)))


def _resolved_roles(
        sample_info: SampleInfo,
        sample_info_path: Path,
) -> dict[str, tuple[Path, ...]]:
    """Return every role's resolved scan paths for one document.

    ``resolve_scan_paths`` joins without normalising, so the compared values
    are normalised to absolute form: the same file can be expressed through
    different relative routes.
    """

    measurement = sample_info.measurements[0]
    return {
        role: tuple(
            _normalise(path)
            for path in resolve_scan_paths(
                getattr(measurement, role),
                sample_info_path=sample_info_path,
            )
        )
        for role in (
            "sample_scattering",
            "empty_cell_scattering",
            "sample_direct",
            "empty_cell_direct",
            "air_direct",
        )
    }


def test_instrument_config_round_trips(workdir):
    original = read_instrument_config(CONFIG_ROOT / "carr-sans-30m.yaml")
    written = write_instrument_config(original, workdir / "instrument.yaml")
    assert read_instrument_config(written) == original


def test_batch_config_round_trips_with_auto_sentinel(workdir):
    original = read_batch_config(CONFIG_ROOT / "batch.yaml")
    assert original.q_min_inv_angstrom is None
    assert original.q_max_inv_angstrom is None
    written = write_batch_config(original, workdir / "batch.yaml")
    document = yaml.safe_load(written.read_text(encoding="utf-8"))
    assert document["q_min_inv_angstrom"] == "auto"
    assert document["q_max_inv_angstrom"] == "auto"
    assert "transmission" in document
    assert "absolute_calibration" in document
    assert read_batch_config(written) == original


def test_batch_config_keeps_explicit_q_bounds(workdir):
    original = replace(
        read_batch_config(CONFIG_ROOT / "batch.yaml"),
        q_min_inv_angstrom=0.01,
        q_max_inv_angstrom=0.4,
    )
    written = write_batch_config(original, workdir / "batch.yaml")
    document = yaml.safe_load(written.read_text(encoding="utf-8"))
    assert document["q_min_inv_angstrom"] == pytest.approx(0.01)
    assert document["q_max_inv_angstrom"] == pytest.approx(0.4)
    assert read_batch_config(written) == original


def test_sample_info_round_trips_in_place(workdir):
    original = _sample_info()
    written = write_sample_info(
        original,
        workdir / "sample_info.yaml",
        base_directory=workdir,
        scan_base_directory=CONFIG_ROOT,
    )
    reloaded = read_sample_info(written)
    assert _resolved_roles(reloaded, written) == _resolved_roles(
        original, SAMPLE_TEMPLATE,
    )
    assert (
        reloaded.measurements[0].sample_thickness_mm
        == original.measurements[0].sample_thickness_mm
    )
    assert (
        reloaded.measurements[0].air_direct_attenuator_transmission
        == original.measurements[0].air_direct_attenuator_transmission
    )


def test_sample_info_rebases_scan_paths_into_a_new_directory(workdir):
    """Saving deeper in the tree rewrites references and keeps them valid."""

    nested = workdir / "deep" / "config"
    nested.mkdir(parents=True)
    original = _sample_info()
    written = write_sample_info(
        original,
        nested / "sample_info.yaml",
        base_directory=nested,
        scan_base_directory=workdir,
    )
    document = yaml.safe_load(written.read_text(encoding="utf-8"))
    first = document["measurements"][0]["sample_scattering"][0]
    assert not Path(first).is_absolute()
    assert first.startswith("../../")
    assert "\\" not in first
    reloaded = read_sample_info(written)
    assert _resolved_roles(reloaded, written) == _resolved_roles(
        original, workdir / "sample_info.yaml",
    )


def test_sample_info_keeps_scan_numbers(workdir):
    original = _sample_info()
    measurements = list(original.measurements)
    measurements[0] = replace(
        measurements[0], sample_scattering=(12,),
    )
    with_numbers = replace(original, measurements=tuple(measurements))
    written = write_sample_info(
        with_numbers,
        workdir / "sample_info.yaml",
        base_directory=workdir,
        scan_base_directory=CONFIG_ROOT,
    )
    document = yaml.safe_load(written.read_text(encoding="utf-8"))
    assert document["measurements"][0]["sample_scattering"] == [12]
    reloaded = read_sample_info(written)
    assert reloaded.measurements[0].sample_scattering == (12,)
    assert reloaded.measurements[0].sample_name == (
        with_numbers.measurements[0].sample_name
    )
    for role in (
        "empty_cell_scattering",
        "sample_direct",
        "empty_cell_direct",
        "air_direct",
    ):
        assert tuple(
            _normalise(path)
            for path in resolve_scan_paths(
                getattr(reloaded.measurements[0], role),
                sample_info_path=written,
            )
        ) == tuple(
            _normalise(path)
            for path in resolve_scan_paths(
                getattr(with_numbers.measurements[0], role),
                sample_info_path=SAMPLE_TEMPLATE,
            )
        )


def test_writer_refuses_to_overwrite_by_default(workdir):
    original = read_batch_config(CONFIG_ROOT / "batch.yaml")
    target = workdir / "batch.yaml"
    write_batch_config(original, target)
    with pytest.raises(FileExistsError):
        write_batch_config(original, target)
    assert write_batch_config(original, target, overwrite=True) == target
