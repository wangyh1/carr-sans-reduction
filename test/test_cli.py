"""Tests for calibration commands and retired single-scan CLI behavior."""

import math
import json

import h5py
import numpy as np
import pytest
import yaml

from sans_reduction.cli import build_parser, main


def make_reduction_files(tmp_path, *, config_extra=""):
    """Create one small ASCII sample scan and its reduction YAML."""

    input_path = tmp_path / "sample.txt"
    input_path.write_text(
        "\n".join([
            "# motor positions = 500,0",
            "# count time = 1800",
            "# monitor counts = 500000",
            "################",
            "10,10,10,10",
            "10,10,10,10",
            "10,10,10,10",
            "10,10,10,10",
        ]),
        encoding="utf-8",
    )

    config_path = tmp_path / "config.yaml"
    config_lines = [
        "pixel_size_x_mm: 5.0",
        "pixel_size_y_mm: 5.0",
        "detector_distance_offset_mm: 689.0",
        "q_binning: linear",
        "q_bin_count: 2",
        "normalization_mode: none",
    ]
    if config_extra:
        config_lines.append(config_extra)
    config_path.write_text("\n".join(config_lines), encoding="utf-8")
    return input_path, config_path


def make_beam_center_calibration_files(tmp_path):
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

    input_path = tmp_path / "silver.txt"
    matrix_lines = [
        ",".join(str(value) for value in row)
        for row in detector_data
    ]
    input_path.write_text(
        "\n".join([
            "# motor positions = 500,0",
            "# count time = 3600",
            "# monitor counts = 1000000",
            "################",
            *matrix_lines,
        ]),
        encoding="utf-8",
    )
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "pixel_size_x_mm: 5.0\n"
        "pixel_size_y_mm: 5.0\n"
        "detector_distance_offset_mm: 1000.0\n",
        encoding="utf-8",
    )
    return input_path, config_path, expected_center


def make_detector_distance_calibration_files(tmp_path):
    detector_shape = (96, 96)
    center = (44.2, 50.6)
    wavelength_angstrom = 5.0
    distance_offset_mm = 1000.0
    motor_position_mm = 300
    scattering_angle = 2.0 * math.asin(
        wavelength_angstrom / (2.0 * 48.68)
    )
    y_pixel, x_pixel = np.indices(detector_shape)
    radius_map_mm = np.hypot(
        (x_pixel - center[0]) * 5.0,
        (y_pixel - center[1]) * 5.0,
    )
    ring_radius_mm = (
        motor_position_mm + distance_offset_mm
    ) * math.tan(scattering_angle)
    expected_counts = (
        60.0
        + 320.0
        * np.exp(
            -0.5
            * ((radius_map_mm - ring_radius_mm) / 7.5) ** 2
        )
    )
    detector_data = np.random.default_rng(30).poisson(expected_counts)
    input_path = tmp_path / f"silver_{motor_position_mm}.txt"
    matrix_lines = [
        ",".join(str(value) for value in row)
        for row in detector_data
    ]
    input_path.write_text(
        "\n".join([
            f"# motor positions = {motor_position_mm},0",
            "# count time = 3600",
            "# monitor counts = 1000000",
            "################",
            *matrix_lines,
        ]),
        encoding="utf-8",
    )

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "pixel_size_x_mm: 5.0\n"
        "pixel_size_y_mm: 5.0\n"
        "detector_distance_offset_mm: 1000.0\n",
        encoding="utf-8",
    )
    return (
        input_path,
        config_path,
        center,
        wavelength_angstrom,
        distance_offset_mm,
    )


def read_json_dataset(archive, path):
    return json.loads(archive[path].asstr()[()])


def write_single_pixel_mask(path, *, shape=(4, 4)):
    path.write_text(
        "format: carr-sans-mask\n"
        "version: 1\n"
        f"detector_shape: [{shape[0]}, {shape[1]}]\n"
        "regions:\n"
        "  - name: top-left\n"
        "    type: rectangle\n"
        "    x_range: [0, 0]\n"
        "    y_range: [0, 0]\n",
        encoding="utf-8",
    )
    return path


