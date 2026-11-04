"""Task workbench checks using Qt's offscreen platform."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
import time
import pytest
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QPushButton
from sans_reduction.gui.task_window import MainWindow
from sans_reduction.io.task_config import write_settings
from test_batch_cli import enable_absolute_calibration, make_workflow_files
from test_tasks import ready_task


@pytest.fixture
def window(tmp_path):
    app = QApplication.instance() or QApplication([])
    win = MainWindow(tmp_path)
    yield win
    deadline = time.monotonic() + 10
    while win._job is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    win.close()
    app.processEvents()


def wait_job(window):
    deadline = time.monotonic() + 10
    while window._job is not None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.01)
    assert window._job is None, "background job did not finish"


def test_empty_task_and_unsaved_edits(window, tmp_path):
    assert window.store.task.measurements == ()
    assert window.options_page.q_bin_count.value() == window.store.batch.q_bin_count
    window.add_measurement()
    window.fields["sample_name"].setText("edited")
    window.edit_details()
    assert window.store.task.measurements[0].sample_name == "edited"
    window.store.set_task(ready_task(tmp_path))
    window.table.selectRow(0)
    window.options_page.q_bin_count.setValue(6)
    window.start_batch(True, False)
    wait_job(window)
    assert window.results_page.tree.topLevelItemCount() == 1, window.status.text()
    outcome = next(iter(window.results_page._outcomes.values()))
    assert outcome.result.config.q_bin_count == 6
    assert window.store.task.options.q_bin_count == 6


def test_load_settings_reports_completion(window, tmp_path, monkeypatch):
    task = ready_task(tmp_path)
    options = replace(task.options, q_bin_count=128)
    path = write_settings(task.profile, options, tmp_path / "settings.yaml")
    monkeypatch.setattr(
        "sans_reduction.gui.task_window.QFileDialog.getOpenFileName",
        lambda *args: (str(path), ""),
    )

    window.load_settings()
    wait_job(window)

    assert window.store.task.profile == task.profile
    assert window.options_page.q_bin_count.value() == 128
    assert window.toolbar.isEnabled()
    assert window.status.text() == f"已读取规约配置：{path.name}"


@pytest.mark.parametrize("first", [0, 1, 2])
def test_import_legacy_yaml_in_any_order(window, tmp_path, monkeypatch, first):
    paths = make_workflow_files(tmp_path)
    _, batch_path, sample_path = paths
    enable_absolute_calibration(batch_path)
    sample_path.write_text(
        sample_path.read_text(encoding="utf-8")
        .replace("[sample.txt]", "[123]")
        .replace("    air_direct_attenuator_transmission: 1.0\n", ""),
        encoding="utf-8",
    )
    (tmp_path / "sample.txt").rename(tmp_path / "123.txt")
    button = next(button for button in window.toolbar.findChildren(QPushButton)
                  if button.text() == "导入旧版 YAML")
    actions = button.menu().actions()
    assert [action.text() for action in actions] == ["仪器配置", "批次配置", "样品信息（替换测量表）"]

    dialogs = []

    def choose_file(parent, title, *args):
        dialogs.append(title)
        return str(paths[index]), ""

    monkeypatch.setattr("sans_reduction.gui.task_window.QFileDialog.getOpenFileName", choose_file)
    for index in (first, (first + 1) % 3, (first + 2) % 3):
        previous = window.store.task
        dialogs.clear()
        actions[index].trigger()
        wait_job(window)
        task = window.store.task
        assert dialogs == [f"导入旧版{actions[index].text()}"]
        assert window.status.text().endswith(paths[index].name)
        if index == 0:
            assert task.profile.detector_shape == (16, 16)
            assert task.mask.regions[0].name == "top-left"
        else:
            assert (task.profile, task.mask, task.mask_path) == (previous.profile, previous.mask, previous.mask_path)
        if index == 1:
            assert task.options.absolute_calibration.enabled
            assert window.options_page.q_bin_count.value() == 2
        else:
            assert task.options == previous.options
        if index == 2:
            row, = task.measurements
            assert row.sample_scattering == (str(tmp_path / "123.txt"),)
            assert row.wavelength_angstrom == 6
            assert row.air_direct_attenuator_transmission is None
            assert row.center is row.distance is None
        else:
            assert task.measurements == previous.measurements


def test_worker_failure_and_invalid_parameter_reversion(window, tmp_path):
    window.store.set_task(ready_task(tmp_path))
    window.table.selectRow(0)
    window.options_page.absolute_enabled.setChecked(True)
    assert not window.store.batch.absolute_calibration.enabled
    assert not window.options_page.absolute_enabled.isChecked()
    window.store.set_task(replace(window.store.task, measurements=(replace(window.current_row(), center=None),)))
    window.start_batch(False, True)
    wait_job(window)
    assert "标定" in window.status.text()
    assert window.preflight_button.isEnabled()
