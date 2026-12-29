"""Detector efficiency corrections, pixel selection and input provenance."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path

import h5py
import numpy as np
import pytest
import yaml

from sans_reduction.app import BatchRequest, BatchRunner
from sans_reduction.app.tasks import apply_calibration, freeze_task, run_calibration, validate_task
from sans_reduction.calibration import calculate_transmission
from sans_reduction.calibration.direct_center import calibrate_direct_center
from sans_reduction.calibration.preprocessing import prepare_calibration_data
from sans_reduction.io import (
    read_instrument_config, read_iq_curve, read_sensitivity_map,
    write_reduction_snapshot,
)
from sans_reduction.io.task_config import read_settings, write_settings
from sans_reduction.reduction import (
    ReductionInputs, SensitivityMap, apply_sensitivity_correction, reduce_scan,
    resolve_absolute_calibration,
)
from test_batch_cli import enable_absolute_calibration, make_workflow_files
from test_pipeline import make_config, make_scan, make_absolute_calibration
from test_tasks import ready_task


def test_rowcol_calibration_preserves_detector_order_and_exclusions():
    instrument = read_instrument_config(
        Path(__file__).resolve().parents[1] / "config" / "carr-sans-30m.yaml"
    )
    path = Path(instrument.sensitivity_file)
    assert path.name == "C_rowcol.mask"
    lines = path.read_bytes().decode("ascii").splitlines()
    assert len(lines) == 128 and all(len(row.split()) == 128 for row in lines)
    calibration = read_sensitivity_map(path)
    valid = np.zeros(instrument.detector_shape, dtype=bool)
    valid[1:127, :120] = True
    np.testing.assert_array_equal(calibration.valid_pixel_mask, valid)
    assert calibration.coefficients[1, 0] == 1.0196112080
    assert calibration.coefficients[126, 119] == 0.9071645384
    assert np.isnan(calibration.coefficients[~valid]).all()
    assert np.mean(1 / calibration.coefficients[valid]) == pytest.approx(1, abs=1e-10)


def test_net_scattering_pixel_variance_and_correlated_scales():
    counts = np.array([[2, 10, 13], [8, 9, 20]])
    empty = np.array([[4, 2, 5], [9, 1, 6]])
    fixed = np.array([[True, True, False], [True, True, True]])
    coefficients = np.array([[2., 0.8, 1.1], [1.2, 0.7, np.nan]])
    calibration = SensitivityMap(coefficients)
    coefficients.fill(99.)
    inputs = ReductionInputs(
        make_scan(detector_data=counts, monitor_counts=500_000),
        make_scan(scan_id="empty", detector_data=empty, monitor_counts=250_000),
        valid_pixel_mask=fixed, sensitivity_map=calibration,
    )
    config = make_config(
        normalization_mode="monitor", detector_distance_mm=10.,
        pixel_size_x_mm=1., pixel_size_y_mm=1.,
        beam_center_x_pixel=0., beam_center_y_pixel=0.,
        apply_sensitivity=True, subtract_empty_cell=True, apply_transmission=True,
        sample_transmission=0.8, empty_cell_transmission=0.9,
        sample_transmission_relative_uncertainty=0.02,
        empty_cell_transmission_relative_uncertainty=0.03,
        apply_thickness=True, sample_thickness_mm=2.,
    )
    result = reduce_scan(inputs, config)
    sec = np.sqrt(1 + np.array([[0, 1, 4], [1, 2, 5]]) / 100)
    exponent = (1 + sec) / 2
    factor = np.array([[2., 0.8, 1.1], [1.2, 0.7, 1.]])
    a = 2 * sec**3 * factor / 0.8**exponent
    b = 4 * sec**3 * factor / 0.9**exponent
    net = a * counts - b * empty
    variance = a**2 * counts + b**2 * empty
    stage = result.sensitivity_correction
    np.testing.assert_allclose(stage.intensity, counts * factor)
    np.testing.assert_allclose(stage.variance, counts * factor**2)
    np.testing.assert_allclose(result.empty_cell_sensitivity_correction.intensity, empty * factor)
    np.testing.assert_allclose(result.empty_cell_sensitivity_correction.variance, empty * factor**2)
    np.testing.assert_allclose(result.normalization.intensity, 2 * counts * factor)
    np.testing.assert_allclose(result.normalization.variance, 4 * counts * factor**2)
    np.testing.assert_allclose(result.empty_cell_normalization.intensity, 4 * empty * factor)
    np.testing.assert_allclose(result.empty_cell_normalization.variance, 16 * empty * factor**2)
    assert result.reduced_intensity[0, 0] < 0
    assert stage.intensity_unit == "counts"
    np.testing.assert_array_equal(result.raw_variance, counts)
    np.testing.assert_allclose(result.reduced_intensity, net / 2)
    np.testing.assert_allclose(result.reduced_variance, variance / 4)
    np.testing.assert_array_equal(result.raw_counts, counts)
    np.testing.assert_array_equal(result.configured_valid_pixel_mask, fixed)
    np.testing.assert_array_equal(result.valid_pixel_mask, [[1, 1, 0], [1, 1, 0]])
    assert result.q_range.auto_q_max_inv_angstrom == pytest.approx(
        4 * np.pi / 5 * np.sin(np.arctan(np.sqrt(2) / 10) / 2)
    )
    curve = result.iq_curve
    assert curve.intensity_unit == "counts_per_million_monitor_per_mm"
    np.testing.assert_array_equal(curve.n_pixels, [1, 3])
    for i, indices in enumerate(([0], [1, 3, 4])):
        sample_mean = np.mean((a * counts).flat[indices]) / 2
        empty_mean = np.mean((b * empty).flat[indices]) / 2
        expected_variance = (
            np.sum(variance.flat[indices]) / (2 * len(indices))**2
            + sample_mean**2 * (1 / 500_000 + 0.02**2)
            + empty_mean**2 * (1 / 250_000 + 0.03**2)
        )
        assert curve.intensity[i] == pytest.approx(sample_mean - empty_mean)
        assert curve.uncertainty[i] == pytest.approx(np.sqrt(expected_variance))
    for array in (stage.intensity, stage.variance, calibration.coefficients,
                  calibration.valid_pixel_mask, calibration.correction_factor):
        assert not array.flags.writeable
    with pytest.raises(ValueError, match="q_max_inv_angstrom"):
        reduce_scan(inputs, replace(config, q_max_inv_angstrom=0.26))


def test_sensitivity_before_absolute_scale_without_empty_cell():
    calibration = SensitivityMap(np.full((4, 4), 0.75))
    inputs = ReductionInputs(make_scan(), sensitivity_map=calibration)
    config = make_config(apply_sensitivity=True, apply_transmission=True, sample_transmission=1.,
                         sample_transmission_relative_uncertainty=0.,
                         apply_thickness=True, sample_thickness_mm=2., apply_absolute_calibration=True)
    direct = make_absolute_calibration(2.5)
    with pytest.raises(ValueError, match="I0"):
        reduce_scan(inputs, config, absolute_calibration=direct)
    result = reduce_scan(inputs, config, absolute_calibration=replace(direct, sensitivity_map=calibration))
    y, x = np.indices((4, 4))
    r2 = (x - 1.5)**2 + (y - 1.5)**2
    scale = (1 + r2 * (5 / 1500)**2)**1.5 * 0.75 / 2 * 2.5
    np.testing.assert_allclose(result.reduced_intensity, 10 * scale)
    np.testing.assert_allclose(result.reduced_variance, 10 * scale**2)
    assert result.iq_curve.intensity_unit == "1/cm"


def test_sensitivity_intersects_fixed_and_beamstop_masks():
    y, x = np.indices((64, 64))
    shadow = np.hypot(x - 31.5, y - 31.5) <= 5.5
    fixed = x != 3
    result = reduce_scan(
        ReductionInputs(
            make_scan(detector_data=np.where(shadow, 3, 120)),
            valid_pixel_mask=fixed,
            sensitivity_map=SensitivityMap(np.where(y == 5, np.nan, 0.9)),
        ),
        make_config(auto_mask_beamstop=True, apply_sensitivity=True,
                    beam_center_x_pixel=31.5, beam_center_y_pixel=31.5),
    )
    expected = fixed & (y != 5) & ~result.beamstop_detection.beamstop_mask
    np.testing.assert_array_equal(result.valid_pixel_mask, expected)
    assert not result.valid_pixel_mask[shadow].any()
    assert result.iq_curve.n_pixels.sum() == expected.sum()


@pytest.mark.parametrize("text", [
    "", "1 2\n3", "not-a-number", "1,2", "1 0", "1 -1", "1 inf", "nan nan", "中文",
])
def test_invalid_matrix_file(tmp_path, text):
    path = tmp_path / "bad.mask"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="bad.mask"):
        read_sensitivity_map(path)


def test_reject_inconsistent_and_unsafe_correction_inputs():
    with pytest.raises(ValueError, match="apply_sensitivity"):
        reduce_scan(ReductionInputs(make_scan()), make_config(apply_sensitivity=True))
    with pytest.raises(ValueError, match="apply_sensitivity"):
        reduce_scan(ReductionInputs(make_scan(), sensitivity_map=SensitivityMap(np.ones((4, 4)))),
                    make_config())
    with pytest.raises(ValueError, match="shape"):
        ReductionInputs(make_scan(), sensitivity_map=SensitivityMap(np.ones((1, 4))))
    with pytest.raises(TypeError, match="numeric"):
        SensitivityMap(np.ones((4, 4), dtype=bool))
    with pytest.raises(ValueError, match="every pixel"):
        SensitivityMap(np.array([[np.nan, 1.]])).combine_mask(np.array([[True, False]]))
    for signal, factor in ((-1, 1), (np.nan, 1), (1, 1e200)):
        with pytest.raises(ValueError):
            apply_sensitivity_correction(
                np.array([[signal]]), sensitivity_map=SensitivityMap(np.array([[factor]])),
            )


def test_workflow_preflight_and_snapshot(tmp_path):
    paths = make_workflow_files(tmp_path, batch_extra="apply_sensitivity: true\nsubtract_empty_cell: true\n")
    enable_absolute_calibration(paths[1])
    output = tmp_path / "out"
    runner = BatchRunner(BatchRequest(*paths, output_dir=output))
    with pytest.raises(ValueError, match="sensitivity_file"):
        runner.preflight()
    instrument = yaml.safe_load(paths[0].read_text(encoding="utf-8"))
    instrument["detector"]["sensitivity_file"] = "test.mask"
    paths[0].write_text(yaml.safe_dump(instrument), encoding="utf-8")
    path = tmp_path / "test.mask"
    with pytest.raises(FileNotFoundError):
        runner.preflight()
    path.write_text("1 2", encoding="ascii")
    with pytest.raises(ValueError, match="shape"):
        runner.preflight()
    assert not output.exists()
    matrix = np.full((16, 16), 1.2)
    matrix[15, :] = np.nan
    np.savetxt(path, matrix)
    outcome = runner.run().outcomes[0]
    result = outcome.result
    assert result.absolute_calibration.calibration.sensitivity_map is result.sensitivity_correction.sensitivity_map
    for role in ("sample", "empty_cell"):
        transmission = result.provenance["transmission_measurements"][role]
        assert transmission["processing"]["sensitivity_correction"]["source_file"] == str(path)
        integrals = transmission["integrals"]
        assert integrals["direct_normalized"] == pytest.approx(1.2 * integrals["direct_raw_counts"])
        assert integrals["transmitted_normalized"] == pytest.approx(1.2 * integrals["transmitted_raw_counts"])
    with h5py.File(outcome.snapshot_output) as archive:
        source = archive["inputs/source_documents/groups/sensitivity/0000"]
        assert source.attrs["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert source["text"][()] == path.read_bytes()
        metadata = json.loads(archive["provenance/reduction_provenance_json"][()])
        assert metadata["sensitivity_correction"]["source_sha256"] == source.attrs["sha256"]
        intermediate = archive["intermediate"]
        np.testing.assert_array_equal(intermediate["sensitivity_coefficients"][()], matrix)
        np.testing.assert_array_equal(intermediate["sensitivity_valid_pixel_mask"][()], np.isfinite(matrix))
        assert intermediate["configured_valid_pixel_mask"][()].sum() == 255
        assert intermediate["valid_pixel_mask"][()].sum() == 239
        for name in ("intensity", "variance"):
            np.testing.assert_array_equal(intermediate[f"sensitivity_corrected_{name}"][()],
                                          getattr(result.sensitivity_correction, name))
            np.testing.assert_array_equal(intermediate[f"empty_cell_sensitivity_corrected_{name}"][()],
                                          getattr(result.empty_cell_sensitivity_correction, name))
    curve = read_iq_curve(outcome.snapshot_output)
    assert curve.n_pixels.sum() == 239
    np.testing.assert_allclose(np.loadtxt(outcome.user_output, skiprows=3),
                               np.column_stack((curve.q, curve.intensity, curve.uncertainty)), rtol=1e-9)
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="Source changed"):
        write_reduction_snapshot(result, tmp_path / "changed.h5")
    assert not (tmp_path / "changed.h5").exists()


def test_task_settings_rebase_and_verify_sensitivity_file(tmp_path):
    task = ready_task(tmp_path)
    path = tmp_path / "test.mask"
    profile = replace(task.profile, sensitivity_file=str(path))
    task = replace(task, profile=profile)
    assert str(path) not in dict(freeze_task(task).source_hashes)
    task = replace(task, options=replace(task.options, apply_sensitivity=True))
    assert validate_task(task)[0].field == "sensitivity_file"
    np.savetxt(path, np.full((16, 16), 1.5))
    settings = write_settings(profile, task.options, tmp_path / "sub" / "settings.yaml")
    assert yaml.safe_load(settings.read_text(encoding="utf-8"))["instrument"]["sensitivity_file"] == "../test.mask"
    saved_profile, saved_options = read_settings(settings)
    assert saved_options.apply_sensitivity
    assert saved_profile.sensitivity_file == str(path)
    assert "探测器效率" in validate_task(task)[0].message
    row = task.measurements[0]
    center = run_calibration(task, row, "direct_center", paths=(tmp_path / "beam.txt",), roi=(3, 12, 3, 12))
    task = apply_calibration(task, center, (row.id,))
    assert not validate_task(task)
    assert validate_task(replace(task, options=replace(task.options, apply_sensitivity=False)))
    snapshot = freeze_task(task)
    assert dict(snapshot.source_hashes)[str(path)] == hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_bytes(path.read_bytes() + b"\n")
    assert "标定输入已变化" in validate_task(task)[0].message
    with pytest.raises(ValueError, match="变化"):
        BatchRunner(BatchRequest(snapshot=snapshot, output_dir=tmp_path / "out")).preflight()


def test_weighted_centroid_and_poisson_error():
    counts = np.zeros((6, 7))
    counts[2, 2], counts[2, 4], counts[1, 1] = 30, 10, 800
    c = np.ones_like(counts)
    c[2, 4], c[1, 1] = 3., np.nan
    center = calibrate_direct_center(make_scan(detector_data=counts),
                                     sensitivity_map=SensitivityMap(c), roi=(1, 5, 1, 4))
    assert center.total_counts == 40
    assert center.corrected_total_counts == 60
    assert center.beam_center_x_pixel == 3
    assert center.beam_center_y_pixel == 2
    assert center.standard_error_x_pixel == pytest.approx(np.sqrt(30 + 10 * 9) / 60)
    assert center.standard_error_y_pixel == 0
    assert center.to_mapping()["processing"]["sensitivity_correction"]["excluded_pixel_count"] == 1


def test_transmission_and_i0_use_corrected_beam_and_weighted_variance():
    direct = np.zeros((16, 16))
    transmitted = np.zeros_like(direct)
    direct[5:10, 5:10] = 100
    transmitted[5:10, 5:10] = 40
    transmitted[7, 7] = 90
    direct[0:3, 0:3] = 1000
    c = np.ones_like(direct)
    c[0:3, 0:3] = 0.01
    c[7, 7], c[6, 6] = 1.5, np.nan
    calibration = SensitivityMap(c)
    air = make_scan(detector_data=direct, monitor_counts=500_000)
    sample = make_scan(detector_data=transmitted, monitor_counts=250_000)
    settings = dict(sensitivity_map=calibration, normalization_mode="monitor",
                    morphology_size=1, smoothing_sigma_pixels=0, roi_dilation_iterations=0)
    t = calculate_transmission(air, sample, **settings)
    assert t.roi_mask[7, 7] and not t.roi_mask[6, 6] and not t.roi_mask[1, 1]
    assert t.direct_max_count == 150
    weights = c[t.roi_mask]
    d, s = direct[t.roi_mask], transmitted[t.roi_mask]
    direct_var = (d * weights**2).sum() / (d * weights).sum()**2
    sample_var = (s * weights**2).sum() / (s * weights).sum()**2
    assert t.direct_raw_integral == d.sum()
    assert t.transmitted_raw_integral == s.sum()
    assert t.direct_normalized_integral == 2 * (d * weights).sum()
    assert t.transmitted_normalized_integral == 4 * (s * weights).sum()
    assert t.transmission == pytest.approx(2 * (s * weights).sum() / (d * weights).sum())
    assert t.relative_statistical_uncertainty == pytest.approx(
        np.sqrt(direct_var + sample_var + 1 / 500_000 + 1 / 250_000)
    )
    assert t.independent_relative_uncertainty(shared_direct_reference=True) == pytest.approx(
        np.sqrt(sample_var + 1 / 250_000)
    )
    scale = resolve_absolute_calibration(
        air, detector_distance_mm=1000., pixel_size_x_mm=5., pixel_size_y_mm=5.,
        attenuator_transmission=0.5, attenuator_relative_standard_uncertainty=0.01,
        transmission_reference_is_shared=True, **settings,
    )
    assert scale.direct_raw_integral == d.sum()
    assert scale.incident_intensity == 4 * (d * weights).sum()
    assert scale.statistical_relative_uncertainty == pytest.approx(
        np.sqrt(direct_var + 1 / 500_000 + 0.01**2)
    )
    assert scale.relative_scale_uncertainty == 0.01
    np.testing.assert_array_equal(air.detector_data, direct)


def test_ring_preparation_corrects_each_scan_before_background_subtraction():
    c = np.full((16, 16), 1.2)
    c[0, 1] = np.nan
    fixed = np.ones_like(c, dtype=bool)
    fixed[1, 0] = False
    prepared = prepare_calibration_data(
        make_scan(detector_data=np.full_like(c, 5.), monitor_counts=500_000),
        empty_cell_scattering=make_scan(detector_data=np.full_like(c, 3.), monitor_counts=250_000),
        normalization_mode="monitor", valid_pixel_mask=fixed, sensitivity_map=SensitivityMap(c),
    )
    np.testing.assert_array_equal(prepared.valid_pixel_mask, fixed & np.isfinite(c))
    np.testing.assert_allclose(prepared.intensity[prepared.valid_pixel_mask], -2 * 1.2)
    assert prepared.intensity[0, 1] == -2


def test_ring_calibrations_use_the_selected_rowcol_file(tmp_path):
    from sans_reduction.app.tasks import import_legacy_instrument
    from sans_reduction.models.task import MeasurementDraft, TaskDraft
    from test_detector_distance_calibration import make_distance_ring_scan
    from test_tasks import scan_file

    instrument = Path(__file__).resolve().parents[1] / "config" / "carr-sans-30m.yaml"
    task = import_legacy_instrument(TaskDraft(), instrument)
    task = replace(task, options=replace(task.options, apply_sensitivity=True))
    raw = make_distance_ring_scan(wavelength_angstrom=5., pixel_size=(5.1, 5.1)).detector_data
    path = scan_file(tmp_path / "ring.txt", raw.astype(int))
    row = MeasurementDraft("ring", 1., 5., 8., sample_scattering=(path,))
    task = replace(task, measurements=(row,))
    center = run_calibration(task, row, "ring_center", paths=(path,))
    assert center.values == pytest.approx((63.4, 65.1), abs=0.15)
    task = apply_calibration(task, center, (row.id,))
    distance = run_calibration(task, task.measurements[0], "ring_distance", paths=(path,), d_spacing=58.38)
    assert distance.values[0] == pytest.approx(1500., abs=2.)
    for record in (center, distance):
        report = json.loads(record.report_json)
        assert report["format_version"] == 3
        assert report["processing"]["mask"]["valid_pixel_count"] == 14583
        assert report["processing"]["sensitivity_correction"]["source_file"] == task.profile.sensitivity_file
        assert task.profile.sensitivity_file in dict(record.sources)
    task = apply_calibration(task, distance, (row.id,))
    result = BatchRunner(BatchRequest(snapshot=freeze_task(task), output_dir=tmp_path / "out")).run()
    assert result.outcomes[0].result.iq_curve.n_pixels.sum() == 14583
