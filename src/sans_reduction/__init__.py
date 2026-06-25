"""carr-sans-reduction：CARR堆SANS谱仪原始探测器数据 -> I(q)曲线处理工具。

这个文件集中管理两件事：
1. 版本号：从已安装包的元数据读取，避免和 pyproject.toml 里的版本号出现
   两份不同步的"真相来源"。
2. 公共API：等 io.py / reduction.py 实现后，把面向用户的函数在这里 re-export，
   这样用户可以直接 `import sans_reduction as sr; sr.compute_iq(...)`，
   不需要知道内部具体是哪个子模块实现的。
"""

from importlib.metadata import PackageNotFoundError, version

try:
    # 注意：这里填的是 pyproject.toml [project].name 里的安装名（带短横线的
    # "carr-sans-reduction"），不是这个import包名 "sans_reduction"，两者不一样。
    __version__ = version("carr-sans-reduction")
except PackageNotFoundError:
    # 包还没被 `pip install -e .` 安装时的兜底值（比如直接跑源码、某些CI场景）
    __version__ = "0.0.0+unknown"

# TODO: io.py / reduction.py 实现后，在这里暴露面向用户的公共API，例如：
# from sans_reduction.io import read_raw_file, write_iq_curve
# from sans_reduction.reduction import compute_iq

__all__ = [
    "__version__",
    # TODO: 把上面 re-export 的函数名加进来，例如：
    # "compute_iq", "read_raw_file", "write_iq_curve"
]
