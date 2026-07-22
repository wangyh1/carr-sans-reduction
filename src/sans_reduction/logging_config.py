"""日志配置中心。

只应该在程序入口（cli.py 的 main()）调用一次 setup_logging()。
其他模块不需要关心这里的实现，只需要在文件顶部写：

    import logging
    logger = logging.getLogger(__name__)

然后正常调用 logger.debug(...) / logger.info(...) / logger.warning(...) / logger.error(...)。

注意：库代码（io / reduction / corrections）本身绝不能调用 logging.basicConfig()
或本模块的 setup_logging()——日志配置的决定权应该完全留给调用方（CLI 入口，或者
导入这个包的 notebook / 其他脚本），否则会和调用方自己的日志设置冲突。
"""

import logging
import sys
from pathlib import Path
from typing import Optional


def setup_logging(verbose: bool = False, log_file: Optional[Path] = None) -> None:
    """配置全局日志行为，仅供程序入口调用。

    Args:
        verbose: True 时输出 DEBUG 级别日志（排查问题用），否则只输出 INFO 及以上。
        log_file: 如果提供路径，日志会同时写入该文件（追加模式不丢历史记录，
            方便批处理时回溯某次运行的完整日志）。
    """
    level = logging.DEBUG if verbose else logging.INFO

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_file is not None:
        log_file = Path(log_file)
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(
            log_file,
            mode="a",
            encoding="utf-8",
        ))

    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
        force=True,  # 防止重复调用时日志重复输出（比如测试中多次调用）
    )
    logging.getLogger(__name__).debug(
        "Logging configured: level=%s log_file=%s",
        logging.getLevelName(level),
        log_file,
    )