def write_uniform_scan(
        path,
        *,
        shape,
        value=10,
        motor_position=500,
):
    matrix_lines = [
        ",".join([str(value)] * shape[1])
        for _ in range(shape[0])
    ]
    path.write_text(
        "\n".join([
            f"# motor positions = {motor_position},0",
            "# count time = 3600",
            "# monitor counts = 1000000",
            "################",
            *matrix_lines,
        ]),
        encoding="utf-8",
    )
    return path


def make_transmission_files(tmp_path):
    direct = np.zeros((8, 8), dtype=np.int64)
    direct[2:6, 2:6] = 100
    transmitted = np.zeros_like(direct)
    transmitted[2:6, 2:6] = 50

    def write_scan(path, values, monitor_counts):
        matrix_lines = [
            ",".join(str(value) for value in row)
            for row in values
        ]
        path.write_text(
            "\n".join([
                "# motor positions = 500,0",
                "# count time = 60",
                f"# monitor counts = {monitor_counts}",
                "################",
                *matrix_lines,
            ]),
            encoding="utf-8",
        )

    direct_path = tmp_path / "direct.txt"
    transmitted_path = tmp_path / "transmitted.txt"
    config_path = tmp_path / "transmission_config.yaml"
    write_scan(direct_path, direct, 2000)
    write_scan(transmitted_path, transmitted, 1000)
    config_path.write_text(
        "normalization_mode: monitor\n",
        encoding="utf-8",
    )
    return direct_path, transmitted_path, config_path


def test_reduce_parser_rejects_positional_sample_input(tmp_path):
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([
            "reduce",
            str(tmp_path / "sample.txt"),
        ])


def test_reduce_parser_rejects_legacy_single_config_option(tmp_path):
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([
            "reduce",
            str(tmp_path / "sample.txt"),
            "--config",
            str(tmp_path / "config.yaml"),
        ])


def test_reduce_parser_has_no_solid_angle_disable_option(tmp_path):
    parser = build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args([
            "reduce",
            "--instrument-config",
            str(tmp_path / "instrument.yaml"),
            "--batch-config",
            str(tmp_path / "batch.yaml"),
            "--sample-info",
            str(tmp_path / "sample.yaml"),
            "--no-solid-angle",
        ])


def test_beam_center_parser_requires_explicit_config(tmp_path):
    parser = build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args([
            "calibrate-beam-center",
            str(tmp_path / "silver.txt"),
        ])


def test_detector_distance_parser_requires_wavelength_and_fixed_center(
        tmp_path,
):
    parser = build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args([
            "calibrate-detector-distance",
            str(tmp_path / "silver.txt"),
        ])


def test_transmission_parser_requires_explicit_config(tmp_path):
    parser = build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args([
            "calculate-transmission",
            str(tmp_path / "direct.txt"),
            str(tmp_path / "transmitted.txt"),
        ])


def test_detector_distance_parser_requires_explicit_config(tmp_path):
    parser = build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args([
            "calibrate-detector-distance",
            str(tmp_path / "silver.txt"),
            "--wavelength",
            "5.0",
            "--beam-center",
            "63.5",
            "63.5",
        ])


def test_convert_command_has_been_removed(tmp_path):
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([
            "convert",
            str(tmp_path / "sample.txt"),
        ])


