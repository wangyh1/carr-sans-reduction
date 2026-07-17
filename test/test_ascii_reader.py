"""
Unit tests for ascii_reader module.
"""

import numpy as np

from sans_reduction.io.ascii_reader import read_ascii_scan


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
