#!/usr/bin/env python3
"""清理 data/raw/a_stock_daily_all 里「非规范文件名」的 CSV

场景: 公司改名/退市后, 同一代码会同时存在 旧名.csv 和 新名.csv
      或是 stock_list 里已经没有的代码
做法: 每个代码只保留一个文件(优先保留数据最多的那个), 并重命名成 stock_list 里的规范名,
      其余的移到 /tmp/raw_extra (不删除, 可回滚)

用法:
    python3 scripts/clean_raw_names.py            # 只预览
    python3 scripts/clean_raw_names.py --run      # 真执行
"""
import argparse
import glob
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import paths as P


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--out", default="/tmp/raw_extra")
    a = ap.parse_args()

    want = {}
    for line in open(P.STOCK_LIST_TXT, encoding="utf-8"):
        p = line.strip().split("\t")
        if len(p) >= 2 and len(p[0]) == 6:
            want[p[0]] = p[1].strip()

    by_code = {}
    for f in glob.glob(os.path.join(P.RAW_DIR, "*.csv")):
        by_code.setdefault(os.path.basename(f).split("_")[0], []).append(f)

    rename, move, keep, unknown = [], [], 0, []
    for code, files in by_code.items():
        canon = os.path.join(P.RAW_DIR, f"{code}_{want[code]}.csv") if code in want else None
        if len(files) == 1:
            if canon is None:
                # 不在名单里(名单可能漏抓) —— 有数据就保留, 空的才移出
                if os.path.getsize(files[0]) > 1024:
                    unknown.append(files[0])
                    keep += 1
                else:
                    move.append(files[0])
            elif files[0] != canon:
                rename.append((files[0], canon))
                keep += 1
            else:
                keep += 1
            continue
        files.sort(key=lambda p: -os.path.getsize(p))
        best = files[0]
        if canon and best != canon:
            rename.append((best, canon))
        keep += 1
        for f in files:
            if f != best and f != canon:
                move.append(f)

    print(f"总文件 {sum(len(v) for v in by_code.values())} / 代码 {len(by_code)} / 名单 {len(want)}")
    print(f"保留(规范化) {keep} 个; 重命名 {len(rename)} 个; 移出 {len(move)} 个")
    if unknown:
        print(f"名单外的代码(有数据, 保留): {len(unknown)} 个 -> "
              + ", ".join(os.path.basename(f) for f in unknown[:8]))
    for src, dst in rename[:10]:
        print(f"  rename: {os.path.basename(src)} -> {os.path.basename(dst)}")
    for f in move[:10]:
        print(f"  move  : {os.path.basename(f)}")

    if not a.run:
        print("\n预览模式, 未改动任何文件。确认后加 --run")
        return

    os.makedirs(a.out, exist_ok=True)
    for src, dst in rename:
        if os.path.exists(dst):
            os.remove(dst)          # 目标多是 seed 出来的空文件
        os.rename(src, dst)
    for f in move:
        if os.path.exists(f):
            shutil.move(f, os.path.join(a.out, os.path.basename(f)))
    print(f"\n完成: 重命名 {len(rename)}, 移出 {len(move)} -> {a.out}")
    print(f"现在文件数: {len(glob.glob(os.path.join(P.RAW_DIR, '*.csv')))}")


if __name__ == "__main__":
    main()
