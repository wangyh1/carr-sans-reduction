"""Integration tests for three-level YAML diagnostic commands."""

import math

import numpy as np
import pytest
import yaml

from sans_reduction.cli import build_parser, main


def write_scan(
        path,
        detector_data,
        *,
        position=500,
        count_time=3600,
        monitor_counts=1_000_000,
):
    matrix_lines = [
        ",".join(str(value) for value in row)
        for row in detector_data
    ]
    path.write_text(
        "\n".join([
            f"# motor positions = {position},0",
            f"# count time = {count_time}",
            f"# monitor counts = {monitor_counts}",
            "################",
            *matrix_lines,
        ]),
        encoding="utf-8",
    )
    return path


def make_beam_center_scan(tmp_path):
    detector_shape = (96, 96)
    expected_center = (44.2, 50.6)
    y_pixel, x_pixel = np.indices(detector_shape)
    radius_mm = np.hypot(
        (x_pixel - expected_center[0]) * 5.0,
        (y_pixel - expected_center[1]) * 5.0,
    )
    expected_counts = (
        60.0
        + 220.0
        * np.exp(-0.5 * ((radius_mm - 105.0) / 9.0) ** 2)
    )
    detector_data = np.random.default_rng(19).poisson(expected_counts)
    detector_data[radius_mm < 35.0] = 2
    path = write_scan(tmp_path / "silver.txt", detector_data)
    return path, expected_center


def make_distance_scan(tmp_path):
    detector_shape = (96, 96)
    center = (44.2, 50.6)
    wavelength_angstrom = 5.0
    expected_offset_mm = 1000.0
    motor_position_mm = 300
    scattering_angle = 2.0 * math.asin(
        wavelength_angstrom / (2.0 * 58.38)
    )
    y_pixel, x_pixel = np.indices(detector_shape)
    radius_map_mm = np.hypot(
        (x_pixel - center[0]) * 5.0,
        (y_pixel - center[1]) * 5.0,
    )
    ring_radius_mm = (
        motor_position_mm + expected_offset_mm
    ) * math.tan(scattering_angle)
    expected_counts = (
        60.0
        + 320.0
        * np.exp(-0.5 * ((radius_map_mm - ring_radius_mm) / 7.5) ** 2)
    )
    path = write_scan(
        tmp_path / "silver_300.txt",
        np.random.default_rng(30).poisson(expected_counts),
        position=motor_position_mm,
    )
    return path, center, wavelength_angstrom, expected_offset_mm


def write_workflow(
        tmp_path,
        *,
        sample_scattering,
        detector_shape,
        detector_position,
        beam_center,
        wavelength_angstrom,
        calibration_position=None,
        empty_cell_scattering=None,
        sample_direct=None,
        empty_cell_direct=None,
        air_direct=None,
        subtract_empty_cell=False,
        normalization_mode="none",
        mask_top_left=False,
        transmission_settings=None,
):
    if calibration_position is None:
        calibration_position = detector_position
    regions = []
    if mask_top_left:
        regions.append({
            "name": "top-left",
            "type": "rectangle",
            "x_range": [0, 0],
            "y_range": [0, 0],
        })
    instrument_path = tmp_path / "instrument.yaml"
    instrument_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "instrument_id": "carr-sans-30m",
                "detector": {
                    "shape": list(detector_shape),
                    "pixel_size_mm": [5.0, 5.0],
                    "detector_distance_offset_mm": 1000.0,
                    "mask": {"regions": regions},
                },
                "position_calibrations": [{
                    "detector_motor_position_mm": calibration_position,
                    "beam_center_pixel": list(beam_center),
                }],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    batch_values = {
        "schema_version": 2,
        "instrument_id": "carr-sans-30m",
        "normalization_mode": normalization_mode,
        "subtract_empty_cell": subtract_empty_cell,
        "absolute_calibration": {"enabled": False},
    }
    if transmission_settings is not None:
        batch_values["transmission"] = transmission_settings
    batch_path = tmp_path / "batch.yaml"
    batch_path.write_text(
        yaml.safe_dump(batch_values, sort_keys=False),
        encoding="utf-8",
    )

    def reference(path, fallback):
        return path.name if path is not None else fallback

    sample_info_path = tmp_path / "sample_info.yaml"
    sample_info_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "instrument_id": "carr-sans-30m",
                "experimental_conditions": {
                    "sample_aperture_diameter_mm": 8,
                    "wavelength_angstrom": wavelength_angstrom,
                },
                "measurements": [{
                    "sample_name": "Silver",
                    "sample_thickness_mm": 1,
                    "sample_scattering": [sample_scattering.name],
                    "empty_cell_scattering": [reference(
                        empty_cell_scattering,
                        "unused-empty-cell.txt",
                    )],
                    "sample_direct": [reference(
                        sample_direct,
                        "unused-sample-direct.txt",
                    )],
                    "empty_cell_direct": [reference(
                        empty_cell_direct,
                        "unused-empty-direct.txt",
                    )],
                    "air_direct": [reference(
                        air_direct,
                        "unused-air-direct.txt",
                    )],
                }],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return instrument_path, batch_path, sample_info_path


