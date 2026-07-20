"""
Unit tests for ascii_reader module.
"""

import numpy as np
import pytest

from sans_reduction.io.ascii_reader import read_ascii_scan
from sans_reduction.models import Scan


def test_read_ascii_header_and_matrix(tmp_path):
    """
    Test normal ASCII file parsing.

    Verify:
    - header parameters
    - detector matrix
    """

    # ------------------------
    # create fake ASCII file
    # ------------------------

    input_file = (
            tmp_path /
            "sample.txt"
    )

    input_file.write_text(
    """
    # Sample = Silver
    # Thickness = 8mm
    # Exposure = 60s
    ################
    
    1,2,3
    4,5,6
    7,8,9
    """.strip(),
        encoding="utf-8"
    )

    scan = read_ascii_scan(input_file)

    assert scan.parameters["Sample"] == "Silver"

    assert scan.parameters["Thickness"] == "8mm"

    assert scan.end_time is None

    assert scan.motor_positions is None

    assert scan.count_time is None

    assert scan.monitor_counts is None

    assert isinstance(scan.detector_data, np.ndarray)

    assert scan.detector_data.shape == (3, 3)

    assert scan.detector_data[0, 0] == 1


def test_header_lines_start_with_hash(tmp_path):
    """
    Ensure header lines beginning with '#'
    are not treated as matrix separator.
    """

    input_file = (
            tmp_path /
            "header_hash.txt"
    )

    input_file.write_text(
    """
    # Parameter1 = value1
    # Parameter2 = value2
    ################
    1,2
    3,4
    """.strip(),
        encoding="utf-8"
    )

    scan = read_ascii_scan(input_file)

    assert scan.parameters["Parameter1"] == "value1"

    assert scan.detector_data.shape == (2, 2)


def test_missing_file():
    """
    Reader should raise error
    when input file does not exist.
    """

    missing_file = "not_exist.txt"

    try:
        read_ascii_scan(missing_file)
    except FileNotFoundError:
        assert True
    else:
        assert False


def test_promoted_parameters_and_beijing_end_time(tmp_path):
    """Promoted header values should be typed and removed from parameters."""

    input_file = tmp_path / "promoted.txt"
    input_file.write_text(
        """
        # date = 2026/5/14
        # time = 1:28:31
        # experiment = Test experiment
        # motor names = DTZ,DTX,Changer
        # motor positions = 499.994942,55.000000
        # count time = 28800.000
        # monitor counts = 7259931
        ################
        1,2
        3,4
        """.strip(),
        encoding="utf-8",
    )

    scan = read_ascii_scan(input_file)

    assert scan.end_time.isoformat() == "2026-05-14T01:28:31+08:00"
    assert scan.motor_positions == (500, 55)
    assert all(isinstance(position, int) for position in scan.motor_positions)
    assert scan.count_time == 28800
    assert isinstance(scan.count_time, int)
    assert scan.monitor_counts == 7259931
    assert scan.parameters == {
        "experiment": "Test experiment",
        "motor names": "DTZ,DTX,Changer",
    }


def test_count_time_within_tolerance_is_normalized(tmp_path):
    """Sub-microsecond formatting noise should normalize to whole seconds."""

    input_file = tmp_path / "count_time_tolerance.txt"
    input_file.write_text(
        "# count time = 60.0000005\n################\n1,2\n3,4",
        encoding="utf-8",
    )

    scan = read_ascii_scan(input_file)

    assert scan.count_time == 60
    assert isinstance(scan.count_time, int)


@pytest.mark.parametrize("present_key", ["date", "time"])
def test_incomplete_end_time_is_rejected(tmp_path, present_key):
    """Date and time must either both be present or both be absent."""

    value = "2026/5/14" if present_key == "date" else "1:28:31"
    input_file = tmp_path / f"only_{present_key}.txt"
    input_file.write_text(
        f"# {present_key} = {value}\n################\n1,2\n3,4",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="required"):
        read_ascii_scan(input_file)


@pytest.mark.parametrize(
    ("header_line", "error_text"),
    [
        ("# motor positions = 1.0,invalid", "motor positions"),
        ("# motor positions = 500", "exactly two"),
        ("# motor positions = 499.98,55.0", "within 0.01 mm"),
        ("# count time = inf", "count time"),
        ("# count time = 60.000002", "within 1e-06 s"),
        ("# monitor counts = 1.5", "monitor counts"),
    ],
)
def test_invalid_promoted_parameter_is_rejected(
        tmp_path, header_line, error_text
):
    """Malformed promoted values should not survive as raw strings."""

    input_file = tmp_path / "invalid_promoted.txt"
    input_file.write_text(
        f"{header_line}\n################\n1,2\n3,4",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=error_text):
        read_ascii_scan(input_file)


def test_invalid_end_time_is_rejected(tmp_path):
    """An invalid calendar date should be reported during parsing."""

    input_file = tmp_path / "invalid_end_time.txt"
    input_file.write_text(
        "# date = 2026/2/30\n# time = 1:28:31\n"
        "################\n1,2\n3,4",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="YYYY/M/D"):
        read_ascii_scan(input_file)


def test_add_parameter_rejects_promoted_keys():
    """Promoted values must not be reintroduced into parameters."""

    scan = Scan(scan_id="test", detector_data=np.ones((2, 2)))

    with pytest.raises(ValueError, match="reserved Scan field"):
        scan.add_parameter("Count Time", "60")


@pytest.mark.parametrize(
    ("field_name", "value", "error_text"),
    [
        ("motor_positions", (500,), "exactly two"),
        ("motor_positions", (500, 55, 0), "exactly two"),
        ("motor_positions", (500.0, 55), "integer millimetres"),
        ("count_time", 60.0, "integer number of seconds"),
    ],
)
def test_scan_requires_integer_motor_positions_and_count_time(
        field_name, value, error_text
):
    """Directly constructed Scan objects must follow the integer contract."""

    scan = Scan(
        scan_id="test",
        detector_data=np.ones((2, 2)),
        **{field_name: value},
    )

    with pytest.raises(ValueError, match=error_text):
        scan.validate()
