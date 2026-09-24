"""Integration tests for the three-document batch reduction CLI."""

import json

import h5py
import numpy as np
import pytest

import sans_reduction.cli as cli_module
from sans_reduction.cli import build_parser, main


def write_scan(
        path,
        *,
        position=500,
        value=10,
        include_motor=True,
        incident_beam=False,
):
    header = []
    if include_motor:
        header.append(f"# motor positions = {position},55")
    header.extend([
        "# count time = 60",
        "# monitor counts = 1000",
        "################",
    ])
    data = np.full((16, 16), value, dtype=np.int64)
    if incident_beam:
        data.fill(1)
        data[7:10, 7:10] = 1_000
    matrix = [",".join(str(item) for item in row) for row in data]
    path.write_text("\n".join([*header, *matrix]), encoding="utf-8")
    return path


def make_workflow_files(
        tmp_path,
        *,
        position=500,
        include_motor=True,
        batch_extra="",
        measurements=None,
):
    source_names = (
        "sample.txt",
        "empty.txt",
        "sample_direct.txt",
        "empty_direct.txt",
        "air_direct.txt",
    )
    for name in source_names:
        write_scan(
            tmp_path / name,
            position=position,
            include_motor=include_motor,
            incident_beam=name == "air_direct.txt",
        )

    instrument_path = tmp_path / "instrument.yaml"
    instrument_path.write_text(
        "schema_version: 1\n"
        "instrument_id: carr-sans-30m\n"
        "detector:\n"
        "  shape: [16, 16]\n"
        "  pixel_size_mm: [5.0, 5.0]\n"
        "  detector_distance_offset_mm: 688.0\n"
        "  mask:\n"
        "    regions:\n"
        "      - name: top-left\n"
        "        type: rectangle\n"
        "        x_range: [0, 0]\n"
        "        y_range: [0, 0]\n"
        "position_calibrations:\n"
        f"  - detector_motor_position_mm: {position}\n"
        "    beam_center_pixel: [7.5, 7.5]\n",
        encoding="utf-8",
    )
    batch_path = tmp_path / "batch.yaml"
    batch_path.write_text(
        "schema_version: 2\n"
        "instrument_id: carr-sans-30m\n"
        "normalization_mode: none\n"
        "q_binning: linear\n"
        "q_bin_count: 2\n"
        "apply_thickness: true\n"
        "absolute_calibration:\n"
        "  enabled: false\n"
        f"{batch_extra}",
        encoding="utf-8",
    )
    if measurements is None:
        measurements = (
            "  - sample_name: GlassyCarbon\n"
            "    sample_thickness_mm: 2\n"
            "    sample_scattering: [sample.txt]\n"
            "    empty_cell_scattering: [empty.txt]\n"
            "    sample_direct: [sample_direct.txt]\n"
            "    empty_cell_direct: [empty_direct.txt]\n"
            "    air_direct: [air_direct.txt]\n"
            "    air_direct_attenuator_transmission: 1.0\n"
            "    air_direct_attenuator_relative_standard_uncertainty: 0.0\n"
        )
    sample_info_path = tmp_path / "sample_info.yaml"
    sample_info_path.write_text(
        "schema_version: 1\n"
        "instrument_id: carr-sans-30m\n"
        "experimental_conditions:\n"
        "  sample_aperture_diameter_mm: 8\n"
        "  wavelength_angstrom: 6\n"
        "measurements:\n"
        f"{measurements}",
        encoding="utf-8",
    )
    return instrument_path, batch_path, sample_info_path


def workflow_arguments(paths, output_dir):
    instrument_path, batch_path, sample_info_path = paths
    return [
        "reduce",
        "--instrument-config",
        str(instrument_path),
        "--batch-config",
        str(batch_path),
        "--sample-info",
        str(sample_info_path),
        "--output-dir",
        str(output_dir),
    ]


def read_json_dataset(archive, path):
    return json.loads(archive[path].asstr()[()])