def workflow_arguments(command, paths, *, measurement_index=0):
    instrument_path, batch_path, sample_info_path = paths
    return [
        command,
        "--instrument-config",
        str(instrument_path),
        "--batch-config",
        str(batch_path),
        "--sample-info",
        str(sample_info_path),
        "--measurement-index",
        str(measurement_index),
    ]


@pytest.mark.parametrize(
    "command",
    ["calibrate-beam-center", "calibrate-detector-distance"],
)
def test_calibration_parsers_require_workflow_selection(command, tmp_path):
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([
            command,
            "--instrument-config",
            str(tmp_path / "instrument.yaml"),
            "--batch-config",
            str(tmp_path / "batch.yaml"),
            "--sample-info",
            str(tmp_path / "sample.yaml"),
        ])


def test_transmission_parser_requires_target(tmp_path):
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([
            "calculate-transmission",
            "--instrument-config",
            str(tmp_path / "instrument.yaml"),
            "--batch-config",
            str(tmp_path / "batch.yaml"),
            "--sample-info",
            str(tmp_path / "sample.yaml"),
            "--measurement-index",
            "0",
        ])


def test_beam_center_uses_selected_measurement_without_existing_center(
        tmp_path,
        capsys,
):
    sample_path, expected_center = make_beam_center_scan(tmp_path)
    empty_path = write_scan(
        tmp_path / "empty.txt",
        np.full((96, 96), 10),
    )
    paths = write_workflow(
        tmp_path,
        sample_scattering=sample_path,
        detector_shape=(96, 96),
        detector_position=500,
        beam_center=(1.0, 1.0),
        wavelength_angstrom=5.0,
        calibration_position=300,
        empty_cell_scattering=empty_path,
        subtract_empty_cell=True,
        mask_top_left=True,
    )

    exit_code = main(workflow_arguments("calibrate-beam-center", paths))

    captured = capsys.readouterr()
    assert exit_code == 0
    report = yaml.safe_load(captured.out)
    assert report["beam_center"]["x_pixel"] == pytest.approx(
        expected_center[0],
        abs=0.15,
    )
    assert report["beam_center"]["y_pixel"] == pytest.approx(
        expected_center[1],
        abs=0.15,
    )
    assert "detector_distance_mm" not in report
    assert report["processing"]["background_subtraction"]["applied"] is True
    assert report["processing"]["mask"]["masked_pixel_count"] == 1


def test_calibration_rejects_out_of_range_measurement_index(
        tmp_path,
        capsys,
):
    sample_path, _ = make_beam_center_scan(tmp_path)
    paths = write_workflow(
        tmp_path,
        sample_scattering=sample_path,
        detector_shape=(96, 96),
        detector_position=500,
        beam_center=(1.0, 1.0),
        wavelength_angstrom=5.0,
    )

    exit_code = main(workflow_arguments(
        "calibrate-beam-center",
        paths,
        measurement_index=1,
    ))

    assert exit_code == 1
    assert "measurement_index is out of range" in capsys.readouterr().err


