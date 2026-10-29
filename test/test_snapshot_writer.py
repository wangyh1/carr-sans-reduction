"""Tests for the detailed HDF5 developer snapshot."""

from datetime import datetime, timedelta, timezone
import hashlib
import json

import h5py
import numpy as np
import pytest

from sans_reduction.io import (
    REDUCTION_SNAPSHOT_FORMAT_VERSION,
    write_reduction_snapshot,
)
from sans_reduction.models import Scan
from sans_reduction.reduction import (
    MaskDefinition,
    MaskRegion,
    ReductionConfig,
    ReductionInputs,
    ResolvedAbsoluteCalibration,
    reduce_scan,
)


def make_result(
        *,
        with_empty_cell=False,
        with_transmission=False,
        absolute_factor=None,
):
    scan = Scan(
        scan_id="sample_001",
        source_file="sample_001.txt",
        end_time=datetime(
            2026, 7, 22, 12, 0, 0,
            tzinfo=timezone(timedelta(hours=8)),
        ),
        motor_positions=(500, 0),
        count_time=1_800,
        monitor_counts=500_000,
        parameters={"Sample": "Ag"},
        detector_data=np.arange(1, 17, dtype=np.int64).reshape(4, 4),
        processing_info={"parser": "ascii"},
    )
    absolute_calibration = None
    if absolute_factor is not None:
        absolute_calibration = ResolvedAbsoluteCalibration(
            scale_factor=absolute_factor,
            measured_incident_intensity=1_000.0,
            incident_intensity=1_000.0,
            incident_intensity_standard_uncertainty=10.0,
            relative_scale_uncertainty=0.01,
            statistical_relative_uncertainty=0.01,
            attenuator_transmission=1.0,
            attenuator_relative_standard_uncertainty=0.0,
            reference_solid_angle_sr=0.004,
            direct_scan_id="air_direct",
            direct_source_file="air_direct.txt",
            normalization_mode="none",
            normalization_reference_target=None,
            normalization_reference_value=None,
            normalization_scale_factor=1.0,
            direct_raw_integral=1_000.0,
            roi_mask=np.ones((4, 4), dtype=np.bool_),
            threshold_ratio=0.3,
            morphology_size=2,
            smoothing_sigma_pixels=0.5,
            roi_dilation_iterations=2,
        )
    apply_transmission = with_transmission or absolute_factor is not None
    config = ReductionConfig(
        wavelength_angstrom=6.0,
        detector_distance_mm=1_500.0,
        beam_center_x_pixel=1.5,
        beam_center_y_pixel=1.5,
        q_bin_count=2,
        q_binning="linear",
        normalization_mode="monitor",
        apply_transmission=apply_transmission,
        subtract_empty_cell=with_empty_cell,
        sample_transmission=(
            0.5
            if with_transmission
            else (1.0 if absolute_factor is not None else None)
        ),
        empty_cell_transmission=(
            0.8
            if apply_transmission and with_empty_cell
            else None
        ),
        sample_transmission_relative_uncertainty=(
            0.0 if apply_transmission else None
        ),
        empty_cell_transmission_relative_uncertainty=(
            0.0 if apply_transmission and with_empty_cell else None
        ),
        apply_thickness=absolute_factor is not None,
        sample_thickness_mm=(1.0 if absolute_factor is not None else None),
        apply_absolute_calibration=absolute_factor is not None,
    )
    empty_cell = None
    if with_empty_cell:
        empty_cell = Scan(
            scan_id="empty_001",
            source_file="empty_001.txt",
            motor_positions=(500, 0),
            count_time=900,
            monitor_counts=250_000,
            detector_data=np.full((4, 4), 2, dtype=np.int64),
        )
    return reduce_scan(
        ReductionInputs(scan, empty_cell_scattering=empty_cell),
        config,
        metadata={"operator": "tester"},
        absolute_calibration=absolute_calibration,
    )


def make_source_files(tmp_path):
    raw_path = tmp_path / "sample_001.txt"
    config_path = tmp_path / "config.yaml"
    raw_path.write_text("# raw\n1,2\n3,4\n", encoding="utf-8")
    config_path.write_text(
        "pixel_size_x_mm: 5.0\n"
        "pixel_size_y_mm: 5.0\n"
        "detector_distance_offset_mm: 1000.0\n",
        encoding="utf-8",
    )
    return raw_path, config_path