def legacy_reduce_command_writes_named_user_curve_snapshot_and_logs(
        tmp_path, capsys
):
    input_path, config_path = make_reduction_files(tmp_path)
    output_dir = tmp_path / "output"
    user_output = output_dir / "sample.dat"
    snapshot_output = output_dir / "snapshots" / "sample.h5"
    log_path = tmp_path / "reduce.log"

    exit_code = main([
        "--log-file",
        str(log_path),
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--output-dir",
        str(output_dir),
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert user_output.is_file()
    assert snapshot_output.is_file()
    assert "Reduction started" in captured.err
    assert "Sample scattering loaded" in captured.err
    assert "Configuration resolved" in captured.err
    assert "Reduction completed" in captured.err
    assert "Developer snapshot written" in captured.err
    assert "User I(q) curve written" in captured.err

    log_text = log_path.read_text(encoding="utf-8")
    assert "Reduction started" in log_text
    assert "Developer snapshot written" in log_text
    assert "User I(q) curve written" in log_text

    header = user_output.read_text(encoding="utf-8").splitlines()[:3]
    assert header[0].startswith("sample I(Q), reduction completed at ")
    assert header[1] == "Q\tI(Q)\tSigma I(Q)"
    assert header[2] == "1/angstrom\tcounts_per_sr\tcounts_per_sr"
    values = np.loadtxt(
        user_output,
        delimiter="\t",
        skiprows=3,
        encoding="utf-8",
    )
    assert values.shape == (2, 3)
    with h5py.File(snapshot_output, "r") as archive:
        assert archive.attrs["sample_scan_id"] == "sample"
        np.testing.assert_allclose(
            values[:, 1],
            archive["result/intensity"][:],
        )
        assert archive["result"].attrs["intensity_unit"] == "counts_per_sr"
        assert "apply_solid_angle" not in read_json_dataset(
            archive,
            "configuration/resolved_reduction_config_json",
        )
        assert read_json_dataset(
            archive,
            "intermediate/solid_angle_correction_json",
        )["status"] == "always_applied"
        provenance = read_json_dataset(
            archive, "provenance/reduction_provenance_json"
        )
        assert provenance["geometry"] == {
            "beam_center_source": "detector_geometric_center",
            "detector_distance_offset_mm": 689.0,
            "detector_distance_offset_source": "selected_configuration",
        }
        resolved_config = read_json_dataset(
            archive, "configuration/resolved_reduction_config_json"
        )
        assert resolved_config["wavelength_angstrom"] == 6.0
        assert provenance["input_files"]["sample_scattering"] == str(
            input_path.resolve()
        )
        assert provenance["input_files"]["empty_cell_scattering"] is None
        assert provenance["input_files"]["mask"] is None
        assert provenance["input_files"]["configuration"] == str(
            config_path.resolve()
        )
        assert archive[
            "inputs/source_documents/raw_scan/text"
        ].asstr()[()] == input_path.read_bytes().decode("utf-8")
        assert archive[
            "inputs/source_documents/configuration/text"
        ].asstr()[()] == config_path.read_bytes().decode("utf-8")
        assert not archive[
            "inputs/source_documents/mask"
        ].attrs["provided"]


def legacy_reduce_command_applies_and_archives_mask(tmp_path, capsys):
    input_path, config_path = make_reduction_files(tmp_path)
    mask_path = write_single_pixel_mask(tmp_path / "mask.yaml")
    output_dir = tmp_path / "output"

    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--mask",
        str(mask_path),
        "--output-dir",
        str(output_dir),
    ])

    assert exit_code == 0
    assert "Valid-pixel mask loaded" in capsys.readouterr().err
    with h5py.File(
        output_dir / "snapshots" / "sample.h5",
        "r",
    ) as archive:
        provenance = read_json_dataset(
            archive,
            "provenance/reduction_provenance_json",
        )
        assert provenance["input_files"]["mask"] == str(
            mask_path.resolve()
        )
        assert provenance["mask"]["provided"] is True
        assert provenance["mask"]["masked_pixel_count"] == 1
        resolved_mask = read_json_dataset(
            archive,
            "configuration/resolved_mask_definition_json",
        )
        assert resolved_mask["format"] == "carr-sans-mask"
        assert resolved_mask["regions"][0]["name"] == "top-left"
        assert np.sum(archive["result/n_pixels"][:]) == 15
        np.testing.assert_array_equal(
            archive["intermediate/valid_pixel_mask"][:],
            np.array([
                [False, True, True, True],
                [True, True, True, True],
                [True, True, True, True],
                [True, True, True, True],
            ]),
        )
        assert archive[
            "inputs/source_documents/mask/text"
        ].asstr()[()] == mask_path.read_bytes().decode("utf-8")