def test_distance_uses_header_position_wavelength_and_instrument_center(
        tmp_path,
        capsys,
):
    sample_path, center, wavelength, expected_offset = (
        make_distance_scan(tmp_path)
    )
    paths = write_workflow(
        tmp_path,
        sample_scattering=sample_path,
        detector_shape=(96, 96),
        detector_position=300,
        beam_center=center,
        wavelength_angstrom=wavelength,
    )

    exit_code = main(workflow_arguments(
        "calibrate-detector-distance",
        paths,
    ))

    captured = capsys.readouterr()
    assert exit_code == 0
    report = yaml.safe_load(captured.out)
    assert report["calibration"]["detector_distance_offset_mm"] == (
        pytest.approx(expected_offset, abs=1.0)
    )
    assert report["source"]["scan_id"] == "Silver_8mm_5A_0.3m"
    assert report["beam_center"]["x_pixel"] == pytest.approx(center[0])
    assert report["reference"]["wavelength_angstrom"] == wavelength


def test_distance_requires_center_for_header_position(tmp_path, capsys):
    sample_path, center, wavelength, _ = make_distance_scan(tmp_path)
    paths = write_workflow(
        tmp_path,
        sample_scattering=sample_path,
        detector_shape=(96, 96),
        detector_position=300,
        beam_center=center,
        wavelength_angstrom=wavelength,
        calibration_position=500,
    )

    exit_code = main(workflow_arguments(
        "calibrate-detector-distance",
        paths,
    ))

    assert exit_code == 1
    assert (
        "No beam-centre calibration is available for detector motor "
        "position 300 mm"
    ) in capsys.readouterr().err


def make_transmission_workflow(tmp_path):
    direct = np.zeros((8, 8), dtype=np.int64)
    direct[2:6, 2:6] = 100
    transmitted = np.zeros_like(direct)
    transmitted[2:6, 2:6] = 50
    sample_scattering = write_scan(
        tmp_path / "sample_scattering.txt",
        np.full((8, 8), 10),
    )
    air_direct = write_scan(
        tmp_path / "air_direct.txt",
        direct,
        count_time=60,
        monitor_counts=2000,
    )
    sample_direct = write_scan(
        tmp_path / "sample_direct.txt",
        transmitted,
        count_time=60,
        monitor_counts=1000,
    )
    empty_direct = write_scan(
        tmp_path / "empty_direct.txt",
        transmitted,
        count_time=60,
        monitor_counts=1000,
    )
    return write_workflow(
        tmp_path,
        sample_scattering=sample_scattering,
        detector_shape=(8, 8),
        detector_position=500,
        beam_center=(3.5, 3.5),
        wavelength_angstrom=5.0,
        normalization_mode="monitor",
        sample_direct=sample_direct,
        empty_cell_direct=empty_direct,
        air_direct=air_direct,
        transmission_settings={"morphology_size": 1},
    )


@pytest.mark.parametrize(
    ("target", "scan_suffix"),
    [
        ("sample", "__sample_direct"),
        ("empty-cell", "__empty_cell_direct"),
    ],
)
def test_transmission_uses_selected_workflow_target(
        tmp_path,
        capsys,
        target,
        scan_suffix,
):
    paths = make_transmission_workflow(tmp_path)

    exit_code = main([
        *workflow_arguments("calculate-transmission", paths),
        "--target",
        target,
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    report = yaml.safe_load(captured.out)
    assert report["transmission"]["value"] == pytest.approx(1.0)
    assert report["source"]["transmitted_beam"]["scan_id"].endswith(
        scan_suffix
    )
    assert report["processing"]["normalization"]["mode"] == "monitor"


def test_transmission_report_is_protected_without_overwrite(tmp_path, capsys):
    paths = make_transmission_workflow(tmp_path)
    output_path = tmp_path / "transmission.yaml"
    arguments = [
        *workflow_arguments("calculate-transmission", paths),
        "--target",
        "sample",
        "--output",
        str(output_path),
    ]

    assert main(arguments) == 0
    original_text = output_path.read_text(encoding="utf-8")
    assert main(arguments) == 1
    assert "overwrite=True" in capsys.readouterr().err
    assert output_path.read_text(encoding="utf-8") == original_text
    assert main([*arguments, "--overwrite"]) == 0