def read_json_dataset(archive, path):
    return json.loads(archive[path].asstr()[()])


def test_snapshot_records_absolute_calibration_arrays_and_diagnostics(tmp_path):
    result = make_result(absolute_factor=2.5)
    raw_path, config_path = make_source_files(tmp_path)
    output_path = tmp_path / "absolute.h5"

    write_reduction_snapshot(
        result,
        output_path,
        raw_input_path=raw_path,
        config_path=config_path,
    )

    with h5py.File(output_path, "r") as archive:
        np.testing.assert_allclose(
            archive["intermediate/absolute_calibrated_intensity"][:],
            result.reduced_intensity,
        )
        np.testing.assert_allclose(
            archive["intermediate/absolute_calibrated_variance"][:],
            result.reduced_variance,
        )
        metadata = read_json_dataset(
            archive,
            "intermediate/absolute_calibration_json",
        )
        assert metadata["method"] == "direct_beam_i0"
        assert metadata["scale_factor"] == pytest.approx(2.5)
        np.testing.assert_array_equal(
            archive["intermediate/absolute_calibration_roi_mask"][:],
            np.ones((4, 4), dtype=np.bool_),
        )
        assert archive["result"].attrs["intensity_unit"] == "1/cm"


def test_snapshot_contains_inputs_config_intermediates_result_and_provenance(
        tmp_path
):
    result = make_result()
    raw_path, config_path = make_source_files(tmp_path)
    output_path = tmp_path / "snapshots" / "sample_001.h5"

    write_reduction_snapshot(
        result,
        output_path,
        raw_input_path=raw_path,
        config_path=config_path,
        command_line=["sans-reduce", "reduce", str(raw_path)],
    )

    with h5py.File(output_path, "r") as archive:
        assert archive.attrs["format"] == "carr-sans-reduction-snapshot"
        assert archive.attrs["format_version"] == (
            REDUCTION_SNAPSHOT_FORMAT_VERSION
        )
        assert archive.attrs["sample_scan_id"] == "sample_001"
        assert archive.attrs["reduction_completed_at"] == (
            result.completed_at.isoformat(timespec="seconds")
        )

        np.testing.assert_array_equal(
            archive["inputs/sample_scattering/detector_data"][:],
            result.sample_scan.detector_data,
        )
        scan_metadata = read_json_dataset(
            archive, "inputs/sample_scattering/scan_metadata_json"
        )
        assert scan_metadata["parameters"] == {"Sample": "Ag"}
        assert scan_metadata["monitor_counts"] == 500_000
        assert archive["inputs/empty_cell_scattering"].attrs[
            "role"
        ] == "background_empty_cell_scattering"
        assert not archive["inputs/empty_cell_scattering"].attrs[
            "provided"
        ]
        assert archive["inputs/empty_cell_scattering"].attrs[
            "subtraction_status"
        ] == "not_requested"
        assert archive["inputs/blocked_beam"].attrs[
            "subtraction_status"
        ] == "not_implemented"

        raw_document = archive["inputs/source_documents/raw_scan"]
        assert raw_document["text"].asstr()[()] == (
            raw_path.read_bytes().decode("utf-8")
        )
        assert raw_document.attrs["sha256"] == hashlib.sha256(
            raw_path.read_bytes()
        ).hexdigest()
        assert archive[
            "inputs/source_documents/configuration/text"
        ].asstr()[()] == config_path.read_bytes().decode("utf-8")
        assert "user_config" not in archive["inputs/source_documents"]
        assert "instrument_config" not in archive["inputs/source_documents"]

        resolved_config = read_json_dataset(
            archive,
            "configuration/resolved_reduction_config_json",
        )
        assert resolved_config["wavelength_angstrom"] == 6.0
        assert read_json_dataset(
            archive,
            "configuration/resolved_mask_definition_json",
        ) is None
        np.testing.assert_allclose(
            archive["intermediate/raw_counts"][:], result.raw_counts
        )
        np.testing.assert_allclose(
            archive["intermediate/raw_variance"][:], result.raw_variance
        )
        np.testing.assert_allclose(
            archive["intermediate/normalized_intensity"][:],
            result.normalization.intensity,
        )
        np.testing.assert_allclose(
            archive["intermediate/normalized_variance"][:],
            result.normalization.variance,
        )
        np.testing.assert_allclose(
            archive["intermediate/solid_angle_sr"][:],
            result.solid_angle_correction.solid_angle_sr,
        )
        assert archive["intermediate/solid_angle_sr"].attrs["unit"] == "sr"
        np.testing.assert_allclose(
            archive[
                "intermediate/relative_solid_angle_correction_factor"
            ][:],
            result.solid_angle_correction.relative_correction_factor,
        )
        assert archive[
            "intermediate/relative_solid_angle_correction_factor"
        ].attrs["unit"] == "1"
        np.testing.assert_allclose(
            archive["intermediate/solid_angle_corrected_intensity"][:],
            result.solid_angle_correction.intensity,
        )
        np.testing.assert_allclose(
            archive["intermediate/solid_angle_corrected_variance"][:],
            result.solid_angle_correction.variance,
        )
        solid_angle_metadata = read_json_dataset(
            archive,
            "intermediate/solid_angle_correction_json",
        )
        assert solid_angle_metadata["status"] == "always_applied"
        assert solid_angle_metadata["mode"] == "relative_to_beam_axis"
        assert solid_angle_metadata["solid_angle_unit"] == "sr"
        assert solid_angle_metadata[
            "reference_solid_angle_sr"
        ] == result.solid_angle_correction.reference_solid_angle_sr
        assert solid_angle_metadata["output_intensity_unit"] == (
            "counts_per_million_monitor"
        )
        assert (
            "transmission_corrected_intensity"
            not in archive["intermediate"]
        )
        np.testing.assert_allclose(
            archive["intermediate/reduced_intensity"][:],
            result.reduced_intensity,
        )
        np.testing.assert_allclose(
            archive["intermediate/reduced_variance"][:],
            result.reduced_variance,
        )
        np.testing.assert_array_equal(
            archive["intermediate/configured_valid_pixel_mask"][:],
            result.configured_valid_pixel_mask,
        )
        assert archive[
            "intermediate/configured_valid_pixel_mask"
        ].attrs["semantics"] == "true_is_valid"
        np.testing.assert_array_equal(
            archive["intermediate/beamstop_shadow_mask"][:],
            np.zeros(result.valid_pixel_mask.shape, dtype=np.bool_),
        )
        assert archive["intermediate/beamstop_shadow_mask"].attrs[
            "semantics"
        ] == "true_is_beamstop_shadow"
        assert read_json_dataset(
            archive,
            "intermediate/beamstop_detection_json",
        ) is None
        np.testing.assert_array_equal(
            archive["intermediate/valid_pixel_mask"][:],
            result.valid_pixel_mask,
        )
        assert archive["intermediate/valid_pixel_mask"].attrs[
            "semantics"
        ] == "true_is_valid"
        np.testing.assert_allclose(
            archive["intermediate/q_map"][:], result.q_map
        )
        np.testing.assert_allclose(
            archive["intermediate/q_bin_edges"][:], result.q_bin_edges
        )
        np.testing.assert_allclose(
            archive["result/q"][:], result.iq_curve.q
        )
        np.testing.assert_allclose(
            archive["result/intensity"][:], result.iq_curve.intensity
        )
        np.testing.assert_allclose(
            archive["result/uncertainty"][:], result.iq_curve.uncertainty
        )
        np.testing.assert_array_equal(
            archive["result/n_pixels"][:], result.iq_curve.n_pixels
        )
        assert archive["result"].attrs["q_unit"] == "1/angstrom"
        assert read_json_dataset(
            archive, "provenance/reduction_provenance_json"
        )["operator"] == "tester"
        assert read_json_dataset(
            archive, "provenance/command_line_json"
        )[:2] == ["sans-reduce", "reduce"]


