"""Unit tests for the versioned I(q) ASCII writer."""

import json

import numpy as np
import pytest

from sans_reduction.io import (
    IQ_ASCII_FORMAT_VERSION,
    write_iq_curve,
)
from sans_reduction.models import IqCurve


def make_curve(**overrides):
    """Return a small valid curve with traceable metadata."""

    values = {
        "source_scan_id": "sample_001",
        "q": np.array([0.01, 0.02, 0.03]),
        "intensity": np.array([12.5, -0.25, 1.0 / 3.0]),
        "uncertainty": np.array([0.5, 0.125, 0.01]),
        "n_pixels": np.array([4, 8, 12]),
        "q_unit": "1/angstrom",
        "intensity_unit": "counts_per_hour",
        "metadata": {
            "geometry": {"beam_center_source": "geometric_center"},
            "sample": "银样品",
        },
    }
    values.update(overrides)
    return IqCurve(**values)


def _header_value(path, field_name):
    """Return one named value from the comment header."""

    prefix = f"# {field_name}: "
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            return line[len(prefix):]
    raise AssertionError(f"Missing header field: {field_name}")


def test_write_iq_curve_preserves_header_and_numeric_columns(tmp_path):
    curve = make_curve()
    output_path = tmp_path / "sample.iq"

    write_iq_curve(curve, output_path)

    assert output_path.exists()
    assert _header_value(output_path, "format") == (
        "carr-sans-reduction-iq-ascii"
    )
    assert int(_header_value(output_path, "format_version")) == (
        IQ_ASCII_FORMAT_VERSION
    )
    assert json.loads(_header_value(output_path, "source_scan_id")) == (
        curve.source_scan_id
    )
    assert json.loads(_header_value(output_path, "q_unit")) == curve.q_unit
    assert json.loads(_header_value(output_path, "intensity_unit")) == (
        curve.intensity_unit
    )
    assert int(_header_value(output_path, "point_count")) == len(curve)

    values = np.loadtxt(
        output_path,
        delimiter="\t",
        comments="#",
        encoding="utf-8",
    )
    np.testing.assert_array_equal(values[:, 0], curve.q)
    np.testing.assert_array_equal(values[:, 1], curve.intensity)
    np.testing.assert_array_equal(values[:, 2], curve.uncertainty)
    np.testing.assert_array_equal(values[:, 3], curve.n_pixels)


def test_metadata_is_strict_json_and_preserves_unicode(tmp_path):
    curve = make_curve()
    output_path = tmp_path / "sample.dat"

    write_iq_curve(curve, output_path)

    metadata = json.loads(_header_value(output_path, "metadata_json"))
    assert metadata == dict(curve.metadata)
    assert "银样品" in output_path.read_text(encoding="utf-8")


def test_writer_creates_missing_parent_directories(tmp_path):
    output_path = tmp_path / "nested" / "result" / "sample.txt"

    write_iq_curve(make_curve(), output_path)

    assert output_path.is_file()


def test_writer_refuses_to_overwrite_by_default(tmp_path):
    output_path = tmp_path / "sample.iq"
    write_iq_curve(make_curve(), output_path)
    original_text = output_path.read_text(encoding="utf-8")

    with pytest.raises(FileExistsError, match="overwrite=True"):
        write_iq_curve(
            make_curve(source_scan_id="replacement"),
            output_path,
        )

    assert output_path.read_text(encoding="utf-8") == original_text


def test_writer_overwrites_only_when_explicitly_enabled(tmp_path):
    output_path = tmp_path / "sample.iq"
    write_iq_curve(make_curve(), output_path)

    write_iq_curve(
        make_curve(source_scan_id="replacement"),
        output_path,
        overwrite=True,
    )

    assert json.loads(
        _header_value(output_path, "source_scan_id")
    ) == "replacement"


def test_writer_rejects_directory_output_path(tmp_path):
    with pytest.raises(ValueError, match="directory"):
        write_iq_curve(make_curve(), tmp_path)


@pytest.mark.parametrize("output_path", [123, None])
def test_writer_rejects_invalid_output_path(output_path):
    with pytest.raises(TypeError, match="output_path"):
        write_iq_curve(make_curve(), output_path)


def test_writer_requires_iq_curve(tmp_path):
    with pytest.raises(TypeError, match="IqCurve"):
        write_iq_curve(object(), tmp_path / "sample.iq")


def test_overwrite_must_be_boolean(tmp_path):
    with pytest.raises(TypeError, match="overwrite"):
        write_iq_curve(
            make_curve(),
            tmp_path / "sample.iq",
            overwrite=1,
        )


@pytest.mark.parametrize(
    ("metadata", "error_type", "message"),
    [
        ({"bad": object()}, TypeError, "JSON-serializable"),
        ({"bad": float("nan")}, ValueError, "non-finite"),
    ],
)
def test_invalid_metadata_is_rejected_before_file_creation(
        tmp_path, metadata, error_type, message
):
    output_path = tmp_path / "missing" / "sample.iq"

    with pytest.raises(error_type, match=message):
        write_iq_curve(
            make_curve(metadata=metadata),
            output_path,
        )

    assert not output_path.exists()
    assert not output_path.parent.exists()
