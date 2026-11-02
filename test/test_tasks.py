"""Independent task, calibration and persistence contract checks."""
from dataclasses import replace
import json
import numpy as np
import pytest

from sans_reduction.models.task import InstrumentProfile, MeasurementDraft, TaskDraft
from sans_reduction.app.tasks import run_calibration, apply_calibration, freeze_task, validate_task
from sans_reduction.app import BatchRequest, BatchRunner
from sans_reduction.io.task_config import read_settings, write_settings, read_mask, write_mask
from sans_reduction.reduction.mask import MaskDefinition, MaskRegion, compile_valid_pixel_mask
from sans_reduction.calibration.direct_center import calibrate_direct_center
from sans_reduction.models import Scan


def scan_file(path, data, dtz=500):
    path.write_text("# motor positions = %d,55\n# count time = 10\n# monitor counts = 1000\n################\n" % dtz
                    + "\n".join(",".join(str(v) for v in row) for row in data), encoding="utf-8")
    return str(path)


def ready_task(tmp_path):
    beam = np.zeros((16, 16), dtype=int)
    beam[6:9, 7:10] = 100
    path = scan_file(tmp_path / "beam.txt", beam)
    sample = scan_file(tmp_path / "sample.txt", np.ones((16, 16), dtype=int) * 10)
    row = MeasurementDraft("sample", 1., 6., 8., sample_scattering=(sample,))
    task = TaskDraft(InstrumentProfile((16, 16), 5., 5., "test specification", 0), measurements=(row,))
    task = replace(task, options=replace(task.options, normalization_mode="none", q_binning="linear", q_bin_count=8))
    center = run_calibration(task, row, "direct_center", paths=(path,), roi=(3, 12, 3, 12))
    task = apply_calibration(task, center, (row.id,))
    row = task.measurements[0]
    distance = run_calibration(task, row, "offset_plus_dtz", offset=1000., offset_source="mechanical reference")
    return apply_calibration(task, distance, (row.id,))


def test_centroid_poisson_error():
    data = np.zeros((5, 7))
    data[2, 2], data[2, 4] = 30, 10
    result = calibrate_direct_center(Scan("beam", detector_data=data), roi=(1, 5, 1, 3))
    assert result.beam_center_x_pixel == 2.5
    assert result.beam_center_y_pixel == 2
    assert result.standard_error_x_pixel == pytest.approx(np.sqrt(30) / 40)
    assert np.array_equal(data[2], [0, 0, 30, 0, 10, 0, 0])


def test_task_batch_without_yaml(tmp_path):
    task = ready_task(tmp_path)
    invalid = MeasurementDraft()
    snapshot = freeze_task(replace(task, measurements=(*task.measurements, invalid)), (task.measurements[0].id,))
    runner = BatchRunner(BatchRequest(snapshot=snapshot, output_dir=tmp_path / "out"))
    runner.preflight()
    assert not (tmp_path / "out").exists()
    report = runner.run()
    assert len(report.outcomes) == 1
    result = report.outcomes[0].result
    assert result.config.detector_distance_mm == 1500.
    assert result.config.beam_center_x_pixel == 8.
    assert report.outcomes[0].snapshot_output.exists()
    import hashlib
    import h5py
    from pathlib import Path
    outcome = report.outcomes[0]
    np.testing.assert_allclose(np.loadtxt(outcome.user_output, skiprows=3),
                               np.column_stack((result.iq_curve.q, result.iq_curve.intensity,
                                                result.iq_curve.uncertainty)), rtol=1e-9)
    with h5py.File(outcome.snapshot_output) as archive:
        document = archive["inputs/source_documents/groups/sample_scattering/0000"]
        content = Path(task.measurements[0].sample_scattering[0]).read_bytes()
        assert document.attrs["sha256"] == hashlib.sha256(content).hexdigest()
        assert document["text"][()].decode().encode() == content
        metadata = json.loads(archive["result/curve_metadata_json"][()])
        assert metadata["geometry"]["sample_detector_distance_mm"] == 1500.
        assert metadata["geometry"]["beam_center"]["dependencies"]["source_sha256"]