def test_snapshot_archives_applied_empty_cell_subtraction(tmp_path):
    result = make_result(with_empty_cell=True)
    raw_path, config_path = make_source_files(tmp_path)
    empty_cell_path = tmp_path / "empty_001.txt"
    empty_cell_path.write_text(
        "# monitor counts = 250000\n2,2\n2,2\n",
        encoding="utf-8",
    )
    output_path = tmp_path / "sample_with_empty.h5"

    write_reduction_snapshot(
        result,
        output_path,
        raw_input_path=raw_path,
        empty_cell_input_path=empty_cell_path,
        config_path=config_path,
    )

    with h5py.File(output_path, "r") as archive:
        empty_group = archive["inputs/empty_cell_scattering"]
        assert empty_group.attrs["provided"]
        assert empty_group.attrs["subtraction_status"] == "applied"
        assert empty_group.attrs["role"] == (
            "background_empty_cell_scattering"
        )
        np.testing.assert_array_equal(
            empty_group["detector_data"][:],
            result.empty_cell_scan.detector_data,
        )
        assert archive[
            "inputs/source_documents/empty_cell_scan/text"
        ].asstr()[()] == empty_cell_path.read_bytes().decode("utf-8")
        np.testing.assert_allclose(
            archive["intermediate/empty_cell_normalized_intensity"][:],
            result.empty_cell_normalization.intensity,
        )
        np.testing.assert_allclose(
            archive["intermediate/empty_cell_normalized_variance"][:],
            result.empty_cell_normalization.variance,
        )
        np.testing.assert_allclose(
            archive[
                "intermediate/"
                "empty_cell_solid_angle_corrected_intensity"
            ][:],
            result.empty_cell_solid_angle_correction.intensity,
        )
        np.testing.assert_allclose(
            archive[
                "intermediate/"
                "empty_cell_solid_angle_corrected_variance"
            ][:],
            result.empty_cell_solid_angle_correction.variance,
        )
        np.testing.assert_allclose(
            archive["intermediate/reduced_intensity"][:],
            result.reduced_intensity,
        )
        provenance = read_json_dataset(
            archive,
            "provenance/reduction_provenance_json",
        )
        assert provenance["reference_subtraction"][
            "empty_cell_status"
        ] == "applied"


