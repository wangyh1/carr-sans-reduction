"""Task workbench checks using Qt's offscreen platform."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
import time
import numpy as np
import pytest
import yaml
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QPushButton
from sans_reduction.gui.task_window import MainWindow
from sans_reduction.io.task_config import write_settings
from sans_reduction.models.task import MeasurementDraft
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
    details = window.results_page.details.toPlainText()
    assert str(outcome.user_output) in details
    assert str(outcome.snapshot_output) in details
    assert "归一化" in details and "束心" in details
    assert "source_sha256" not in details


@pytest.mark.parametrize("values", [
    [[1., 10.], [100., 1000.]], [[-100., 0.], [1., 10.]],
    [[0., 0.], [0., 0.]], [[2., 3.], [5., 8.]],
])
def test_detector_display_scales_preserve_values(window, values):
    from matplotlib.colors import Normalize
    data = np.array(values)
    original = data.copy()
    view = window.sample_view
    view.set_detector_data(data, title="display")
    ticks = np.array(view._colorbar.get_ticks())
    assert ticks.size
    nonzero = np.abs(ticks[ticks != 0])
    np.testing.assert_allclose(np.log10(nonzero), np.round(np.log10(nonzero)))
    np.testing.assert_array_equal(view._image.get_array(), original)
    view.colormap.setCurrentText("magma")
    assert view._image.get_cmap().name == "magma"
    view.intensity_scale.setCurrentText("线性")
    assert type(view._image.norm) is Normalize
    np.testing.assert_array_equal(view._image.get_array(), original)
    np.testing.assert_array_equal(data, original)
    view.clear()
    view.colormap.setCurrentText("viridis")
    assert view._image is None


def test_detector_layout_and_calibration_summary(window, tmp_path):
    task = ready_task(tmp_path)
    window.store.set_task(task)
    window.table.selectRow(0)
    window._candidate_revision = window.store.revision
    window.cal_view.set_detector_data(np.ones((16, 16)))
    window.show_calibration(task.measurements[0].center)
    assert "束心 (x, y)" in window.cal_report.toPlainText()
    assert "dependencies" not in window.cal_report.toPlainText()
    assert len(window.cal_view._figure.axes) == len(window.mask_view._figure.axes) == 1
    for index, view in ((0, window.sample_view), (1, window.cal_view)):
        window.nav.setCurrentRow(index)
        window.show()
        QApplication.processEvents()
        canvas = view._canvas.geometry()
        area = view._plot_area.rect()
        assert canvas.width() / canvas.height() == pytest.approx(
            1.05 if view is window.cal_view else 1.2, abs=.02)
        assert abs(canvas.center().x() - area.center().x()) <= 1
        assert abs(canvas.center().y() - area.center().y()) <= 1
        assert view.width() / view.height() == pytest.approx(view.aspect_ratio, abs=.02)
        splitter = view.parentWidget()
        position = splitter.sizes()[0]
        splitter.moveSplitter(position - 70 if index == 1 else position + 70, 1)
        QApplication.processEvents()
        assert view.width() / view.height() == pytest.approx(view.aspect_ratio, abs=.02)
        window.resize(1150, 800)
        QApplication.processEvents()
        assert view.width() / view.height() == pytest.approx(view.aspect_ratio, abs=.02)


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


def test_measurement_export_and_import_through_buttons(window, tmp_path, monkeypatch):
    task = ready_task(tmp_path)
    first = replace(
        task.measurements[0],
        air_direct_attenuator_transmission=.25,
        air_direct_attenuator_relative_standard_uncertainty=.02,
        air_direct=(str(tmp_path / "air_1.txt"), str(tmp_path / "air_2.txt")),
    )
    draft = MeasurementDraft(sample_name="draft", wavelength_angstrom=8.)
    window.store.set_task(replace(task, measurements=(first, draft)))
    buttons = {button.text(): button for button in window.measurements_page.findChildren(QPushButton)}
    path = tmp_path / "measurements.yaml"
    monkeypatch.setattr("sans_reduction.gui.task_window.QFileDialog.getSaveFileName",
                        lambda *args, **kwargs: (str(path), ""))
    monkeypatch.setattr("sans_reduction.gui.task_window.QFileDialog.getOpenFileName",
                        lambda *args: (str(path), ""))

    window.table.selectRow(0)
    buttons["导出测量…"].click()
    wait_job(window)
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert [row["sample_name"] for row in document["measurements"]] == [first.sample_name]

    path = tmp_path / "all.yaml"
    window.table.clearSelection()
    buttons["导出测量…"].click()
    wait_job(window)
    buttons["导入测量…"].click()
    wait_job(window)
    original, original_draft, imported, imported_draft = window.store.task.measurements
    assert original == first and original_draft == draft
    assert len({row.id for row in window.store.task.measurements}) == 4
    assert imported == replace(first, id=imported.id, center=None, distance=None)
    assert imported_draft == replace(draft, id=imported_draft.id)
    assert window.selected_ids() == (imported.id,)
    assert window.store.task.profile == task.profile
    assert window.store.task.options == task.options

    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["measurements"][1]["wavelength_angstrom"] = -1
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    previous = window.store.task
    buttons["导入测量…"].click()
    wait_job(window)
    assert "第 2 行" in window.status.text()
    assert window.store.task == previous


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
