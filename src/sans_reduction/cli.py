"""命令行入口：读取CARR SANS原始数据文件，输出 I(q) 曲线。

设计原则：这里只负责"解析参数 -> 配置日志 -> 调用核心逻辑 -> 写输出文件"，
不写具体算法。算法实现放在 io.py（文件读写）和 reduction.py（q计算/径向平均）里，
这样核心逻辑可以脱离命令行被单独测试，或者以后被其他接口（notebook、GUI）复用。
"""

import argparse
import logging
from pathlib import Path

from sans_reduction.logging_config import setup_logging

# TODO: 实现 io.py / reduction.py 后取消注释
# from sans_reduction.io import read_raw_file, write_iq_curve
# from sans_reduction.reduction import compute_iq

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sans-reduce",
        description="将CARR SANS原始探测器数据处理为 I(q) 曲线",
    )
    parser.add_argument("input", type=Path, help="原始数据txt文件路径")
    parser.add_argument(
        "-o", "--output", type=Path, required=True, help="输出I(q)文件路径"
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true",
        help="输出DEBUG级别日志（排查问题用，默认只输出INFO及以上）",
    )
    parser.add_argument(
        "--log-file", type=Path, default=None,
        help="同时把日志写入指定文件（方便批处理时回溯某次运行记录）",
    )
    # TODO: 后续可以按需增加，例如：
    # parser.add_argument("--bins", type=int, default=100, help="q分bin数量")
    # parser.add_argument("--mask", type=Path, help="mask文件路径")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    setup_logging(verbose=args.verbose, log_file=args.log_file)

    logger.info("开始处理：%s -> %s", args.input, args.output)

    if not args.input.exists():
        logger.error("输入文件不存在：%s", args.input)
        raise SystemExit(1)

    # TODO: 替换成真正的处理流程，例如：
    # header, matrix = read_raw_file(args.input)
    # logger.debug("读取到头文件参数：%s", header)
    # q, intensity = compute_iq(header, matrix)
    # write_iq_curve(args.output, q, intensity)
    # logger.info("写出 %d 个q点 -> %s", len(q), args.output)

    logger.info("[占位] 处理完成：%s -> %s", args.input, args.output)


if __name__ == "__main__":
    main()