def test_snapshot_archives_transmission_correction_intermediates(tmp_path):
    result = make_result(
        with_empty_cell=True,
        with_transmission=True,
    )
    output_path = tmp_path / "transmission_corrected.h5"

    write_reduction_snapshot(result, output_path)

    with h5py.File(output_path, "r") as archive:
        np.testing.assert_allclose(
            archive[
                "intermediate/transmission_corrected_intensity"
            ][:],
            result.transmission_correction.intensity,
        )
        np.testing.assert_allclose(
            archive[
                "intermediate/transmission_corrected_variance"
            ][:],
            result.transmission_correction.variance,
        )
        np.testing.assert_allclose(
            archive[
                "intermediate/"
                "empty_cell_transmission_corrected_intensity"
            ][:],
            result.empty_cell_transmission_correction.intensity,
        )
        np.testing.assert_allclose(
            archive[
                "intermediate/"
                "empty_cell_transmission_corrected_variance"
            ][:],
            result.empty_cell_transmission_correction.variance,
        )
        sample_correction = read_json_dataset(
            archive,
            "intermediate/transmission_correction_json",
        )
        assert sample_correction["transmission"] == 0.5
        assert sample_correction["correction_factor"] == 2.0
        empty_correction = read_json_dataset(
            archive,
            "intermediate/empty_cell_transmission_correction_json",
        )
        assert empty_correction["transmission"] == 0.8
        assert empty_correction["correction_factor"] == 1.25


def test_snapshot_archives_mask_source_and_resolved_matrix(tmp_path):
    mask_definition = MaskDefinition(
        detector_shape=(4, 4),
        regions=(
            MaskRegion(
                name="top-left",
                type="rectangle",
                x_range=(0, 0),
                y_range=(0, 0),
            ),
        ),
    )
    valid_pixel_mask = np.ones((4, 4), dtype=bool)
    valid_pixel_mask[0, 0] = False
    scan = Scan(
        scan_id="masked",
        motor_positions=(500, 0),
        count_time=1,
        monitor_counts=1,
        detector_data=np.ones((4, 4), dtype=np.int64),
    )
    config = ReductionConfig(
        wavelength_angstrom=6.0,
        detector_distance_mm=1_500.0,
        beam_center_x_pixel=1.5,
        beam_center_y_pixel=1.5,
        q_bin_count=2,
        q_binning="linear",
        normalization_mode="none",
    )
    result = reduce_scan(
        ReductionInputs(
            scan,
            valid_pixel_mask=valid_pixel_mask,
        ),
        config,
    )
    mask_path = tmp_path / "mask.yaml"
    mask_path.write_text(
        "format: carr-sans-mask\n"
        "version: 1\n"
        "detector_shape: [4, 4]\n"
        "regions:\n"
        "  - name: top-left\n"
        "    type: rectangle\n"
        "    x_range: [0, 0]\n"
        "    y_range: [0, 0]\n",
        encoding="utf-8",
    )
    output_path = tmp_path / "masked.h5"

    write_reduction_snapshot(
        result,
        output_path,
        mask_input_path=mask_path,
        mask_definition=mask_definition,
    )

    with h5py.File(output_path, "r") as archive:
        document = archive["inputs/source_documents/mask"]
        assert document.attrs["provided"]
        assert document["text"].asstr()[()] == (
            mask_path.read_bytes().decode("utf-8")
        )
        np.testing.assert_array_equal(
            archive["intermediate/valid_pixel_mask"][:],
            valid_pixel_mask,
        )
        resolved_mask = read_json_dataset(
            archive,
            "configuration/resolved_mask_definition_json",
        )
        assert resolved_mask == mask_definition.to_dict()


