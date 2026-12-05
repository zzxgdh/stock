#!/usr/bin/env python3
"""首次初始化数据（代码仓库里没有数据，跑这个把数据拉下来）

    python3 scripts/bootstrap.py                  # 全量(3062只, 1~3小时)
    python3 scripts/bootstrap.py --limit 200      # 只初始化前200只(快速验证)
    python3 scripts/bootstrap.py --skip-lhb       # 跳过龙虎榜(省时间)
"""

import os
import sys
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import update


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 只股票(调试)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--skip-lhb", action="store_true")
    a = ap.parse_args()
    update.run(stages=["bootstrap"], workers=a.workers, limit=a.limit)
    print("\n初始化完成。启动服务: bash run.sh")


if __name__ == "__main__":
    main()
