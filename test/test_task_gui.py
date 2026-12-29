"""Task workbench checks using Qt's offscreen platform."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
import json
import time
import numpy as np
import pytest
import yaml
pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QScrollArea
from sans_reduction.gui.task_window import MainWindow
from sans_reduction.gui.widgets.panels import DETECTOR_OBJECT_NAME, PANEL_OBJECT_NAME, STYLE_SHEET
from sans_reduction.io.task_config import read_settings, write_settings
from sans_reduction.models.task import MeasurementDraft
from test_batch_cli import make_workflow_files
from test_tasks import ready_task, scan_file


@pytest.fixture
def default_instrument(tmp_path):
    directory = tmp_path / "config"
    directory.mkdir()
    path, _, _ = make_workflow_files(directory)
    return path.rename(directory / "carr-sans-30m.yaml")


@pytest.fixture
def window(tmp_path, default_instrument):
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
    assert window.pages.currentWidget() is window.results_page
    assert window.results_page.tree.topLevelItemCount() == 1, window.status.text()
    outcome = next(iter(window.results_page._outcomes.values()))
    assert outcome.result.config.q_bin_count == 6
    assert window.store.task.options.q_bin_count == 6
    details = window.results_page.details.toPlainText()
    assert str(outcome.user_output) in details
    assert str(outcome.snapshot_output) in details
    assert "归一化" in details and "束心" in details
    assert "source_sha256" not in details


def test_workbench_card_layout(window):
    window.show()
    QApplication.processEvents()
    instrument = window.instrument_page
    assert instrument.widget().styleSheet() == STYLE_SHEET
    assert len(instrument.findChildren(QFrame, PANEL_OBJECT_NAME)) == 4
    for view in (window.sample_view, window.cal_view, window.mask_view, window.merge_page.view):
        assert view.objectName() == DETECTOR_OBJECT_NAME
        assert view.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    details = window.measurements_page.findChild(QScrollArea)
    assert not details.widget().autoFillBackground()
    assert details.verticalScrollBar().maximum() == 0
    assert window.role_labels["air_direct"].isVisible()
    assert window.sample_view._empty.isVisible()
    assert not window.sample_view._canvas.isVisible()

    window.resize(900, 780)
    for page in (window.measurements_page, window.calibration_page, window.settings_page):
        window.nav.setCurrentRow(window.pages.indexOf(page))
        QApplication.processEvents()
        scroll = details if page is window.measurements_page else page
        assert scroll.horizontalScrollBar().maximum() == 0
    options = window.options_page
    headings = {label.text(): label for label in options.findChildren(QLabel)}
    assert (headings["归一化与 q 分箱"].mapTo(options, QPoint()).y()
            == headings["校正开关"].mapTo(options, QPoint()).y())
    for spin in (options.q_min, options.q_max):
        assert spin.mapTo(options, QPoint()).x() == options.q_bin_count.mapTo(options, QPoint()).x()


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
    assert view._empty.isHidden() and not view._canvas.isHidden()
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
    assert not view._empty.isHidden() and view._canvas.isHidden()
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
    for page, view in ((window.measurements_page, window.sample_view),
                       (window.calibration_page, window.cal_view)):
        window.nav.setCurrentRow(window.pages.indexOf(page))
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
        splitter.moveSplitter(position - 70 if view is window.cal_view else position + 70, 1)
        QApplication.processEvents()
        assert view.width() / view.height() == pytest.approx(view.aspect_ratio, abs=.02)
        window.resize(1150, 800)
        QApplication.processEvents()
        assert view.width() / view.height() == pytest.approx(view.aspect_ratio, abs=.02)
        window.nav.setCurrentRow(window.pages.indexOf(window.settings_page))
        window.nav.setCurrentRow(window.pages.indexOf(page))
        QApplication.processEvents()
        assert view.width() / view.height() == pytest.approx(view.aspect_ratio, abs=.02)
        details = splitter.widget(1 - splitter.indexOf(view))
        assert details.height() == splitter.height()


def test_geometry_defaults_and_new_task(window):
    assert window.cal_normalization.currentText() == "monitor"
    assert "全局" in window.cal_parameters["roi"].placeholderText()
    window.cal_normalization.setCurrentText("time")
    window.method.setCurrentIndex(window.method.findData("direct_center"))
    assert not window.cal_normalization.isEnabled()
    window.cal_parameters["roi"].setText("1, 8, 2, 6")
    window.method.setCurrentIndex(window.method.findData("ring_distance"))
    assert window.cal_normalization.isEnabled()
    assert window.cal_normalization.currentText() == "time"
    window.new_task()
    assert window.cal_normalization.currentText() == "monitor"
    assert not window.cal_parameters["roi"].text()


def test_ring_calibration_uses_monitor_by_default(window, tmp_path):
    from test_detector_distance_calibration import make_distance_ring_scan

    scan = make_distance_ring_scan()
    path = scan_file(tmp_path / "ring.txt", scan.detector_data.astype(int))
    row = MeasurementDraft("ring", 1., 5., 8., sample_scattering=(path,))
    task = window.store.task
    profile = replace(task.profile, detector_shape=scan.detector_shape)
    window.store.set_task(replace(task, profile=profile, mask=None, measurements=(row,)))
    window.table.selectRow(0)
    window._calibration_paths = (path,)
    for method in ("ring_center", "ring_distance"):
        window.method.setCurrentIndex(window.method.findData(method))
        if method == "ring_distance":
            window.cal_parameters["d"].setText("58.38")
        window.calculate_geometry()
        wait_job(window)
        assert window.apply_button.isEnabled(), window.status.text()
        report = json.loads(window._candidate.report_json)
        assert report["processing"]["normalization"] == {"mode": "monitor", "sample_scale_factor": 1000.}
        window.apply_geometry()
        wait_job(window)
    assert window.current_row().center.values == pytest.approx((63.4, 65.1), abs=.15)
    assert window.current_row().distance.values == pytest.approx((1500.,), abs=2.)


def test_direct_beam_global_and_custom_roi(window, tmp_path):
    counts = np.zeros((5, 7), dtype=int)
    counts[0, 0] = 900
    counts[1, 2] = 30
    counts[4, 6] = 10
    task = window.store.task
    profile = replace(task.profile, detector_shape=counts.shape)
    mask = replace(task.mask, detector_shape=counts.shape)
    window.store.set_task(replace(task, profile=profile, mask=mask))
    window.add_measurement()
    window._calibration_paths = (scan_file(tmp_path / "direct.txt", counts),)
    window.method.setCurrentIndex(window.method.findData("direct_center"))
    window.calculate_geometry()
    wait_job(window)
    assert window.apply_button.isEnabled(), window.status.text()
    report = json.loads(window._candidate.report_json)
    assert report["roi"] == [0, 6, 0, 4]
    assert report["total_counts"] == 40
    assert window._candidate.values == pytest.approx((3., 1.75))

    edit = window.cal_parameters["roi"]
    edit.setText("1, 4, 0, 3")
    assert not window.apply_button.isEnabled()
    window.calculate_geometry()
    wait_job(window)
    assert window._candidate.values == (2., 1.)
    assert json.loads(window._candidate.report_json)["roi"] == [1, 4, 0, 3]
    edit.setText("1, 4, 0")
    window.calculate_geometry()
    assert "四个整数" in window.status.text()
    assert window._candidate is None
    edit.setText("0, 7, 0, 4")
    window.calculate_geometry()
    wait_job(window)
    assert "ROI" in window.status.text()
    assert window._candidate is None


def test_offset_calibration_without_source_field(window, tmp_path):
    assert "source" not in window.cal_parameters
    assert "offset 来源" not in [label.text() for label in window.calibration_page.findChildren(QLabel)]
    sample = scan_file(tmp_path / "sample.txt", np.ones((16, 16), dtype=int), dtz=500)
    window.add_measurement()
    window.replace_row(replace(window.current_row(), sample_scattering=(sample,)))
    window.method.setCurrentIndex(window.method.findData("offset_plus_dtz"))
    window.cal_parameters["offset"].setText("1000.5")
    window.calculate_geometry()
    wait_job(window)
    assert window.apply_button.isEnabled(), window.status.text()
    report = json.loads(window._candidate.report_json)
    assert report["offset_mm"] == 1000.5 and report["dtz_mm"] == 500
    assert report["offset_source"] == "手动输入"
    window.apply_geometry()
    wait_job(window)
    assert window.current_row().distance.values == (1500.5,)


def test_scan_merge_preview_and_save_through_buttons(window, tmp_path, monkeypatch):
    from sans_reduction.io import read_ascii_scan

    first = scan_file(tmp_path / "first.txt", [[0, 3, 4], [5, 6, 7]])
    second = scan_file(tmp_path / "second.txt", [[1, 5, 2], [4, 3, 0]])
    different = scan_file(tmp_path / "different.txt", [[0, 1, 2], [3, 4, 5]], dtz=501)
    selected = [first, second]
    output = tmp_path / "new.txt"
    monkeypatch.setattr("PySide6.QtWidgets.QFileDialog.getOpenFileNames",
                        lambda *args: (selected, ""))
    monkeypatch.setattr("PySide6.QtWidgets.QFileDialog.getSaveFileName",
                        lambda *args, **kwargs: (str(output), ""))

    page = window.merge_page
    assert window.nav.item(1).text() == "原始扫描合并"
    window.nav.setCurrentRow(1)
    assert window.pages.currentWidget() is page
    assert window.batch_output.isHidden()
    card = page.table.parentWidget()
    assert card.objectName() == PANEL_OBJECT_NAME
    assert card.isAncestorOf(page.summary) and card.isAncestorOf(page.save_button)
    assert page.view.isHidden()
    buttons = {button.text(): button for button in page.findChildren(QPushButton)}
    assert not page.preview_button.isEnabled() and not page.save_button.isEnabled()
    buttons["添加扫描文件…"].click()
    assert page.table.rowCount() == 2
    buttons["校验并预览"].click()
    assert not page.isEnabled()
    wait_job(window)
    assert page.save_button.isEnabled(), window.status.text()
    assert not page.view.isHidden()
    assert "2,000" in page.summary.text() and "20 s" in page.summary.text()
    assert "样品名" in page.summary.text()
    expected = [[1, 8, 6], [9, 9, 7]]
    np.testing.assert_array_equal(page.view._image.get_array(), expected)
    buttons["保存合并扫描…"].click()
    wait_job(window)
    assert str(output) in window.status.text()
    np.testing.assert_array_equal(read_ascii_scan(output).detector_data, expected)
    window.overwrite.setChecked(True)
    buttons["保存合并扫描…"].click()
    wait_job(window)
    assert "已存在" in window.status.text()

    selected = [different]
    buttons["添加扫描文件…"].click()
    assert page.view._image is None and not page.save_button.isEnabled()
    page.preview_button.click()
    wait_job(window)
    assert not page.save_button.isEnabled()
    assert "电机位置" in page.table.item(2, 5).text()
    assert "different.txt" in page.summary.text()
    buttons["移除所选"].click()
    assert page.table.rowCount() == 2 and not page.save_button.isEnabled()
    page.preview_button.click()
    wait_job(window)
    assert page.save_button.isEnabled()
    window.new_task()
    assert page.table.rowCount() == 0 and not page.save_button.isEnabled()
    assert window.store.task.measurements == ()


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


def test_efficiency_selection_and_batch(window, tmp_path, monkeypatch):
    window.store.set_task(ready_task(tmp_path))
    window.table.selectRow(0)
    page = window.instrument_page
    assert not page.apply_sensitivity.isChecked()
    matrix = np.full((16, 16), 1.25)
    matrix[0, :] = np.nan
    path = tmp_path / "efficiency.mask"
    np.savetxt(path, matrix)
    monkeypatch.setattr("sans_reduction.gui.task_window.QFileDialog.getOpenFileName",
                        lambda *args: (str(path), ""))
    page.choose_sensitivity.click()
    wait_job(window)
    assert page.sensitivity_file.text() == str(path)
    assert not window.store.batch.apply_sensitivity
    page.apply_sensitivity.click()
    assert window.store.batch.apply_sensitivity
    assert "探测器效率" in window.geometry_status(window.current_row())
    from sans_reduction.app.tasks import apply_calibration, run_calibration
    task, row = window.store.task, window.current_row()
    record = run_calibration(task, row, "direct_center", paths=(tmp_path / "beam.txt",), roi=(3, 12, 3, 12))
    window.store.set_task(apply_calibration(task, record, (row.id,)))
    window.start_batch(True, False)
    wait_job(window)
    assert window.results_page._outcomes, window.status.text()
    result = next(iter(window.results_page._outcomes.values())).result
    assert result.valid_pixel_mask.sum() == 240
    assert result.reduced_intensity[7, 8] == pytest.approx(12.5)
    assert "探测器效率" in window.results_page.details.toPlainText()


def test_instrument_preview_coverage_and_layout(window, default_instrument):
    path = default_instrument.with_name("rowcol.mask")
    values = np.full((16, 16), 1.25)
    values[0, :] = np.nan
    values[7, 6] = 0.8
    np.savetxt(path, values)
    definition = yaml.safe_load(default_instrument.read_text(encoding="utf-8"))
    definition["detector"]["sensitivity_file"] = path.name
    default_instrument.write_text(yaml.safe_dump(definition), encoding="utf-8")
    window.new_task()
    page = window.instrument_page
    window.nav.setCurrentRow(window.pages.indexOf(page))
    window.show()
    deadline = time.monotonic() + 5
    while not page.preview.isVisible() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.01)
    assert page.preview.isVisible(), page.message.text()
    assert page.isAncestorOf(page.apply_sensitivity)
    assert page.isAncestorOf(page.choose_sensitivity)
    assert not hasattr(window.options_page, "apply_sensitivity")
    assert "255 / 256" in page.coverage_count.text()
    assert page.preview._data[7, 6] == 0.8
    np.testing.assert_array_equal(page.preview._mask, np.isnan(values))
    page.apply_sensitivity.click()
    assert "240 / 256" in page.coverage_count.text()
    assert "另排除 15" in page.exclusions.text()
    assert "rowcol.mask" in window.calibration_sensitivity.text()
    window.options_page.q_bin_count.setValue(7)
    assert window.store.batch.apply_sensitivity
    assert page.apply_sensitivity.isChecked()
    assert page.preview_panel.x() > page.apply_profile.width()
    window.resize(900, 780)
    QApplication.processEvents()
    assert page.preview_panel.y() > page.apply_profile.height()
    assert page.horizontalScrollBar().maximum() == 0
    window.new_task()
    assert not page.apply_sensitivity.isChecked()
    assert not window.store.batch.apply_sensitivity


def test_default_instrument_on_startup_and_new_task(window, default_instrument):
    task = window.store.task
    assert task.profile.source == str(default_instrument)
    assert task.profile.detector_shape == (16, 16)
    assert task.mask.regions[0].name == "top-left"
    assert task.mask_path is None
    assert {key: edit.text() for key, edit in window.profile_fields.items()} == {
        "height": "16", "width": "16", "pixel_size_x_mm": "5.0", "pixel_size_y_mm": "5.0",
    }
    assert "参数来源" not in [label.text() for label in window.instrument_page.findChildren(QLabel)]
    window.clear_mask()
    window.profile_fields["pixel_size_x_mm"].setText("2.5")
    window.apply_profile()
    window.new_task()
    assert window.store.task == task
    assert window.profile_fields["pixel_size_x_mm"].text() == "5.0"
    window.add_measurement()
    assert window.current_row().center is window.current_row().distance is None


@pytest.mark.parametrize("invalid", [False, True])
def test_unavailable_default_allows_manual_profile(window, default_instrument, invalid):
    if invalid:
        default_instrument.write_text("schema_version: [", encoding="utf-8")
    else:
        default_instrument.unlink()
    window.new_task()
    assert "carr-sans-30m.yaml 加载失败" in window.status.text()
    assert window.store.task.profile is window.store.task.mask is None
    assert not any(edit.text() for edit in window.profile_fields.values())
    for key, text in {"height": "6", "width": "8", "pixel_size_x_mm": "1", "pixel_size_y_mm": "2"}.items():
        window.profile_fields[key].setText(text)
    window.apply_profile()
    profile = window.store.task.profile
    assert profile.detector_shape == (6, 8)
    assert (profile.pixel_size_x_mm, profile.pixel_size_y_mm) == (1., 2.)
    assert profile.source == "手动输入"


def test_instrument_page_is_separate_from_reduction_settings(window):
    assert "导入旧版 YAML" not in [button.text() for button in window.toolbar.findChildren(QPushButton)]
    page = window.instrument_page
    index = window.pages.indexOf(page)
    assert window.nav.item(index).text() == "谱仪配置"
    window.nav.setCurrentRow(index)
    window.show()
    QApplication.processEvents()
    assert window.pages.currentWidget() is page
    assert all(page.isAncestorOf(edit) and edit.isVisible() for edit in window.profile_fields.values())
    buttons = {button.text(): button for button in page.findChildren(QPushButton)}
    choose, apply = buttons["选择仪器配置"], buttons["应用探测器参数"]
    assert choose.menu() is None
    assert choose.geometry().right() < apply.geometry().left()
    assert choose.geometry().center().y() == apply.geometry().center().y()
    window.nav.setCurrentRow(window.pages.indexOf(window.settings_page))
    assert window.options_page.isVisible()
    assert not page.isVisible()
    assert not any(button.text() in buttons for button in window.settings_page.findChildren(QPushButton))


def test_choose_instrument_yaml(window, tmp_path, default_instrument, monkeypatch):
    path, _, _ = make_workflow_files(tmp_path)
    window.clear_mask()
    window.add_measurement()
    window.options_page.q_bin_count.setValue(7)
    previous = window.store.task
    button = next(button for button in window.instrument_page.findChildren(QPushButton)
                  if button.text() == "选择仪器配置")

    dialogs = []

    def choose_file(parent, title, initial, *args):
        dialogs.append((title, initial))
        return str(path), ""

    monkeypatch.setattr("sans_reduction.gui.task_window.QFileDialog.getOpenFileName", choose_file)
    button.click()
    assert not window.instrument_page.isEnabled()
    wait_job(window)
    task = window.store.task
    assert window.instrument_page.isEnabled()
    assert dialogs == [("选择仪器配置", str(default_instrument))]
    assert window.status.text().endswith(path.name)
    assert task.profile.source == str(path)
    assert task.mask.regions[0].name == "top-left"
    assert task.options == previous.options
    assert task.measurements == previous.measurements


def test_apply_detector_edits_and_save_source(window, tmp_path, default_instrument, monkeypatch):
    button = next(button for button in window.instrument_page.findChildren(QPushButton)
                  if button.text() == "应用探测器参数")
    original = default_instrument.read_bytes()
    revision = window.store.revision
    button.click()
    assert window.store.revision == revision
    assert window.store.task.profile.source == str(default_instrument)
    window.profile_fields["pixel_size_x_mm"].setText("4.2")
    window.options_page.q_bin_count.setValue(7)
    assert window.store.task.profile.pixel_size_x_mm == 5.
    button.click()
    profile = window.store.task.profile
    assert profile.pixel_size_x_mm == 4.2 and profile.pixel_size_y_mm == 5.
    assert profile.source == "手动输入"
    path = tmp_path / "settings.yaml"
    monkeypatch.setattr("PySide6.QtWidgets.QFileDialog.getSaveFileName", lambda *args: (str(path), ""))
    window.save_settings()
    wait_job(window)
    assert read_settings(path) == (profile, window.store.task.options)
    assert default_instrument.read_bytes() == original


def test_detector_change_invalidates_geometry_only_when_applied(window, tmp_path):
    task = ready_task(tmp_path)
    window.store.set_task(task)
    window.table.selectRow(0)
    window._candidate_revision = window.store.revision
    window.show_calibration(window.current_row().center)
    edit = window.profile_fields["pixel_size_y_mm"]
    edit.setText("5.00")
    window.apply_profile()
    assert window.apply_button.isEnabled()
    edit.setText("0")
    window.apply_profile()
    assert "无效" in window.status.text()
    assert window.store.task == task
    assert window.apply_button.isEnabled()
    edit.setText("5.2")
    window.apply_profile()
    assert not window.apply_button.isEnabled()
    assert window.geometry_status(window.current_row()) == "失效：探测器参数"
    window.start_batch(False, True)
    wait_job(window)
    assert "标定的探测器参数" in window.status.text()


def test_fixed_mask_rejects_incompatible_detector_edits_and_settings(window, tmp_path, monkeypatch):
    task = window.store.task
    window.profile_fields["height"].setText("8")
    window.apply_profile()
    assert "MASK" in window.status.text()
    assert window.store.task == task
    profile = replace(task.profile, detector_shape=(8, 16), source="test")
    path = write_settings(profile, replace(task.options, q_bin_count=7), tmp_path / "settings.yaml")
    monkeypatch.setattr("PySide6.QtWidgets.QFileDialog.getOpenFileName", lambda *args: (str(path), ""))
    window.load_settings()
    wait_job(window)
    assert "MASK" in window.status.text()
    assert window.store.task == task
    window.clear_mask()
    window.load_settings()
    wait_job(window)
    assert window.store.task.profile == profile
    assert window.store.task.options.q_bin_count == 7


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
