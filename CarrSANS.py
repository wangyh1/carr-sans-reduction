#!/usr/bin/env python3


import os, sys
cpath = os.getcwd()
sys.path.append(cpath + r'/src')

import argparse
import logging


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)


def main():
    pass


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        logger.info("Program stopped manually by user")
        sys.exit(0)
    except Exception as e:
        logger.error(f"Program exited abnormally: {str(e)}", exc_info=True)
        sys.exit(1)
