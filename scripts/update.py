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
    ap.add_argument("--raw-sleep", type=float, default=None,
                    help=f"每次行情请求后的间隔秒(默认 {update.RAW_SLEEP}); 被限流时加大")
    ap.add_argument("--full", action="store_true", help="候选池全量重算")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 只(调试)")
    ap.add_argument("--force", action="store_true", help="忽略正在运行的任务, 强制启动")
    ap.add_argument("--reset-status", action="store_true", help="只重置卡住的状态")
    a = ap.parse_args()

    if a.reset_status:
        update.reset_status("update --reset-status")
        return

    st = update.read_status()
    if st.get("state") == "running" and not update._status_is_live(st):
        print("· 检测到上次任务异常中断, 已自动重置状态")
    stages = [s.strip() for s in a.stages.split(",") if s.strip()]
    r = update.run(stages=stages, lookback=a.lookback, workers=a.workers,
                   full=a.full, limit=a.limit, force=a.force, raw_sleep=a.raw_sleep)
    if isinstance(r, dict) and r.get("skipped"):
        print("\n⚠ 没有执行：还有一个更新任务在跑")
        print("  看进度:  cat data/status/update_status.json")
        print("  确实是僵尸时:  python3 scripts/update.py --reset-status")


if __name__ == "__main__":
    main()
