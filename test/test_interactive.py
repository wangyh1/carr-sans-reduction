"""Tests for the no-argument console menu."""

import io
from pathlib import Path

import pytest

import sans_reduction.cli as cli_module
import sans_reduction.interactive as interactive_module


def scripted_input(values):
    answers = iter(values)
    return lambda prompt: next(answers)


def test_interactive_reduce_uses_release_directory_defaults(tmp_path):
    calls = []
    messages = []

    exit_code = interactive_module.run_interactive(
        lambda arguments: calls.append(arguments) or 0,
        application_directory=tmp_path,
        input_fn=scripted_input(["1", "", "", "", "", "n", "", "0"]),
        output_fn=messages.append,
    )

    assert exit_code == 0
    assert calls == [[
        "reduce",
        "--instrument-config", str(tmp_path / "config/carr-sans-30m.yaml"),
        "--batch-config", str(tmp_path / "config/batch.yaml"),
        "--sample-info", str(tmp_path / "config/sample_info.yaml"),
        "--output-dir", str(tmp_path / "output"),
    ]]
    assert "操作完成。" in messages


@pytest.mark.parametrize(
    ("selection", "expected_command"),
    [("3", "calibrate-beam-center"), ("4", "calibrate-detector-distance")],
)
def test_interactive_calibration_report_to_console(
        tmp_path,
        selection,
        expected_command,
):
    calls = []
    interactive_module.run_interactive(
        lambda arguments: calls.append(arguments) or 0,
        application_directory=tmp_path,
        input_fn=scripted_input([selection, "", "", "", "", "", "", "0"]),
        output_fn=lambda message: None,
    )

    assert calls[0][0] == expected_command
    assert calls[0][-2:] == ["--measurement-index", "0"]
    assert "--output" not in calls[0]


def test_interactive_transmission_accepts_index_target_and_report(tmp_path):
    calls = []
    interactive_module.run_interactive(
        lambda arguments: calls.append(arguments) or 0,
        application_directory=tmp_path,
        input_fn=scripted_input([
            "2", "", "", "", "1", "2", "reports/transmission.yaml", "y", "", "0",
        ]),
        output_fn=lambda message: None,
    )

    assert calls[0][-7:] == [
        "--measurement-index", "1",
        "--target", "empty-cell",
        "--output", str(tmp_path / "reports/transmission.yaml"),
        "--overwrite",
    ]


def test_interactive_invalid_selection_does_not_run_command(tmp_path):
    messages = []
    assert interactive_module.run_interactive(
        lambda arguments: pytest.fail("no command should run"),
        application_directory=tmp_path,
        input_fn=scripted_input(["invalid", "0"]),
        output_fn=messages.append,
    ) == 0
    assert "无效选项，请输入 0–4。" in messages


def test_main_enters_menu_only_without_arguments_on_tty(monkeypatch):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    captured = []
    monkeypatch.setattr(cli_module.sys, "stdin", Terminal())
    monkeypatch.setattr(
        interactive_module,
        "run_interactive",
        lambda callback, *, application_directory: captured.append(
            (callback, application_directory)
        ) or 23,
    )

    assert cli_module.main([]) == 23
    assert captured == [(cli_module.main, Path.cwd())]


def test_frozen_menu_resolves_defaults_beside_executable(monkeypatch, tmp_path):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    directories = []
    monkeypatch.setattr(cli_module.sys, "stdin", Terminal())
    monkeypatch.setattr(cli_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(cli_module.sys, "executable", str(tmp_path / "sans-reduce.exe"))
    monkeypatch.setattr(
        interactive_module,
        "run_interactive",
        lambda callback, *, application_directory: directories.append(
            application_directory
        ) or 0,
    )

    assert cli_module.main([]) == 0
    assert directories == [tmp_path]


def test_main_without_tty_retains_argument_error(monkeypatch):
    monkeypatch.setattr(cli_module.sys, "stdin", io.StringIO())
    with pytest.raises(SystemExit) as error:
        cli_module.main([])
    assert error.value.code == 2