def legacy_reduce_command_rejects_mask_with_wrong_shape(tmp_path, capsys):
    input_path, config_path = make_reduction_files(tmp_path)
    mask_path = write_single_pixel_mask(
        tmp_path / "mask.yaml",
        shape=(2, 2),
    )
    output_dir = tmp_path / "output"

    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--mask",
        str(mask_path),
        "--output-dir",
        str(output_dir),
    ])

    assert exit_code == 1
    assert "sample detector shape" in capsys.readouterr().err
    assert not output_dir.exists()


def legacy_reduce_command_records_explicit_beam_center_in_snapshot(tmp_path):
    input_path, config_path = make_reduction_files(tmp_path)
    output_dir = tmp_path / "output"

    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--beam-center",
        "0.25",
        "0.75",
        "--output-dir",
        str(output_dir),
    ])

    assert exit_code == 0
    with h5py.File(
        output_dir / "snapshots" / "sample.h5", "r"
    ) as archive:
        provenance = read_json_dataset(
            archive, "provenance/reduction_provenance_json"
        )
        config = read_json_dataset(
            archive, "configuration/resolved_reduction_config_json"
        )
    assert provenance["geometry"]["beam_center_source"] == "explicit_cli"
    assert config["beam_center_x_pixel"] == 0.25
    assert config["beam_center_y_pixel"] == 0.75


def legacy_reduce_command_protects_both_outputs_unless_overwrite_enabled(
        tmp_path, capsys
):
    input_path, config_path = make_reduction_files(tmp_path)
    output_dir = tmp_path / "output"
    user_output = output_dir / "sample.dat"
    snapshot_output = output_dir / "snapshots" / "sample.h5"
    arguments = [
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--output-dir",
        str(output_dir),
    ]

    assert main(arguments) == 0
    original_text = user_output.read_text(encoding="utf-8")
    assert main(arguments) == 1
    captured = capsys.readouterr()
    assert "--overwrite" in captured.err
    assert "Traceback" not in captured.err
    assert user_output.read_text(encoding="utf-8") == original_text
    assert snapshot_output.is_file()

    assert main([*arguments, "--overwrite"]) == 0
    assert user_output.is_file()
    assert snapshot_output.is_file()


def legacy_preflight_checks_snapshot_before_replacing_user_curve(
        tmp_path, capsys
):
    input_path, config_path = make_reduction_files(tmp_path)
    output_dir = tmp_path / "output"
    snapshot_output = output_dir / "snapshots" / "sample.h5"
    snapshot_output.parent.mkdir(parents=True)
    snapshot_output.write_bytes(b"existing")

    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--output-dir",
        str(output_dir),
    ])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "--overwrite" in captured.err
    assert not (output_dir / "sample.dat").exists()
    assert snapshot_output.read_bytes() == b"existing"


def legacy_reduce_command_reports_expected_failure_without_traceback(
        tmp_path, capsys
):
    input_path, _ = make_reduction_files(tmp_path)
    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(tmp_path / "missing.yaml"),
        "--wavelength",
        "6.0",
        "--output-dir",
        str(tmp_path / "output"),
    ])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Command 'reduce' failed" in captured.err
    assert "Configuration file not found" in captured.err
    assert "Traceback" not in captured.err


def legacy_reduce_command_requires_empty_cell_file_when_enabled(
        tmp_path, capsys
):
    input_path, config_path = make_reduction_files(
        tmp_path,
        config_extra="subtract_empty_cell: true",
    )
    output_dir = tmp_path / "output"
    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--output-dir",
        str(output_dir),
    ])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "empty_cell_scattering is required" in captured.err
    assert not (output_dir / "sample.dat").exists()
    assert not (output_dir / "snapshots" / "sample.h5").exists()