def test_dependency_and_file_changes(tmp_path):
    task = ready_task(tmp_path)
    assert not validate_task(task)
    row = replace(task.measurements[0], wavelength_angstrom=8., sample_thickness_mm=3.)
    assert not validate_task(replace(task, measurements=(row,)))
    changed = replace(task, mask=MaskDefinition((16, 16), (MaskRegion("edge", "edge", width_pixels=1),)))
    assert validate_task(changed)
    snapshot = freeze_task(task)
    from pathlib import Path
    Path(task.measurements[0].sample_scattering[0]).write_text("changed")
    with pytest.raises(ValueError, match="变化"):
        BatchRunner(BatchRequest(snapshot=snapshot, output_dir=tmp_path / "out")).run()


def test_settings_mask_round_trip(tmp_path):
    task = ready_task(tmp_path)
    path = write_settings(task.profile, task.options, tmp_path / "settings.yaml")
    assert read_settings(path) == (task.profile, task.options)
    mask = MaskDefinition((16, 16), (MaskRegion("bad", "rectangle", x_range=(2, 3), y_range=(5, 6)),))
    path = write_mask(mask, tmp_path / "mask.yaml")
    assert read_mask(path) == mask
    valid = compile_valid_pixel_mask(read_mask(path))
    assert not valid[5, 2] and valid[2, 5]
    with pytest.raises(FileExistsError):
        write_mask(mask, path)
    path.write_text("format: x\nformat: y\n", encoding="utf-8")
    with pytest.raises(Exception, match="duplicate"):
        read_mask(path)


def test_ring_workflow_and_distance_dependencies(tmp_path):
    from test_detector_distance_calibration import make_distance_ring_scan
    scan = make_distance_ring_scan(wavelength_angstrom=5.)
    path = scan_file(tmp_path / "ring.txt", scan.detector_data.astype(int))
    row = MeasurementDraft("ring", 1., 5., 8., sample_scattering=(path,))
    task = TaskDraft(InstrumentProfile((128, 128), 5., 5., "synthetic ring", 0), measurements=(row,))
    center = run_calibration(task, row, "ring_center", paths=(path,))
    assert center.values == pytest.approx((63.4, 65.1), abs=.15)
    task = apply_calibration(task, center, (row.id,))
    row = task.measurements[0]
    distance = run_calibration(task, row, "ring_distance", paths=(path,), d_spacing=58.38)
    assert distance.values[0] == pytest.approx(1500., abs=2.)
    task = apply_calibration(task, distance, (row.id,))
    assert not validate_task(task)
    row = task.measurements[0]
    assert validate_task(replace(task, measurements=(replace(row, wavelength_angstrom=6.),)))
    assert validate_task(replace(task, measurements=(replace(row, center=replace(center, id="new-center")),)))


def test_duplicate_outputs_and_partial_cancel(tmp_path):
    from sans_reduction.app import BatchCancelled
    task = ready_task(tmp_path)
    row = task.measurements[0]
    duplicate = replace(row, id="second")
    task = replace(task, measurements=(row, duplicate))
    request = BatchRequest(snapshot=freeze_task(task), output_dir=tmp_path / "out")
    with pytest.raises(ValueError, match="重复"):
        BatchRunner(request).preflight()
    task = replace(task, measurements=(row, replace(duplicate, sample_name="second")))
    cancel = []
    runner = BatchRunner(BatchRequest(snapshot=freeze_task(task), output_dir=tmp_path / "out"),
                         on_event=lambda event: cancel.append(True) if event.stage.value == "write" else None,
                         should_cancel=lambda: bool(cancel))
    with pytest.raises(BatchCancelled):
        runner.run()
    assert len(runner.outcomes) == 1
    assert runner.outcomes[0].user_output.exists()
    assert len(list((tmp_path / "out").glob("*.dat"))) == 1


def test_cli_file_adapter(tmp_path):
    from sans_reduction.cli import main
    task = ready_task(tmp_path)
    settings = write_settings(task.profile, task.options, tmp_path / "settings.yaml")
    args = ["reduce-files", "--settings", str(settings), "--sample-name", "cli",
            "--sample-scattering", task.measurements[0].sample_scattering[0],
            "--thickness", "1", "--wavelength", "6", "--aperture", "8",
            "--center-method", "direct_center", "--center-files", str(tmp_path / "beam.txt"),
            "--roi", "3", "12", "3", "12", "--distance-offset", "1000",
            "--offset-source", "known reference", "--output-dir", str(tmp_path / "cli-out")]
    assert main(args) == 0
    assert len(list((tmp_path / "cli-out").glob("*.dat"))) == 1


