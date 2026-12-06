"""预生成网页用的信号表

流程: 形态筛选 -> 补「低位/股性」指标(前15日涨幅/回落、120日位置) -> 低位硬过滤 -> 落盘

输出: web/data/signals_2buy.parquet / web/data/signals_sideways.parquet
      只保留 2020-01-01 之后的信号 + 展示所需字段

用法: python3 web/build_signals.py
"""

import os
import sys
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.rules import STRATEGIES, KEEP
from core.params import LOWPOS, SIGNAL_START
from core.lowpos import add_lowpos
from core.winrate import add_win_rate


from core.paths import SIGNAL_DIR as DATA
START = SIGNAL_START


def apply_lowpos(d):
    """低位硬过滤: 120日位置 <= pos120_max, 且排除 (涨幅>30% 且 回落>=30%) 的过山车"""
    m = d["pos120"].notna() & (d["pos120"] <= LOWPOS["pos120_max"])
    overheat = (d["gain15"] > LOWPOS["overheat_gain"]) & (d["dd15"] <= LOWPOS["overheat_dd"])
    return d[m & ~overheat].copy(), int((~m).sum()), int((m & overheat).sum())


def main():
    os.makedirs(DATA, exist_ok=True)
    print(f"低位过滤: pos120 <= {LOWPOS['pos120_max']} ; 排除 (前15日涨幅>"
          f"{LOWPOS['overheat_gain']}% 且 回落<={LOWPOS['overheat_dd']}%)")
    for key, cfg in STRATEGIES.items():
        raw = cfg["builder"]()
        raw = raw[raw["date"] >= pd.Timestamp(START)].copy()
        if "pos120" in raw.columns and raw["pos120"].notna().any():
            # 支撑法在候选池里已算好低位指标, 不再重复扫描
            d, n_pos, n_hot = apply_lowpos(raw)
        else:
            raw = add_lowpos(raw, "date")
            d, n_pos, n_hot = apply_lowpos(raw)

        pf = cfg.get("post")
        if pf is not None:
            keep = pf(d)
            n_post = int((~keep.fillna(False)).sum())
            d = d[keep.fillna(False)].copy()
        else:
            n_post = 0

        cols = [c for c in KEEP if c in d.columns]
        d = d[cols].sort_values(["date", "score"], ascending=[True, False])
        d = add_win_rate(d, key)
        d["date"] = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")
        out = os.path.join(DATA, f"signals_{key}.parquet")
        d.to_parquet(out, index=False)
        print(f"  {key}: 形态候选 {len(raw):,} -> 低位过滤后 {len(d) + n_post:,} "
              f"(位置偏高剔除 {n_pos:,} / 过山车剔除 {n_hot:,})"
              + (f" -> 二阶过滤后 {len(d):,} (剔除 {n_post:,})" if n_post else "")
              + f" | {d['date'].min()} ~ {d['date'].max()} | {d['date'].nunique()} 个交易日")
        print("     子类型: " + ", ".join(f"{k}:{v}"
                                        for k, v in d["subtype"].value_counts().items()))
        print("     胜率: 均值 {:.1f}% 中位 {:.1f}% 最高 {:.1f}%".format(
            d["win_rate"].mean(), d["win_rate"].median(), d["win_rate"].max()))



if __name__ == "__main__":
    main()
