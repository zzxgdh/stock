#!/usr/bin/env python3
"""首次初始化数据（代码仓库里没有数据，跑这个把数据拉下来）

    python3 scripts/bootstrap.py                  # 全量(3062只, 1~3小时)
    python3 scripts/bootstrap.py --limit 200      # 只初始化前200只(快速验证)
    python3 scripts/bootstrap.py --skip-lhb       # 跳过龙虎榜(省时间)
    python3 scripts/bootstrap.py --force          # 忽略"已有任务在跑"强制启动
    python3 scripts/bootstrap.py --reset-status   # 只清掉卡住的状态, 不跑数据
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
    ap.add_argument("--raw-sleep", type=float, default=None,
                    help=f"每次行情请求后的间隔秒(默认 {update.RAW_SLEEP}); 被限流时加大")
    ap.add_argument("--skip-lhb", action="store_true")
    ap.add_argument("--force", action="store_true", help="忽略正在运行的任务, 强制启动")
    ap.add_argument("--reset-status", action="store_true", help="只重置卡住的状态")
    a = ap.parse_args()

    if a.reset_status:
        update.reset_status("bootstrap --reset-status")
        return

    st = update.read_status()
    if st.get("state") == "running" and not update._status_is_live(st):
        print("· 检测到上次任务异常中断, 已自动重置状态")
    r = update.run(stages=["bootstrap"], workers=a.workers, limit=a.limit,
                   force=a.force, raw_sleep=a.raw_sleep)
    if isinstance(r, dict) and r.get("skipped"):
        print("\n⚠ 没有执行：还有一个更新任务在跑")
        print("  看进度:  cat data/status/update_status.json")
        print("  确实是僵尸(ps 里没有该进程)时:  python3 scripts/bootstrap.py --reset-status")
        return
    print("\n初始化完成。启动服务: bash run.sh")


if __name__ == "__main__":
    main()

