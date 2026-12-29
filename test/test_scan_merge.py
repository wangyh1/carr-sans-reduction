"""Raw scan export, invalid inputs and compatibility with the reduction path."""

from dataclasses import replace

import numpy as np
import pytest

from sans_reduction.app import BatchRequest, BatchRunner
from sans_reduction.app.scan_merge import preview_scan_merge
from sans_reduction.app.tasks import freeze_task
from sans_reduction.io import read_ascii_scan
from sans_reduction.io.ascii_writer import write_merged_scan
from test_tasks import ready_task, scan_file


def write_segment(path, matrix="0,3,4\n5,6,7", **fields):
    header = {"motor positions": "499.994942,55", "count time": 60,
              "monitor counts": 12000, "experiment": "合成样品"}
    header.update(fields)
    lines = [f"# {key} = {value}" for key, value in header.items() if value is not None]
    path.write_text("\n".join([*lines, "################", matrix]), encoding="utf-8")
    return path


def test_merge_round_trip_only_original_fields(tmp_path):
    first = write_segment(tmp_path / "a.txt", date="2026/5/15", time="1:02:03",
                          **{"scan title": "first"})
    second = write_segment(tmp_path / "b.txt", "1,5,2\n4,3,0", date="2026/5/14", time="23:59:59",
                           **{"count time": 90, "monitor counts": 18000,
                              "motor positions": "500,55", "scan title": "second"})
    third = write_segment(tmp_path / "c.txt", "2,0,1\n0,0,9", **{"extra": "one segment"})
    files = (first, second, third)
    original = [path.read_bytes() for path in files]
    preview = preview_scan_merge(files)
    assert preview.rows[1].title == "second"
    assert preview.scan.detector_data.flags.writeable is False
    np.testing.assert_array_equal(preview.scan.detector_data, [[3, 8, 7], [9, 9, 16]])
    output = write_merged_scan(preview.scan, tmp_path / "合并")
    assert output == tmp_path / "合并.txt"
    assert output.read_text(encoding="utf-8").splitlines() == [
        "# date = 2026/5/15", "# time = 1:02:03", "# experiment = 合成样品",
        "# motor positions = 500.000000,55.000000", "# count time = 210.000",
        "# monitor counts = 42000", "##############################", "3,8,7", "9,9,16",
    ]
    loaded = read_ascii_scan(output)
    assert loaded.end_time.isoformat() == "2026-05-15T01:02:03+08:00"
    assert loaded.parameters == {"experiment": "合成样品"}
    assert loaded.motor_positions == (500, 55)
    assert loaded.count_time == 210 and loaded.monitor_counts == 42000
    np.testing.assert_array_equal(loaded.detector_data, [[3, 8, 7], [9, 9, 16]])
    assert [path.read_bytes() for path in files] == original


@pytest.mark.parametrize(("fields", "message"), [
    ({"motor positions": None}, "motor positions"),
    ({"motor positions": "500,56"}, "电机位置"),
    ({"monitor counts": None}, "monitor counts"),
    ({"count time": None}, "count time"),
    ({"count time": -1}, "count time"),
    ({"monitor counts": -1}, "monitor counts"),
    ({"matrix": "1,2\n3,4"}, "矩阵尺寸"),
    ({"matrix": "1,,2,3\n1,2,3"}, "缺少像素计数"),
    ({"matrix": "1,2,3\n1,2"}, "像素数不一致"),
    ({"matrix": "-1,0,1\n1,2,3"}, "像素计数"),
    ({"matrix": "0,nan,0\n1,2,3"}, "像素计数"),
    ({"matrix": "1,inf,3\n0,0,0"}, "像素计数"),
])
def test_reject_invalid_segment_before_summing(tmp_path, fields, message):
    first = write_segment(tmp_path / "1.txt")
    second = write_segment(tmp_path / "2.txt", **fields)
    preview = preview_scan_merge([first, second])
    assert preview.scan is None
    assert message in preview.rows[1].error


def test_invalid_duplicate_header_and_missing_input(tmp_path):
    first = write_segment(tmp_path / "1.txt")
    second = write_segment(tmp_path / "2.txt")
    second.write_text("# count time = 90\n" + second.read_text(encoding="utf-8"), encoding="utf-8")
    preview = preview_scan_merge([first, second, tmp_path / "absent.txt"])
    assert preview.scan is None
    assert "count time" in preview.rows[1].error
    assert "absent.txt" in preview.rows[2].error


