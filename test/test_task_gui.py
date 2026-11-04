"""Task workbench checks using Qt's offscreen platform."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
import time
import pytest
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication
from sans_reduction.gui.task_window import MainWindow
from sans_reduction.io.task_config import write_settings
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
