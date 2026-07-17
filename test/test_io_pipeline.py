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

    assert data["parameters"]["Sample"] == "Silver"

    matrix = np.array(data["detector_data"])
    assert matrix.shape == (3, 3)
