"""
经验胜率 (替代原来的「分数」)

思路:
  每个信号给一个「历史命中率」, 用 同策略 × 子类型 × 强度分档 的历史统计得到,
  样本不足时向子类型均值收缩 (Bayesian 式平滑), 避免小样本极端值。

命中口径 (与各策略详情一致):
  2buy / 横盘  : 信号日后 15 个交易日内收盘涨停 >= 3 板
  涨停支撑法   : 信号日后 20 个交易日内收盘涨停 >= 4 板

输出列: win_rate (百分比, 1 位小数), win_n (该档历史样本数)
"""

import numpy as np
import pandas as pd

from core.params import WINRATE_LABEL as LABEL, WINRATE_MIN_BUCKET, WINRATE_SMOOTH
MIN_BUCKET = WINRATE_MIN_BUCKET      # 单档最少样本, 不足则回退到子类型均值
SMOOTH = WINRATE_SMOOTH         # 平滑强度(等效虚拟样本数)


def add_win_rate(df: pd.DataFrame, strategy: str) -> pd.DataFrame:
    if len(df) == 0:
        return df
    col, thr = LABEL.get(strategy, ("lu_next15", 3))
    if col not in df.columns:
        df["win_rate"] = np.nan
        df["win_n"] = 0
        return df
    d = df.copy()
    d["_hit"] = (d[col] >= thr).astype(float)
    # 子类型内的强度分档 (低/中/高)
    d["_sb"] = d.groupby("subtype")["score"].transform(
        lambda s: pd.qcut(s.rank(method="first"), 3, labels=["低", "中", "高"])
        if s.notna().sum() >= 6 else pd.Series(["中"] * len(s), index=s.index))
    sub_mean = d.groupby("subtype")["_hit"].mean()
    sub_n = d.groupby("subtype")["_hit"].size()
    bucket = d.groupby(["subtype", "_sb"], observed=True)["_hit"].agg(["mean", "size"])

    def rate(row):
        base = float(sub_mean.get(row["subtype"], d["_hit"].mean()))
        key = (row["subtype"], row["_sb"])
        if key in bucket.index:
            m, n = bucket.loc[key]
            if n >= MIN_BUCKET:
                # 向子类型均值平滑
                return (float(m) * n + base * SMOOTH) / (n + SMOOTH), int(n)
        return base, int(sub_n.get(row["subtype"], 0))

    vals = d.apply(rate, axis=1, result_type="expand")
    df["win_rate"] = (vals[0] * 100).round(1)
    df["win_n"] = vals[1].astype(int)
    return df.drop(columns=[c for c in ("_hit", "_sb") if c in df.columns])