def enable_absolute_calibration(batch_path):
    text = batch_path.read_text(encoding="utf-8")
    text = text.replace(
        "absolute_calibration:\n  enabled: false\n",
        (
            "apply_transmission: true\n"
            "absolute_calibration:\n"
            "  enabled: true\n"
            "  roi_dilation_iterations: 0\n"
        ),
    )
    batch_path.write_text(text, encoding="utf-8")


def test_reduce_parser_requires_all_three_yaml_documents(tmp_path):
    parser = build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args([
            "reduce",
            "--instrument-config",
            str(tmp_path / "instrument.yaml"),
            "--batch-config",
            str(tmp_path / "batch.yaml"),
        ])


def test_batch_reduce_generates_excel_name_and_archives_provenance(
        tmp_path,
):
    paths = make_workflow_files(tmp_path)
    output_dir = tmp_path / "output"

    assert main(workflow_arguments(paths, output_dir)) == 0

    stem = "GlassyCarbon_8mm_6A_0.5m"
    user_output = output_dir / f"{stem}.dat"
    snapshot = output_dir / "snapshots" / f"{stem}.h5"
    assert user_output.is_file()
    assert snapshot.is_file()
    assert user_output.read_text(encoding="utf-8").splitlines()[2] == (
        "1/angstrom\tcounts_per_mm\tcounts_per_mm"
    )
    with h5py.File(snapshot, "r") as archive:
        assert archive.attrs["sample_scan_id"] == stem
        assert archive.attrs["format_version"] == 11
        assert archive["result"].attrs["intensity_unit"] == (
            "counts_per_mm"
        )
        mask = read_json_dataset(
            archive,
            "configuration/resolved_mask_definition_json",
        )
        assert "version" not in mask
        provenance = read_json_dataset(
            archive,
            "provenance/reduction_provenance_json",
        )
        assert provenance["geometry"][
            "detector_motor_position_source"
        ] == "sample_scattering_header"
        assert provenance["output_naming"]["stem"] == stem
        assert provenance["sample"]["sample_thickness_mm"] == 2.0
        groups = archive["inputs/source_documents/groups"]
        assert set(groups) == {
            "sample_scattering",
            "empty_cell_scattering",
            "sample_direct",
            "empty_cell_direct",
            "air_direct",
            "instrument_configuration",
            "batch_configuration",
            "sample_information",
        }


def test_batch_reduce_reads_detector_position_from_header(tmp_path, capsys):
    paths = make_workflow_files(tmp_path, include_motor=False)

    exit_code = main(workflow_arguments(paths, tmp_path / "output"))

    assert exit_code == 1
    assert "missing 'motor positions'" in capsys.readouterr().err


def test_duplicate_generated_output_stems_are_rejected(tmp_path, capsys):
    measurement = (
        "  - sample_name: GlassyCarbon\n"
        "    sample_thickness_mm: 2\n"
        "    sample_scattering: [sample.txt]\n"
        "    empty_cell_scattering: [empty.txt]\n"
        "    sample_direct: [sample_direct.txt]\n"
        "    empty_cell_direct: [empty_direct.txt]\n"
        "    air_direct: [air_direct.txt]\n"
    )
    paths = make_workflow_files(
        tmp_path,
        measurements=measurement + measurement,
    )

    exit_code = main(workflow_arguments(paths, tmp_path / "output"))

    assert exit_code == 1
    assert "same output stem" in capsys.readouterr().err
    assert not (tmp_path / "output").exists()


def test_batch_outputs_are_protected_unless_overwrite_is_enabled(tmp_path):
    paths = make_workflow_files(tmp_path)
    output_dir = tmp_path / "output"
    arguments = workflow_arguments(paths, output_dir)

    assert main(arguments) == 0
    assert main(arguments) == 1
    assert main([*arguments, "--overwrite"]) == 0


