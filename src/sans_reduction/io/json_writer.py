"""
Writer module for exporting Scan objects.

The module converts internal Scan objects
into JSON files.
"""

import json
from pathlib import Path
from typing import Union

from sans_reduction.models import Scan


def write_scan_json(scan: Scan, output_path: Union[str, Path]) -> None:
    """
    Write Scan object into a JSON file.

    Parameters
    ----------
    scan:
        Scan object to export.

    output_path:
        Destination JSON file.
    """

    path = Path(output_path)

    # Ensure output directory exists
    path.parent.mkdir(parents=True,exist_ok=True)

    data = _scan_to_dict(scan)

    with path.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False)


def _scan_to_dict(scan: Scan) -> dict:
    """
    Convert Scan object into
    JSON serializable dictionary.
    """

    detector_data = None
    if scan.detector_data is not None:
        detector_data = scan.detector_data.tolist()

    return {
        "scan_id":
            scan.scan_id,
        "source_file":
            scan.source_file,
        "end_time":
            scan.end_time.isoformat() if scan.end_time is not None else None,
        "motor_positions":
            scan.motor_positions,
        "count_time":
            scan.count_time,
        "monitor_counts":
            scan.monitor_counts,
        "parameters":
            scan.parameters,
        "detector_data":
            detector_data,
        "processing_info":
            scan.processing_info
    }
