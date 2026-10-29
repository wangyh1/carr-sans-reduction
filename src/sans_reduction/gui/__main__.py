"""Application entry point of the Qt6 desktop front end.

Launched without arguments this module opens the main window.  ``--selftest``
builds the window, initialises logging and exits with status 0 without ever
showing it, which lets the release script smoke-test the frozen executable in
non-interactive sessions.
"""

import argparse
import io
import logging
import os
from pathlib import Path
import sys
import traceback
from typing import Optional, Sequence


_LOGGER = logging.getLogger(__name__)


def _application_directory() -> Path:
    """Return the directory that relative paths are anchored to."""

    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def _install_stream_fallbacks() -> None:
    """Give the process writable stdout/stderr in a windowed build."""

    if sys.stdout is None:
        sys.stdout = io.StringIO()
    if sys.stderr is None:
        sys.stderr = io.StringIO()


def _default_log_file(application_directory: Path) -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else application_directory
    return root / "carr-sans-reduction" / "logs" / "gui.log"


def _install_exception_hook() -> None:
    def hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        _LOGGER.error(
            "Unhandled exception",
            exc_info=(exc_type, exc_value, exc_tb),
        )
        detail = "".join(
            traceback.format_exception(exc_type, exc_value, exc_tb)
        )
        print(detail, file=sys.stderr)

    sys.excepthook = hook


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sans-reduce-gui",
        description="CARR SANS 数据规约桌面端",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="输出 DEBUG 日志",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="日志文件路径（默认写入用户日志目录）",
    )
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="构造主窗口后立即退出，用于发布冒烟测试",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the application and return a process exit code."""

    _install_stream_fallbacks()
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = _build_parser().parse_args(arguments)
    application_directory = _application_directory()

    from sans_reduction.logging_config import setup_logging

    log_file = args.log_file or _default_log_file(application_directory)
    try:
        setup_logging(verbose=args.verbose, log_file=log_file)
    except OSError as error:
        print(f"Failed to configure logging: {error}", file=sys.stderr)

    _install_exception_hook()
    _LOGGER.info(
        "GUI starting: directory=%s version=%s",
        application_directory,
        _package_version(),
    )

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from sans_reduction.gui.main_window import MainWindow

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    application = QApplication.instance() or QApplication(
        [sys.argv[0] if sys.argv else "sans-reduce-gui"]
    )
    application.setApplicationName("CARR SANS Reduction")
    application.setOrganizationName("CARR")

    window = MainWindow(application_directory)
    if args.selftest:
        _LOGGER.info("GUI selftest completed.")
        return 0
    window.show()
    return application.exec()


def _package_version() -> str:
    try:
        from sans_reduction import __version__

        return __version__
    except Exception:  # noqa: BLE001 - version is informational only
        return "unknown"


if __name__ == "__main__":
    raise SystemExit(main())