def test_batch_applies_incident_beam_absolute_calibration(tmp_path):
    paths = make_workflow_files(tmp_path)
    enable_absolute_calibration(paths[1])
    output_dir = tmp_path / "output"

    assert main(workflow_arguments(paths, output_dir)) == 0

    stem = "GlassyCarbon_8mm_6A_0.5m"
    user_output = output_dir / f"{stem}.dat"
    snapshot = output_dir / "snapshots" / f"{stem}.h5"
    assert user_output.read_text(encoding="utf-8").splitlines()[2] == (
        "1/angstrom\t1/cm\t1/cm"
    )
    with h5py.File(snapshot, "r") as archive:
        metadata = read_json_dataset(
            archive,
            "intermediate/absolute_calibration_json",
        )
        assert metadata["method"] == "direct_beam_i0"
        assert metadata["scale_factor"] > 0
        calibration = metadata["calibration"]
        assert calibration["attenuator_transmission"] == 1.0
        assert calibration["roi"]["pixel_count"] > 0
        assert calibration["source"]["file"].endswith("air_direct.txt")
        assert "absolute_calibration_roi_mask" in archive["intermediate"]
        groups = archive["inputs/source_documents/groups"]
        assert "air_direct" in groups
        assert not any("standard" in role for role in groups)


def test_batch_absolute_calibration_requires_attenuator_transmission(
        tmp_path,
        capsys,
):
    paths = make_workflow_files(tmp_path)
    enable_absolute_calibration(paths[1])
    sample_info = paths[2]
    sample_info.write_text(
        sample_info.read_text(encoding="utf-8").replace(
            "    air_direct_attenuator_transmission: 1.0\n",
            "",
        ),
        encoding="utf-8",
    )
    output_dir = tmp_path / "output"

    assert main(workflow_arguments(paths, output_dir)) == 1

    assert "air_direct_attenuator_transmission is required" in (
        capsys.readouterr().err
    )
    assert not output_dir.exists()


def test_batch_absolute_calibration_rejects_legacy_reference_fields(
        tmp_path,
        capsys,
):
    paths = make_workflow_files(tmp_path)
    enable_absolute_calibration(paths[1])
    paths[1].write_text(
        paths[1].read_text(encoding="utf-8")
        + "  reference_curve_file: reference.dat\n",
        encoding="utf-8",
    )
    output_dir = tmp_path / "output"

    assert main(workflow_arguments(paths, output_dir)) == 1

    assert "reference_curve_file" in capsys.readouterr().err
    assert not output_dir.exists()


def test_batch_calibrates_each_measurement_from_its_air_direct(
        tmp_path,
        monkeypatch,
):
    measurements = (
        "  - sample_name: SampleA\n"
        "    sample_thickness_mm: 2\n"
        "    sample_scattering: [sample.txt]\n"
        "    empty_cell_scattering: [empty.txt]\n"
        "    sample_direct: [sample_direct.txt]\n"
        "    empty_cell_direct: [empty_direct.txt]\n"
        "    air_direct: [air_direct.txt]\n"
        "    air_direct_attenuator_transmission: 1.0\n"
        "  - sample_name: SampleB\n"
        "    sample_thickness_mm: 2\n"
        "    sample_scattering: [sample.txt]\n"
        "    empty_cell_scattering: [empty.txt]\n"
        "    sample_direct: [sample_direct.txt]\n"
        "    empty_cell_direct: [empty_direct.txt]\n"
        "    air_direct: [air_direct.txt]\n"
        "    air_direct_attenuator_transmission: 0.5\n"
    )
    paths = make_workflow_files(tmp_path, measurements=measurements)
    enable_absolute_calibration(paths[1])
    factors = []
    original_reduce_scan = cli_module.reduce_scan

    def recording_reduce_scan(inputs, config, **kwargs):
        factors.append(kwargs["absolute_calibration"].scale_factor)
        return original_reduce_scan(inputs, config, **kwargs)

    monkeypatch.setattr(cli_module, "reduce_scan", recording_reduce_scan)

    assert main(workflow_arguments(paths, tmp_path / "output")) == 0
    assert len(factors) == 2
    assert factors[1] == pytest.approx(factors[0] * 0.5)