def test_snapshot_separates_configured_beamstop_and_final_masks(tmp_path):
    shape = (64, 64)
    center = (31.5, 31.5)
    y_indices, x_indices = np.indices(shape, dtype=np.float64)
    distance = np.hypot(
        x_indices - center[0],
        y_indices - center[1],
    )
    counts = np.full(shape, 100, dtype=np.int64)
    counts[distance <= 5.5] = 2
    configured_mask = np.ones(shape, dtype=np.bool_)
    configured_mask[:, 5] = False
    scan = Scan(
        scan_id="beamstop",
        motor_positions=(500, 0),
        count_time=1,
        monitor_counts=1,
        detector_data=counts,
    )
    config = ReductionConfig(
        wavelength_angstrom=6.0,
        detector_distance_mm=1_500.0,
        beam_center_x_pixel=center[0],
        beam_center_y_pixel=center[1],
        q_bin_count=4,
        q_binning="linear",
        normalization_mode="none",
        auto_mask_beamstop=True,
    )
    result = reduce_scan(
        ReductionInputs(
            scan,
            valid_pixel_mask=configured_mask,
        ),
        config,
    )
    output_path = tmp_path / "beamstop.h5"

    write_reduction_snapshot(result, output_path)

    with h5py.File(output_path, "r") as archive:
        np.testing.assert_array_equal(
            archive["intermediate/configured_valid_pixel_mask"][:],
            configured_mask,
        )
        np.testing.assert_array_equal(
            archive["intermediate/beamstop_shadow_mask"][:],
            result.beamstop_detection.beamstop_mask,
        )
        np.testing.assert_array_equal(
            archive["intermediate/valid_pixel_mask"][:],
            result.valid_pixel_mask,
        )
        detection = read_json_dataset(
            archive,
            "intermediate/beamstop_detection_json",
        )
        assert detection["method"] == "adaptive_central_dark_component"
        assert detection["masked_pixel_count"] == int(
            np.count_nonzero(
                archive["intermediate/beamstop_shadow_mask"][:]
            )
        )


def test_snapshot_allows_omitted_source_documents_for_library_use(tmp_path):
    output_path = tmp_path / "sample.h5"
    write_reduction_snapshot(make_result(), output_path)

    with h5py.File(output_path, "r") as archive:
        assert not archive[
            "inputs/source_documents/raw_scan"
        ].attrs["provided"]


def test_snapshot_refuses_overwrite_by_default(tmp_path):
    output_path = tmp_path / "sample.h5"
    write_reduction_snapshot(make_result(), output_path)
    with pytest.raises(FileExistsError, match="overwrite=True"):
        write_reduction_snapshot(make_result(), output_path)
    write_reduction_snapshot(make_result(), output_path, overwrite=True)
    assert output_path.is_file()


def test_snapshot_validates_result_path_and_source_files(tmp_path):
    result = make_result()
    with pytest.raises(TypeError, match="ReductionResult"):
        write_reduction_snapshot(object(), tmp_path / "sample.h5")
    with pytest.raises(ValueError, match=".h5"):
        write_reduction_snapshot(result, tmp_path / "sample.json")
    with pytest.raises(FileNotFoundError, match="Source document"):
        write_reduction_snapshot(
            result,
            tmp_path / "sample.h5",
            raw_input_path=tmp_path / "missing.txt",
        )
    mismatched_definition = MaskDefinition(
        detector_shape=(4, 4),
        regions=(
            MaskRegion(
                name="top-left",
                type="rectangle",
                x_range=(0, 0),
                y_range=(0, 0),
            ),
        ),
    )
    with pytest.raises(ValueError, match="does not match"):
        write_reduction_snapshot(
            result,
            tmp_path / "sample.h5",
            mask_definition=mismatched_definition,
        )
