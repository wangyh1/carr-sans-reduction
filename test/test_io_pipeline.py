"""
Integration test for ASCII reader and JSON writer.
"""

import json

import numpy as np

from sans_reduction.io import (
    read_ascii_scan,
    write_scan_json,
)


def test_ascii_to_json_pipeline(tmp_path):
    """
    Test complete data conversion pipeline.
    """

    # -------------------------
    # 1. prepare test input
    # -------------------------

    input_file = tmp_path / "sample_scan.txt"

    input_file.write_text(
    """
    # date = 2026/5/14
    # time = 1:28:31
    # motor positions = 499.994942,55.000000
    # count time = 60.000
    # monitor counts = 7259931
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

    # -------------------------
    # 2. ASCII -> Scan
    # -------------------------

    scan = read_ascii_scan(input_file)

    assert scan.scan_id == "sample_scan"

    assert scan.end_time.isoformat() == "2026-05-14T01:28:31+08:00"

    assert scan.motor_positions == (500, 55)

    assert scan.count_time == 60

    assert scan.monitor_counts == 7259931

    assert scan.parameters["Sample"] == "Silver"

    assert scan.detector_data.shape == (3, 3)

    # -------------------------
    # 3. Scan -> JSON
    # -------------------------

    output_file = tmp_path / "sample_scan.json"
    write_scan_json(scan, output_file)

    assert output_file.exists()

    # -------------------------
    # 4. validate JSON
    # -------------------------

    with open(output_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["scan_id"] == "sample_scan"

    assert data["end_time"] == "2026-05-14T01:28:31+08:00"

    assert data["motor_positions"] == [500, 55]
    assert all(isinstance(position, int) for position in data["motor_positions"])

    assert data["count_time"] == 60
    assert isinstance(data["count_time"], int)

    assert data["monitor_counts"] == 7259931

    assert data["parameters"]["Sample"] == "Silver"

    assert "date" not in data["parameters"]

    assert "time" not in data["parameters"]

    matrix = np.array(data["detector_data"])
    assert matrix.shape == (3, 3)
