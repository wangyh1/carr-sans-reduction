"""Tests for the compact Origin-friendly user I(q) writer."""

import numpy as np
import pytest

from sans_reduction.io import write_iq_curve
from sans_reduction.models import Scan
from sans_reduction.reduction import (
    ReductionConfig,
    ReductionInputs,
    reduce_scan,
)


def make_result(*, scan_id="sample_001"):
    scan = Scan(
        scan_id=scan_id,
        motor_positions=(500, 0),
        count_time=1_800,
        monitor_counts=500_000,
        detector_data=np.full((4, 4), 10, dtype=np.int64),
    )
    config = ReductionConfig(
        wavelength_angstrom=5.0,
        detector_distance_mm=1_500.0,
        beam_center_x_pixel=1.5,
        beam_center_y_pixel=1.5,
        q_bin_count=2,
        q_binning="linear",
        normalization_mode="time",
    )
    return reduce_scan(ReductionInputs(scan), config)


def test_write_iq_curve_uses_three_plain_header_lines(tmp_path):
    result = make_result()
    output_path = tmp_path / "sample_001.dat"

    write_iq_curve(result, output_path)

    lines = output_path.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("sample_001 I(Q), reduction completed at ")
    assert ": " not in lines[0].split(",", 1)[0]
    assert lines[1] == "Q\tI(Q)\tSigma I(Q)"
    assert lines[2] == (
        "1/angstrom\tcounts_per_hour_per_sr\t"
        "counts_per_hour_per_sr"
    )
    assert not any(line.startswith("#") for line in lines[:3])
    assert "columns:" not in lines[1]

    values = np.loadtxt(
        output_path,
        delimiter="\t",
        skiprows=3,
        encoding="utf-8",
    )
    assert values.shape == (2, 3)
    np.testing.assert_allclose(values[:, 0], result.iq_curve.q)
    np.testing.assert_allclose(values[:, 1], result.iq_curve.intensity)
    np.testing.assert_allclose(values[:, 2], result.iq_curve.uncertainty)


def test_writer_creates_missing_parent_directories(tmp_path):
    output_path = tmp_path / "nested" / "result" / "sample.dat"
    write_iq_curve(make_result(), output_path)
    assert output_path.is_file()


def test_writer_refuses_to_overwrite_by_default(tmp_path):
    output_path = tmp_path / "sample.dat"
    write_iq_curve(make_result(), output_path)
    original_text = output_path.read_text(encoding="utf-8")

    with pytest.raises(FileExistsError, match="overwrite=True"):
        write_iq_curve(make_result(scan_id="replacement"), output_path)
    assert output_path.read_text(encoding="utf-8") == original_text


def test_writer_overwrites_only_when_explicitly_enabled(tmp_path):
    output_path = tmp_path / "sample.dat"
    write_iq_curve(make_result(), output_path)
    write_iq_curve(
        make_result(scan_id="replacement"),
        output_path,
        overwrite=True,
    )
    assert output_path.read_text(encoding="utf-8").startswith(
        "replacement I(Q),"
    )


def test_writer_requires_dat_suffix(tmp_path):
    with pytest.raises(ValueError, match=".dat"):
        write_iq_curve(make_result(), tmp_path / "sample.txt")


def test_writer_rejects_directory_output_path(tmp_path):
    directory = tmp_path / "directory.dat"
    directory.mkdir()
    with pytest.raises(ValueError, match="directory"):
        write_iq_curve(make_result(), directory)


@pytest.mark.parametrize("output_path", [123, None])
def test_writer_rejects_invalid_output_path(output_path):
    with pytest.raises(TypeError, match="output_path"):
        write_iq_curve(make_result(), output_path)


def test_writer_requires_reduction_result(tmp_path):
    with pytest.raises(TypeError, match="ReductionResult"):
        write_iq_curve(object(), tmp_path / "sample.dat")


def test_overwrite_must_be_boolean(tmp_path):
    with pytest.raises(TypeError, match="overwrite"):
        write_iq_curve(
            make_result(),
            tmp_path / "sample.dat",
            overwrite=1,
        )
