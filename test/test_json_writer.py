"""
Unit tests for json_writer module.
"""

import json

import numpy as np

from sans_reduction.io.json_writer import write_scan_json

from sans_reduction.models.scan import Scan


def create_test_scan():
    """
    Create minimal Scan object
    for testing.
    """

    return Scan(
        scan_id="test_scan",
        source_file="sample.txt",
        parameters={
            "Sample": "Silver",
            "Thickness": "8mm"
        },
        detector_data=np.array(
            [
                [1, 2],
                [3, 4]
            ]
        )
    )


def test_write_scan_json(tmp_path):
    """
    Test Scan -> JSON conversion.
    """

    scan = create_test_scan()

    output_file = (tmp_path / "output.json")

    write_scan_json(scan, output_file)

    assert output_file.exists()

    with open(output_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["scan_id"] == "test_scan"

    assert data["parameters"]["Sample"] == "Silver"

    matrix = np.array(data["detector_data"])

    assert matrix.shape == (2, 2)

    assert matrix[1, 1] == 4


def test_writer_creates_directory(tmp_path):
    """
    Writer should create missing
    output directory.
    """

    scan = create_test_scan()

    output_file = (tmp_path / "new_folder" / "scan.json")

    write_scan_json(scan, output_file)

    assert output_file.exists()


def test_writer_handles_empty_matrix(tmp_path):
    """
    Test Scan without detector data.
    """

    scan = create_test_scan()

    scan.detector_data = None

    output_file = (tmp_path / "empty.json")

    write_scan_json(scan, output_file)

    with open(output_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert data["detector_data"] is None
