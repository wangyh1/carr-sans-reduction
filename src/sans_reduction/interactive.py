"""Interactive console entry point for launches without CLI arguments."""

from collections.abc import Callable, Sequence
from pathlib import Path
import traceback
from typing import Optional


def run_interactive(
        run_command: Callable[[Sequence[str]], int],
        *,
        application_directory: Path,
        input_fn: Callable[[str], str] = input,
        output_fn: Callable[[str], None] = print,
) -> int:
    """Prompt for common workflows while reusing the existing CLI commands."""

    choices = {
        "1": "reduce",
        "2": "calculate-transmission",
        "3": "calibrate-beam-center",
        "4": "calibrate-detector-distance",
        "5": "reduce-files",
    }
    output_fn("CARR SANS 数据规约  |  输入 0 退出")
    output_fn(f"工作目录：{application_directory}")
    while True:
        output_fn("\n1 旧配置批量规约  2 计算透射率  3 标定束心  4 标定样探距  5 选文件规约  0 退出")
        try:
            selection = input_fn("请选择操作：").strip()
        except (EOFError, KeyboardInterrupt):
            output_fn("\n已退出。")
            return 0
        if selection == "0":
            output_fn("已退出。")
            return 0
        if selection not in choices:
            output_fn("无效选项，请输入 0–5。")
            continue

        try:
            arguments = _prompt_arguments(
                choices[selection],
                application_directory=application_directory,
                input_fn=input_fn,
                output_fn=output_fn,
            )
            exit_code = run_command(arguments)
            output_fn("操作完成。" if exit_code == 0 else "操作失败，请检查上方信息。")
        except (EOFError, KeyboardInterrupt):
            output_fn("\n已取消本次操作。")
        except SystemExit as error:
            output_fn(f"参数无效（退出码 {error.code}），请检查上方信息。")
        except Exception:
            traceback.print_exc()
            output_fn("发生意外错误，详情见上方信息。")

        try:
            input_fn("按 Enter 返回菜单…")
        except (EOFError, KeyboardInterrupt):
            output_fn("\n已退出。")
            return 0


def _prompt_arguments(
        command: str,
        *,
        application_directory: Path,
        input_fn: Callable[[str], str],
        output_fn: Callable[[str], None],
) -> list[str]:
    """Collect the common parameters for one existing CLI subcommand."""

    if command == "reduce-files":
        return _prompt_file_arguments(input_fn)

    output_fn("请填写配置路径；按 Enter 使用方括号中的默认值。")
    arguments = [command]
    for flag, label, default in (
        ("--instrument-config", "仪器配置", "config/carr-sans-30m.yaml"),
        ("--batch-config", "批次配置", "config/batch.yaml"),
        ("--sample-info", "样品信息", "config/sample_info.yaml"),
    ):
        arguments.extend((
            flag,
            _prompt_path(
                label,
                default=default,
                application_directory=application_directory,
                input_fn=input_fn,
            ),
        ))

    if command == "reduce":
        arguments.extend((
            "--output-dir",
            _prompt_path(
                "结果目录",
                default="output",
                application_directory=application_directory,
                input_fn=input_fn,
            ),
        ))
        if _confirm("允许覆盖已有结果", input_fn=input_fn):
            arguments.append("--overwrite")
        return arguments

    index = _prompt_measurement_index(input_fn=input_fn, output_fn=output_fn)
    arguments.extend(("--measurement-index", str(index)))
    if command == "calculate-transmission":
        while True:
            target = input_fn("透射率目标：1 样品 / 2 空 Cell [1]：").strip()
            if target in {"", "1"}:
                arguments.extend(("--target", "sample"))
                break
            if target == "2":
                arguments.extend(("--target", "empty-cell"))
                break
            output_fn("请输入 1 或 2。")

    report = _prompt_path(
        "报告 YAML 路径（留空则显示在窗口中）",
        default=None,
        application_directory=application_directory,
        input_fn=input_fn,
    )
    if report is not None:
        arguments.extend(("--output", report))
        if _confirm("允许覆盖已有报告", input_fn=input_fn):
            arguments.append("--overwrite")
    return arguments


def _prompt_file_arguments(input_fn: Callable[[str], str]) -> list[str]:
    """Collect a file task and dispatch it to the shared CLI adapter."""
    arguments = ["reduce-files"]
    for flag, label in (("settings", "规约配置文件"), ("sample-name", "样品名"),
                        ("sample-scattering", "样品散射文件"), ("thickness", "厚度 / mm"),
                        ("wavelength", "波长 / Å"), ("aperture", "光阑 / mm")):
        arguments.extend(("--" + flag, input_fn(label + "：").strip().strip('"')))
    for flag, label in (("mask", "MASK 文件"), ("empty-cell-scattering", "空 Cell 散射"),
                        ("sample-direct", "样品直射束"), ("empty-cell-direct", "空 Cell 直射束"),
                        ("air-direct", "空气直射束"), ("attenuator-transmission", "空气直射束衰减片透过率")):
        value = input_fn(label + "（不需要时留空）：").strip().strip('"')
        if value:
            arguments.extend(("--" + flag, value))
    method = input_fn("束心方法：1 标样环 / 2 直射束 [1]：").strip()
    if method not in ("", "1", "2"):
        raise ValueError("束心方法请输入 1 或 2。")
    arguments.extend(("--center-method", "direct_center" if method == "2" else "ring_center"))
    arguments.extend(("--center-files", input_fn("束心标定文件：").strip().strip('"')))
    if method == "2":
        arguments.extend(("--roi", *input_fn("ROI x最小 x最大 y最小 y最大：").split()))
    distance = input_fn("样探距方法：1 offset+dtz / 2 标样环 [1]：").strip()
    if distance == "2":
        arguments.extend(("--distance-files", input_fn("距离标定文件：").strip().strip('"'),
                          "--d-spacing", input_fn("参考晶面间距 / Å：").strip()))
    elif distance in ("", "1"):
        arguments.extend(("--distance-offset", input_fn("已核准 offset / mm：").strip(),
                          "--offset-source", input_fn("offset 来源：").strip()))
    else:
        raise ValueError("样探距方法请输入 1 或 2。")
    output = input_fn("输出目录 [output]：").strip().strip('"') or "output"
    arguments.extend(("--output-dir", output))
    return arguments


def _prompt_path(
        label: str,
        *,
        default: Optional[str],
        application_directory: Path,
        input_fn: Callable[[str], str],
) -> Optional[str]:
    suffix = f" [{default}]" if default is not None else ""
    raw = input_fn(f"{label}{suffix}：").strip()
    value = raw if raw else default
    if value is None:
        return None
    path = Path(value.removeprefix('"').removesuffix('"'))
    if not path.is_absolute():
        path = application_directory / path
    return str(path.resolve())


def _prompt_measurement_index(
        *,
        input_fn: Callable[[str], str],
        output_fn: Callable[[str], None],
) -> int:
    while True:
        raw = input_fn("测量序号（从 0 开始）[0]：").strip()
        if not raw:
            return 0
        try:
            index = int(raw)
        except ValueError:
            output_fn("请输入非负整数。")
            continue
        if index >= 0:
            return index
        output_fn("请输入非负整数。")


def _confirm(label: str, *, input_fn: Callable[[str], str]) -> bool:
    return input_fn(f"{label}？[y/N]：").strip().casefold() in {"y", "yes"}
