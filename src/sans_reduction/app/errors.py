"""Turn workflow exceptions into short, user-facing explanations."""

from typing import Optional


_EXPECTED_ERRORS = (
    FileNotFoundError,
    FileExistsError,
    NotImplementedError,
    TypeError,
    ValueError,
    OSError,
)


def describe_exception(error: BaseException) -> str:
    """Return a one-paragraph explanation suitable for a dialog or log line."""

    message = str(error).strip()
    headline = _headline(error)
    if not message:
        return headline
    return f"{headline}\n\n{message}"


def _headline(error: BaseException) -> str:
    if isinstance(error, FileNotFoundError):
        return "找不到文件或目录。"
    if isinstance(error, FileExistsError):
        return "目标文件已存在，且未允许覆盖。"
    if isinstance(error, NotImplementedError):
        return "该功能尚未实现，请关闭对应配置项。"
    if isinstance(error, PermissionError):
        return "没有访问该路径的权限。"
    if isinstance(error, OSError):
        return "文件系统操作失败。"
    if isinstance(error, ValueError):
        return "配置或数据校验失败。"
    if isinstance(error, TypeError):
        return "配置或数据类型不正确。"
    return "发生未预期的错误。"


def is_expected_error(error: BaseException) -> bool:
    """Return whether the CLI treats this error as a normal command failure."""

    return isinstance(error, _EXPECTED_ERRORS)


def summarize(error: Optional[BaseException]) -> str:
    """Return an empty string for ``None`` and the description otherwise."""

    return "" if error is None else describe_exception(error)


__all__ = [
    "describe_exception",
    "is_expected_error",
    "summarize",
]
