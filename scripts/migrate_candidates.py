#!/usr/bin/env python3
"""把旧的单文件候选池切成「按年份分片」的目录版（1.8G 小内存机器增量必需）

    data/candidates/cand_sideways.parquet   (220 万行, 读一次要 1GB+)
        ↓
    data/candidates/cand_sideways/2001.parquet ... 2026.parquet
    (增量只重写当年那一片; 读取时按年份+列裁剪, 内存几十 MB)

原单文件保留不删（确认没问题后可手动删），随时可回滚。

用法:
    python3 scripts/migrate_candidates.py              # 迁移三个候选池
    python3 scripts/migrate_candidates.py --kind sideways
    python3 scripts/migrate_candidates.py --check      # 只检查现状, 不迁移
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import candstore


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", default="all", help="2buy / sideways / support / all")
    ap.add_argument("--check", action="store_true", help="只看现状")
    ap.add_argument("--batch", type=int, default=200000, help="每批读取行数(内存相关)")
    a = ap.parse_args()

    kinds = list(candstore.KINDS) if a.kind == "all" else [a.kind]
    for k in kinds:
        legacy = candstore.legacy_path(k)
        has = candstore.has_parts(k)
        ys = candstore.years(k) if has else []
        print(f"[{k}] 旧单文件: {'有' if os.path.exists(legacy) else '无'} | "
              f"分片: {len(ys)} 个年份 {ys[:3]}{'...' if len(ys) > 3 else ''}")
    if a.check:
        return

    for k in kinds:
        if candstore.has_parts(k):
            print(f"[{k}] 已有分片, 跳过")
            continue
        if not os.path.exists(candstore.legacy_path(k)):
            print(f"[{k}] 没有旧文件, 跳过（等 candidates 阶段直接产分片）")
            continue
        n = candstore.migrate(k, batch_rows=a.batch)
        ys = candstore.years(k)
        print(f"[{k}] 迁移完成: {n:,} 行 → {len(ys)} 个年份分片 "
              f"({ys[0]}~{ys[-1]})")
        for y in ys:
            p = candstore.part_path(k, y)
            print(f"    {os.path.basename(p):>14s}  {os.path.getsize(p)/1e6:7.2f} MB")


if __name__ == "__main__":
    main()