def test_task_result_matches_legacy_pipeline(tmp_path):
    from test_batch_cli import make_workflow_files
    from sans_reduction.app.tasks import import_legacy
    from sans_reduction.models.task import CalibrationRecord
    instrument_path, batch_path, sample_path = make_workflow_files(tmp_path)
    legacy = BatchRunner(BatchRequest(instrument_path, batch_path, sample_path,
                                     output_dir=tmp_path / "legacy")).run().outcomes[0].result
    task = import_legacy(instrument_path, batch_path, sample_path)
    from sans_reduction.app.tasks import mask_digest
    center = CalibrationRecord("center", "comparison_fixture", (7.5, 7.5), task.profile, mask_digest(task), 500)
    distance = CalibrationRecord("distance", "comparison_fixture", (1188.,), task.profile, mask_digest(task), 500)
    row = replace(task.measurements[0], center=center, distance=distance)
    task = replace(task, measurements=(row,))
    result = BatchRunner(BatchRequest(snapshot=freeze_task(task), output_dir=tmp_path / "task")).run().outcomes[0].result
    np.testing.assert_array_equal(result.iq_curve.q, legacy.iq_curve.q)
    np.testing.assert_array_equal(result.iq_curve.intensity, legacy.iq_curve.intensity)
    np.testing.assert_array_equal(result.iq_curve.uncertainty, legacy.iq_curve.uncertainty)
    assert result.iq_curve.metadata["transmission_measurements"] == legacy.iq_curve.metadata["transmission_measurements"]


def test_repeated_scans_require_distinct_files_and_compatible_motors(tmp_path):
    from sans_reduction.io.scan_group import read_scan_group
    first = scan_file(tmp_path / "first.txt", np.ones((4, 4)))
    second = tmp_path / "second.txt"
    second.write_text((tmp_path / "first.txt").read_text().replace("500,55", "500,56"))
    with pytest.raises(ValueError, match="duplicate"):
        read_scan_group((first, first), scan_id="repeated", role="sample")
    with pytest.raises(ValueError, match="motor positions"):
        read_scan_group((first, second), scan_id="repeated", role="sample")


def test_missing_reference_and_changed_calibration_are_rejected(tmp_path):
    from pathlib import Path
    task = ready_task(tmp_path)
    task = replace(task, options=replace(task.options, apply_transmission=True))
    with pytest.raises(ValueError):
        BatchRunner(BatchRequest(snapshot=freeze_task(task), output_dir=tmp_path / "out")).preflight()
    assert not (tmp_path / "out").exists()
    Path(task.measurements[0].center.sources[0][0]).write_text("changed")
    assert any("标定输入已变化" in issue.message for issue in validate_task(task))


def test_snapshot_rejects_changed_archived_bytes_atomically(tmp_path):
    from pathlib import Path
    from sans_reduction.io.snapshot_writer import write_reduction_snapshot
    task = ready_task(tmp_path)
    snapshot = freeze_task(task)
    outcome = BatchRunner(BatchRequest(snapshot=snapshot, output_dir=tmp_path / "out")).run().outcomes[0]
    path = Path(task.measurements[0].sample_scattering[0])
    path.write_bytes(path.read_bytes() + b"\n")
    destination = tmp_path / "checked.h5"
    with pytest.raises(ValueError, match="Source changed"):
        write_reduction_snapshot(outcome.result, destination, raw_input_path=path,
                                 expected_source_hashes=dict(snapshot.source_hashes))
    assert not destination.exists()
    assert not list(tmp_path.glob(".checked.*"))


@pytest.mark.parametrize("change", [
    {"schema_version": True}, {"unexpected": 1}, {"options": []},
])
def test_settings_rejects_invalid_schema(tmp_path, change):
    import yaml
    task = ready_task(tmp_path)
    path = write_settings(task.profile, task.options, tmp_path / "settings.yaml")
    document = yaml.safe_load(path.read_text())
    document.update(change)
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises((ValueError, TypeError)):
        read_settings(path)


@pytest.mark.parametrize("changes", [dict(pixel_size_x_mm=0), dict(dtz_index=True), dict(dtz_index=1)])
def test_profile_rejects_invalid_geometry(changes):
    values = dict(detector_shape=(16, 16), pixel_size_x_mm=5., pixel_size_y_mm=5., source="known", dtz_index=0)
    with pytest.raises((ValueError, TypeError)):
        InstrumentProfile(**{**values, **changes})