@pytest.mark.parametrize(("name", "other", "value", "different"), [
    ("sample", "Sample Name", "A", "B"),
    ("wavelength", "wavelength_angstrom", "6.0", "8"),
    ("sample aperture", "aperture", "8", "6"),
    ("beamstop state", "beam stop status", "in", "out"),
])
def test_reject_condition_conflicts_even_if_first_header_lacks_field(
        tmp_path, name, other, value, different):
    paths = [write_segment(tmp_path / "1.txt"),
             write_segment(tmp_path / "2.txt", **{name: value}),
             write_segment(tmp_path / "3.txt", **{other: different})]
    preview = preview_scan_merge(paths)
    assert preview.scan is None
    assert other in preview.rows[2].error
    assert "第 2 行" in preview.rows[2].error


def test_protect_existing_files_and_clean_up_failed_writes(tmp_path, monkeypatch):
    first = write_segment(tmp_path / "1.txt", wavelength="6.0")
    second = write_segment(tmp_path / "2.txt", wavelength="6")
    with pytest.raises(ValueError, match="至少"):
        preview_scan_merge([first])
    duplicate = preview_scan_merge([first, second, first])
    assert duplicate.scan is None and "重复" in duplicate.rows[2].error
    with pytest.raises(InterruptedError, match="取消"):
        preview_scan_merge([first, second], should_cancel=lambda: True)
    preview = preview_scan_merge([first, second])
    assert "波长" not in preview.missing_conditions
    original = first.read_bytes()
    with pytest.raises(FileExistsError):
        write_merged_scan(preview.scan, first)
    assert first.read_bytes() == original
    output = tmp_path / "merged.txt"
    with pytest.raises(InterruptedError, match="取消"):
        write_merged_scan(preview.scan, output, should_cancel=lambda: True)

    def fail_write(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(np, "savetxt", fail_write)
    with pytest.raises(OSError, match="disk full"):
        write_merged_scan(preview.scan, output)
    assert set(tmp_path.iterdir()) == {first, second}


def test_existing_target_wins_race_with_export(tmp_path):
    files = [write_segment(tmp_path / name) for name in ("1.txt", "2.txt")]
    preview = preview_scan_merge(files)
    output = tmp_path / "merged.txt"

    def create_target_before_publish():
        output.write_bytes(b"existing data")
        return False

    with pytest.raises(FileExistsError):
        write_merged_scan(preview.scan, output, should_cancel=create_target_before_publish)
    assert output.read_bytes() == b"existing data"
    assert set(tmp_path.iterdir()) == {*files, output}


@pytest.mark.parametrize("mode", ["monitor", "time"])
def test_reduction_matches_direct_multiple_scan_input(tmp_path, mode):
    task = ready_task(tmp_path)
    row = task.measurements[0]
    extra = np.arange(256).reshape(16, 16)
    second = scan_file(tmp_path / "second.txt", extra)
    paths = (*row.sample_scattering, second)
    merged = write_merged_scan(preview_scan_merge(paths).scan, tmp_path / "merged.txt")
    assert read_ascii_scan(merged).end_time is None

    def reduce_files(files, directory):
        measurement = replace(row, sample_scattering=files)
        configured = replace(task, measurements=(measurement,),
                             options=replace(task.options, normalization_mode=mode))
        request = BatchRequest(snapshot=freeze_task(configured), output_dir=tmp_path / directory)
        return BatchRunner(request).run().outcomes[0].result

    direct = reduce_files(paths, "direct")
    saved = reduce_files((str(merged),), "saved")
    np.testing.assert_array_equal(saved.raw_counts, extra + 10)
    np.testing.assert_array_equal(saved.raw_variance, extra + 10)
    assert saved.normalization.reference_value == (2000 if mode == "monitor" else 20)
    assert saved.normalization.intensity_unit == direct.normalization.intensity_unit
    np.testing.assert_array_equal(saved.iq_curve.q, direct.iq_curve.q)
    np.testing.assert_array_equal(saved.iq_curve.intensity, direct.iq_curve.intensity)
    np.testing.assert_array_equal(saved.iq_curve.uncertainty, direct.iq_curve.uncertainty)
