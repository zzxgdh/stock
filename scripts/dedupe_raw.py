#!/usr/bin/env python3
"""清理 raw CSV 里的重复日期行 + 修复末行残缺

背景:
  历史上 raw 阶段有几次被重复执行 / 被 Ctrl-C 打断, 导致部分 CSV 里
  同一天出现两行(甚至历史被追加了两遍), 或末行是写了一半的残行。
  enrich 读的时候会去重(keep last), 所以信号不受影响, 但文件会膨胀,
  而且 _last_date 可能被残行骗到。

做法:
  每只股票: 保留表头, 按日期去重(保留最后一条), 丢掉字段数不足的残行,
            原子写回(先写 .tmp 再 replace)。
用法:
  python3 scripts/dedupe_raw.py --check     # 只看有多少需要处理
  python3 scripts/dedupe_raw.py             # 真处理
"""

import argparse
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import paths as P


def clean_file(path):
    """返回 (原行数, 新行数, 是否改动)"""
    with open(path, encoding="utf-8-sig") as f:
        raw = f.read().split("\n")
    head = raw[0]
    body = []
    for ln in raw[1:]:
        ln = ln.strip()
        if not ln:
            continue
        parts = ln.split(",")
        if len(parts) < 8 or len(parts[0]) != 10 or parts[0][4] != "-":
            continue                      # 残行/脏行
        body.append((parts[0], ln))
    n0 = len(body)
    seen = {}
    for d, ln in body:                    # 同一天保留最后一条
        seen[d] = ln
    lines = [ln for _, ln in sorted(seen.items())]
    n1 = len(lines)
    changed = (n1 != len(raw) - 1 - raw[1:].count(""))
    if not changed and all(a[1] == b for a, b in zip(body, lines)) and n0 == n1:
        return n0, n1, False
    tmp = path + ".tmp"
    st = os.stat(path)
    with open(tmp, "w", encoding="utf-8-sig") as f:
        f.write(head + "\n")
        if lines:
            f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
    # 保留原 mtime: 内容逻辑上没变(去重保留最后一条, 与 enrich 的读法一致),
    # 这样下次 enrich 不会因为这批文件被无谓重算
    os.utime(path, (st.st_atime, st.st_mtime))
    return n0, n1, True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只统计, 不写文件")
    a = ap.parse_args()

    files = sorted(glob.glob(os.path.join(P.RAW_DIR, "*.csv")))
    todo, removed, err = 0, 0, 0
    for i, f in enumerate(files, 1):
        try:
            if a.check:
                with open(f, encoding="utf-8-sig") as fh:
                    rows = [x for x in fh.read().split("\n")[1:] if x.strip()]
                dates = [x.split(",")[0] for x in rows if len(x.split(",")) >= 8]
                dup = len(dates) - len(set(dates))
                bad = len(rows) - len(dates)
                if dup or bad:
                    todo += 1
                    removed += dup + bad
            else:
                n0, n1, ch = clean_file(f)
                if ch:
                    todo += 1
                    removed += (n0 - n1)
        except Exception:
            err += 1
        if i % 1000 == 0:
            print(f"  ... {i}/{len(files)}", flush=True)
    verb = "需要清理" if a.check else "已清理"
    print(f"{verb}: {todo} 只 / 去掉 {removed} 行 / 出错 {err} 只")
    if a.check:
        print("确认后去掉 --check 再跑一次")


if __name__ == "__main__":
    main()
