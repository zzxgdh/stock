#!/usr/bin/env python3
"""增量更新数据（页面「更新数据」按钮走的是同一套 core.update）

    python3 scripts/update.py                          # raw+enrich+candidates+signals+xlsx
    python3 scripts/update.py --stages xlsx            # 只导近一周 xlsx
    python3 scripts/update.py --stages raw,enrich
    python3 scripts/update.py --lookback 60 --workers 8
    python3 scripts/update.py --stages candidates --full    # 全量重算候选池
"""

import os
import sys
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import update


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default=",".join(update.UPDATE_STAGES))
    ap.add_argument("--lookback", type=int, default=update.DEFAULT_LOOKBACK)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--full", action="store_true", help="候选池全量重算")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 只(调试)")
    a = ap.parse_args()
    stages = [s.strip() for s in a.stages.split(",") if s.strip()]
    update.run(stages=stages, lookback=a.lookback, workers=a.workers,
               full=a.full, limit=a.limit)


if __name__ == "__main__":
    main()
