"""Tests for the convert and simplified reduce CLI workflows."""

import json

import numpy as np
import pytest

from sans_reduction.cli import build_parser, main


def make_reduction_files(tmp_path, *, config_extra=""):
    """Create one small ASCII scan and its reduction YAML."""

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

    config_path = tmp_path / "reduction.yaml"
    config_lines = [
        "wavelength_angstrom: 5.0",
        "detector_distance_offset_mm: 1000.0",
        "q_binning: linear",
        "q_bin_count: 2",
        "normalization_mode: none",
    ]
    if config_extra:
        config_lines.append(config_extra)
    config_path.write_text(
        "\n".join(config_lines),
        encoding="utf-8",
    )
    return input_path, config_path


def read_iq_header(path, field_name):
    """Return one parsed value from an I(q) comment header."""

    prefix = f"# {field_name}: "
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            return line[len(prefix):]
    raise AssertionError(f"Missing I(q) header field: {field_name}")


def test_reduce_parser_requires_user_config(tmp_path):
    parser = build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args([
            "reduce",
            str(tmp_path / "sample.txt"),
            "-o",
            str(tmp_path / "sample.iq"),
        ])


def test_reduce_command_writes_iq_and_stage_logs(tmp_path, capsys):
    input_path, config_path = make_reduction_files(tmp_path)
    output_path = tmp_path / "sample.iq"
    log_path = tmp_path / "reduce.log"

    exit_code = main([
        "--log-file",
        str(log_path),
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--output",
        str(output_path),
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert output_path.is_file()
    assert "Reduction started" in captured.err
    assert "Scan loaded" in captured.err
    assert "Configuration resolved" in captured.err
    assert "Reduction completed" in captured.err
    assert "I(q) file written" in captured.err

    log_text = log_path.read_text(encoding="utf-8")
    assert "Reduction started" in log_text
    assert "I(q) file written" in log_text

    values = np.loadtxt(
        output_path,
        delimiter="\t",
        comments="#",
        encoding="utf-8",
    )
    assert values.shape == (2, 4)
    np.testing.assert_allclose(values[:, 1], 10.0)

    metadata = json.loads(read_iq_header(output_path, "metadata_json"))
    assert metadata["geometry"] == {
        "beam_center_source": "detector_geometric_center",
        "detector_distance_offset_mm": 1000.0,
        "detector_distance_offset_source": "resolved_configuration",
    }
    assert metadata["input_files"]["raw_scan"] == str(
        input_path.resolve()
    )


def test_reduce_command_records_explicit_beam_center(tmp_path):
    input_path, config_path = make_reduction_files(tmp_path)
    output_path = tmp_path / "explicit-center.iq"

    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--beam-center",
        "0.25",
        "0.75",
        "--output",
        str(output_path),
    ])

    assert exit_code == 0
    metadata = json.loads(read_iq_header(output_path, "metadata_json"))
    assert metadata["geometry"]["beam_center_source"] == "explicit_cli"
    config = metadata["reduction_config"]
    assert config["beam_center_x_pixel"] == 0.25
    assert config["beam_center_y_pixel"] == 0.75


def test_reduce_command_protects_output_unless_overwrite_is_enabled(
        tmp_path, capsys
):
    input_path, config_path = make_reduction_files(tmp_path)
    output_path = tmp_path / "sample.iq"
    arguments = [
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--output",
        str(output_path),
    ]

    assert main(arguments) == 0
    original_text = output_path.read_text(encoding="utf-8")
    assert main(arguments) == 1
    captured = capsys.readouterr()
    assert "overwrite=True" in captured.err
    assert "Traceback" not in captured.err
    assert output_path.read_text(encoding="utf-8") == original_text

    assert main([*arguments, "--overwrite"]) == 0
    assert output_path.read_text(encoding="utf-8") == original_text


def test_reduce_command_reports_expected_failure_without_traceback(
        tmp_path, capsys
):
    input_path, _ = make_reduction_files(tmp_path)

    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(tmp_path / "missing.yaml"),
        "--output",
        str(tmp_path / "sample.iq"),
    ])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Command 'reduce' failed" in captured.err
    assert "Configuration file not found" in captured.err
    assert "Traceback" not in captured.err


def test_reduce_command_rejects_unimplemented_correction(tmp_path, capsys):
    input_path, config_path = make_reduction_files(
        tmp_path,
        config_extra="subtract_dark_current: true",
    )
    output_path = tmp_path / "sample.iq"

    exit_code = main([
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--output",
        str(output_path),
    ])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "subtract_dark_current" in captured.err
    assert not output_path.exists()


def test_verbose_file_log_contains_library_stage_details(tmp_path):
    input_path, config_path = make_reduction_files(tmp_path)
    output_path = tmp_path / "sample.iq"
    log_path = tmp_path / "debug.log"

    exit_code = main([
        "--verbose",
        "--log-file",
        str(log_path),
        "reduce",
        str(input_path),
        "--config",
        str(config_path),
        "--output",
        str(output_path),
    ])

    assert exit_code == 0
    log_text = log_path.read_text(encoding="utf-8")
    assert "[DEBUG]" in log_text
    assert "sans_reduction.io.ascii_reader" in log_text
    assert "sans_reduction.io.config_reader" in log_text
    assert "sans_reduction.reduction.pipeline" in log_text
    assert "Q range resolved" in log_text
    assert "sans_reduction.io.iq_writer" in log_text


def test_convert_command_still_writes_scan_json(tmp_path):
    input_path, _ = make_reduction_files(tmp_path)
    output_path = tmp_path / "sample.json"

    exit_code = main([
        "convert",
        str(input_path),
        "--output",
        str(output_path),
    ])

    assert exit_code == 0
    data = json.loads(output_path.read_text(encoding="utf-8"))
    assert data["scan_id"] == "sample"
    assert np.asarray(data["detector_data"]).shape == (4, 4)


def test_log_file_is_appended_across_commands(tmp_path):
    input_path, _ = make_reduction_files(tmp_path)
    log_path = tmp_path / "commands.log"

    for output_name in ("first.json", "second.json"):
        assert main([
            "--log-file",
            str(log_path),
            "convert",
            str(input_path),
            "--output",
            str(tmp_path / output_name),
        ]) == 0

    log_text = log_path.read_text(encoding="utf-8")
    assert log_text.count("Conversion started") == 2


def test_invalid_log_file_path_returns_failure(tmp_path, capsys):
    input_path, _ = make_reduction_files(tmp_path)

    exit_code = main([
        "--log-file",
        str(tmp_path),
        "convert",
        str(input_path),
        "--output",
        str(tmp_path / "sample.json"),
    ])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Failed to configure logging" in captured.err
