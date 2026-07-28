"""Integration tests for the three-document batch reduction CLI."""

import json

import h5py
import numpy as np
import pytest

from sans_reduction.cli import build_parser, main


def write_scan(path, *, position=500, value=10, include_motor=True):
    header = []
    if include_motor:
        header.append(f"# motor positions = {position},55")
    header.extend([
        "# count time = 60",
        "# monitor counts = 1000",
        "################",
    ])
    matrix = [
        ",".join([str(value)] * 4)
        for _ in range(4)
    ]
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
        )

    instrument_path = tmp_path / "instrument.yaml"
    instrument_path.write_text(
        "schema_version: 1\n"
        "instrument_id: carr-sans-30m\n"
        "detector:\n"
        "  shape: [4, 4]\n"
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
        "    beam_center_pixel: [1.5, 1.5]\n",
        encoding="utf-8",
    )
    batch_path = tmp_path / "batch.yaml"
    batch_path.write_text(
        "schema_version: 1\n"
        "instrument_id: carr-sans-30m\n"
        "normalization_mode: none\n"
        "q_binning: linear\n"
        "q_bin_count: 2\n"
        "apply_thickness: true\n"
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


@pytest.mark.parametrize(
    "legacy_option",
    ["--wavelength", "--beam-center", "--mask", "--empty-cell", "--config"],
)
def test_reduce_parser_rejects_legacy_per_measurement_options(
        tmp_path,
        legacy_option,
):
    parser = build_parser()
    arguments = workflow_arguments(
        (
            tmp_path / "instrument.yaml",
            tmp_path / "batch.yaml",
            tmp_path / "sample.yaml",
        ),
        tmp_path / "output",
    )
    arguments.extend([legacy_option, "1"])

    with pytest.raises(SystemExit):
        parser.parse_args(arguments)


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
        "1/angstrom\tcounts_per_sr_per_mm\tcounts_per_sr_per_mm"
    )
    with h5py.File(snapshot, "r") as archive:
        assert archive.attrs["sample_scan_id"] == stem
        assert archive.attrs["format_version"] == 9
        assert archive["result"].attrs["intensity_unit"] == (
            "counts_per_sr_per_mm"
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
