# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Prebuild the per-run message index for the last N days of every workload (the server also does this at startup).

    AWS_PROFILE=<profile> .venv/bin/python scripts/build_index.py [--days 30]
"""

import argparse
import logging
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core import config  # noqa: E402
from tools import hour_index  # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--days", type=int, default=30)
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING)
    os.umask(0o077)               # the index holds samples of log lines: private to this user
    config.load_config()
    t0 = time.monotonic()
    for r in hour_index.warm_once(args.days):
        print(f"{r['workload']:24} runs={r['runs']:4}  built={r['built']:4}  {r['seconds']:6.1f}s")
    print(f"total {time.monotonic() - t0:.0f}s")


if __name__ == "__main__":
    main()