def legacy_reduce_command_applies_and_archives_transmission_correction(
        tmp_path
):
    input_path, config_path = make_reduction_files(
        tmp_path,
        config_extra=(
            "apply_transmission: true\n"
            "sample_transmission: 0.5"
        ),
    )
    output_dir = tmp_path / "output"

    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--output-dir",
        str(output_dir),
    ])

    assert exit_code == 0
    values = np.loadtxt(
        output_dir / "sample.dat",
        delimiter="\t",
        skiprows=3,
        encoding="utf-8",
    )
    with h5py.File(
        output_dir / "snapshots" / "sample.h5",
        "r",
    ) as archive:
        np.testing.assert_allclose(
            values[:, 1],
            archive["result/intensity"][:],
        )
        np.testing.assert_allclose(
            archive[
                "intermediate/transmission_corrected_intensity"
            ][:],
            (
                2.0
                * archive[
                    "intermediate/solid_angle_corrected_intensity"
                ][:]
            ),
        )
        provenance = read_json_dataset(
            archive,
            "provenance/reduction_provenance_json",
        )
        assert provenance["transmission_correction"]["sample"] == {
            "transmission": 0.5,
            "correction_factor": 2.0,
        }


def legacy_reduce_command_subtracts_empty_cell_and_archives_input(tmp_path):
    input_path, config_path = make_reduction_files(
        tmp_path,
        config_extra="subtract_empty_cell: true",
    )
    empty_cell_path = tmp_path / "empty_cell.txt"
    empty_cell_path.write_text(
        "\n".join([
            "# motor positions = 500,0",
            "# count time = 900",
            "# monitor counts = 250000",
            "################",
            "3,3,3,3",
            "3,3,3,3",
            "3,3,3,3",
            "3,3,3,3",
        ]),
        encoding="utf-8",
    )
    output_dir = tmp_path / "output"

    exit_code = main([
        "reduce",
        str(input_path),
        "--empty-cell",
        str(empty_cell_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--output-dir",
        str(output_dir),
    ])

    assert exit_code == 0
    values = np.loadtxt(
        output_dir / "sample.dat",
        delimiter="\t",
        skiprows=3,
        encoding="utf-8",
    )
    with h5py.File(
        output_dir / "snapshots" / "sample.h5",
        "r",
    ) as archive:
        np.testing.assert_allclose(
            values[:, 1],
            archive["result/intensity"][:],
        )
        provenance = read_json_dataset(
            archive,
            "provenance/reduction_provenance_json",
        )
        assert provenance["input_files"][
            "empty_cell_scattering"
        ] == str(empty_cell_path.resolve())
        assert provenance["reference_subtraction"][
            "empty_cell_status"
        ] == "applied"
        assert archive["inputs/empty_cell_scattering"].attrs[
            "subtraction_status"
        ] == "applied"
        assert archive[
            "inputs/source_documents/empty_cell_scan/text"
        ].asstr()[()] == empty_cell_path.read_bytes().decode("utf-8")


def legacy_reduce_command_rejects_empty_cell_when_disabled(tmp_path, capsys):
    input_path, config_path = make_reduction_files(tmp_path)
    empty_cell_path = tmp_path / "empty_cell.txt"
    empty_cell_path.write_text(
        "# motor positions = 500,0\n"
        "# count time = 1\n"
        "# monitor counts = 1\n"
        "################\n"
        "1,1,1,1\n1,1,1,1\n1,1,1,1\n1,1,1,1\n",
        encoding="utf-8",
    )

    exit_code = main([
        "reduce",
        str(input_path),
        "--empty-cell",
        str(empty_cell_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--output-dir",
        str(tmp_path / "output"),
    ])

    assert exit_code == 1
    assert "subtract_empty_cell is disabled" in capsys.readouterr().err


def test_beam_center_command_prints_yaml_without_distance_result(
        tmp_path, capsys
):
    input_path, config_path, expected_center = (
        make_beam_center_calibration_files(tmp_path)
    )

    exit_code = main([
        "calibrate-beam-center",
        str(input_path),
        "--config",
        str(config_path),
    ])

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
    assert "Beam-centre calibration completed" in captured.err


def test_beam_center_command_writes_yaml_report(tmp_path):
    input_path, config_path, _ = (
        make_beam_center_calibration_files(tmp_path)
    )
    output_path = tmp_path / "calibration" / "beam_center.yaml"

    exit_code = main([
        "calibrate-beam-center",
        str(input_path),
        "--config",
        str(config_path),
        "--output",
        str(output_path),
    ])

    assert exit_code == 0
    report = yaml.safe_load(output_path.read_text(encoding="utf-8"))
    assert report["format"] == "carr-sans-beam-center-calibration"
    assert report["ring_fit"]["method"] == (
        "single_ring_sector_circle_fit"
    )


def test_beam_center_command_applies_background_and_mask(
        tmp_path,
        capsys,
):
    input_path, config_path, expected_center = (
        make_beam_center_calibration_files(tmp_path)
    )
    empty_cell_path = write_uniform_scan(
        tmp_path / "empty_cell.txt",
        shape=(96, 96),
    )
    mask_path = write_single_pixel_mask(
        tmp_path / "mask.yaml",
        shape=(96, 96),
    )
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + "normalization_mode: none\n"
        + "subtract_empty_cell: true\n",
        encoding="utf-8",
    )

    exit_code = main([
        "calibrate-beam-center",
        str(input_path),
        "--config",
        str(config_path),
        "--empty-cell",
        str(empty_cell_path),
        "--mask",
        str(mask_path),
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    report = yaml.safe_load(captured.out)
    assert report["format_version"] == 2
    assert report["beam_center"]["x_pixel"] == pytest.approx(
        expected_center[0],
        abs=0.15,
    )
    processing = report["processing"]
    assert processing["background_subtraction"]["applied"] is True
    assert processing["background_subtraction"]["empty_cell"][
        "scan_id"
    ] == "empty_cell"
    assert processing["mask"]["provided"] is True
    assert processing["mask"]["masked_pixel_count"] == 1


def test_detector_distance_command_prints_single_scan_yaml(
        tmp_path,
        capsys,
):
    (
        input_path,
        config_path,
        center,
        wavelength,
        expected_offset,
    ) = make_detector_distance_calibration_files(tmp_path)

    exit_code = main([
        "calibrate-detector-distance",
        str(input_path),
        "--wavelength",
        str(wavelength),
        "--beam-center",
        str(center[0]),
        str(center[1]),
        "--config",
        str(config_path),
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    report = yaml.safe_load(captured.out)
    assert report["calibration"]["detector_distance_offset_mm"] == (
        pytest.approx(expected_offset, abs=1.0)
    )
    assert report["source"]["scan_id"] == "silver_300"
    assert report["beam_center"]["fitted_during_distance_calibration"] is (
        False
    )
    assert "Detector-distance offset calibration completed" in captured.err


def test_detector_distance_command_writes_yaml_report(tmp_path):
    (
        input_path,
        config_path,
        center,
        wavelength,
        _,
    ) = make_detector_distance_calibration_files(tmp_path)
    output_path = tmp_path / "calibration" / "detector_distance.yaml"

    exit_code = main([
        "calibrate-detector-distance",
        str(input_path),
        "--wavelength",
        str(wavelength),
        "--beam-center",
        str(center[0]),
        str(center[1]),
        "--config",
        str(config_path),
        "--output",
        str(output_path),
    ])

    assert exit_code == 0
    report = yaml.safe_load(output_path.read_text(encoding="utf-8"))
    assert (
        report["format"]
        == "carr-sans-detector-distance-offset-calibration"
    )
    assert report["method"] == "fixed_center_single_ring_distance_fit"


def test_detector_distance_command_applies_background_and_mask(
        tmp_path,
        capsys,
):
    (
        input_path,
        config_path,
        center,
        wavelength,
        expected_offset,
    ) = make_detector_distance_calibration_files(tmp_path)
    empty_cell_path = write_uniform_scan(
        tmp_path / "empty_cell.txt",
        shape=(96, 96),
        motor_position=300,
    )
    mask_path = write_single_pixel_mask(
        tmp_path / "mask.yaml",
        shape=(96, 96),
    )
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + "normalization_mode: none\n"
        + "subtract_empty_cell: true\n",
        encoding="utf-8",
    )

    exit_code = main([
        "calibrate-detector-distance",
        str(input_path),
        "--wavelength",
        str(wavelength),
        "--beam-center",
        str(center[0]),
        str(center[1]),
        "--config",
        str(config_path),
        "--empty-cell",
        str(empty_cell_path),
        "--mask",
        str(mask_path),
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    report = yaml.safe_load(captured.out)
    assert report["format_version"] == 2
    assert report["calibration"]["detector_distance_offset_mm"] == (
        pytest.approx(expected_offset, abs=1.0)
    )
    processing = report["processing"]
    assert processing["background_subtraction"]["applied"] is True
    assert processing["mask"]["provided"] is True
    assert processing["mask"]["masked_pixel_count"] == 1


def test_transmission_command_prints_background_free_yaml(tmp_path, capsys):
    direct_path, transmitted_path, config_path = (
        make_transmission_files(tmp_path)
    )

    exit_code = main([
        "calculate-transmission",
        str(direct_path),
        str(transmitted_path),
        "--config",
        str(config_path),
        "--morphology-size",
        "1",
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    report = yaml.safe_load(captured.out)
    assert report["format"] == "carr-sans-transmission-calculation"
    assert report["transmission"]["value"] == pytest.approx(1.0)
    assert "background_subtraction" not in report["processing"]
    assert report["roi"]["pixel_count"] > 0
    assert "Transmission calculation completed" in captured.err


def test_transmission_command_writes_protected_yaml_report(tmp_path, capsys):
    direct_path, transmitted_path, config_path = (
        make_transmission_files(tmp_path)
    )
    output_path = tmp_path / "calibration" / "sample_transmission.yaml"
    arguments = [
        "calculate-transmission",
        str(direct_path),
        str(transmitted_path),
        "--config",
        str(config_path),
        "--morphology-size",
        "1",
        "--output",
        str(output_path),
    ]

    assert main(arguments) == 0
    report = yaml.safe_load(output_path.read_text(encoding="utf-8"))
    assert report["transmission"]["value"] == pytest.approx(1.0)
    original_text = output_path.read_text(encoding="utf-8")

    assert main(arguments) == 1
    assert "overwrite=True" in capsys.readouterr().err
    assert output_path.read_text(encoding="utf-8") == original_text
    assert main([*arguments, "--overwrite"]) == 0


def legacy_verbose_file_log_contains_all_library_stage_details(tmp_path):
    input_path, config_path = make_reduction_files(tmp_path)
    log_path = tmp_path / "debug.log"
    exit_code = main([
        "--verbose",
        "--log-file",
        str(log_path),
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
        "--output-dir",
        str(tmp_path / "output"),
    ])

    assert exit_code == 0
    log_text = log_path.read_text(encoding="utf-8")
    assert "[DEBUG]" in log_text
    assert "sans_reduction.io.ascii_reader" in log_text
    assert "sans_reduction.io.config_reader" in log_text
    assert "sans_reduction.reduction.pipeline" in log_text
    assert "Q range resolved" in log_text
    assert "sans_reduction.io.snapshot_writer" in log_text
    assert "sans_reduction.io.iq_writer" in log_text


def legacy_log_file_is_appended_across_reductions(tmp_path):
    input_path, config_path = make_reduction_files(tmp_path)
    log_path = tmp_path / "commands.log"

    for output_name in ("first", "second"):
        assert main([
            "--log-file",
            str(log_path),
            "reduce",
            str(input_path),
            "--config",
            str(config_path),
            "--wavelength",
            "6.0",
            "--output-dir",
            str(tmp_path / output_name),
        ]) == 0

    log_text = log_path.read_text(encoding="utf-8")
    assert log_text.count("Reduction started") == 2


def legacy_invalid_log_file_path_returns_failure(tmp_path, capsys):
    input_path, config_path = make_reduction_files(tmp_path)
    exit_code = main([
        "--log-file",
        str(tmp_path),
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--wavelength",
        "6.0",
    ])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Failed to configure logging" in captured.err
