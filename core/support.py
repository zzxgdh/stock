"""
涨停支撑法 — 候选池构建

用户口径:
  低位出现过 1 个或 2 个涨停, 之后出现一根「放量、收盘涨跌幅在 -3% ~ +3%」的K线,
  并且这根K线**支撑住**(不跌破涨停日收盘), 后续继续上涨走出多板。

候选(信号日 = 那根"支撑K线"):
  days_since_lu  1~4    最近一次涨停在 1~4 个交易日前
  lu_prev5       1 或 2  最近 5 个交易日内涨停次数
  pct            -3 ~ +3 当日收盘涨跌幅
  amt_now        >= 1.2  当日成交额 / 20日均额 (放量)
  hold_lu        >= -3%  收盘相对"最近涨停日收盘"的回撤不超过 3% (支撑住)
  price <= 100, float_cap < 500

标签: lu_next5/10/15/20 (之后涨停次数), fwd_max_ret (15日最大涨幅%)

输出: strategy_blast/data/cand_support.parquet
用法: python3 strategy_blast/build_support.py
"""

import os
import sys
import glob
import numpy as np
import pandas as pd
from multiprocessing import Pool
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.paths import ENRICHED_DIR, CAND_DIR, CAND_SUPPORT
from core.params import SUPPORT_CAND

OUT = CAND_SUPPORT
WARMUP = SUPPORT_CAND['warmup']
LOOK_BACK = SUPPORT_CAND['look_back']
DS_MIN, DS_MAX = SUPPORT_CAND['ds_min'], SUPPORT_CAND['ds_max']
PCT_MIN, PCT_MAX = SUPPORT_CAND['pct_min'], SUPPORT_CAND['pct_max']
AMT_MIN = SUPPORT_CAND['amt_min']
HOLD_MIN = SUPPORT_CAND['hold_min']


def _streak(a):
    out = np.zeros(len(a), dtype=np.int32)
    c = 0
    for i, v in enumerate(a):
        c = c + 1 if v else 0
        out[i] = c
    return out


def scan(path):
    try:
        df = pd.read_parquet(path)
    except Exception:
        return None
    n = len(df)
    if n < WARMUP + 60:
        return None
    df = df.sort_values("date").reset_index(drop=True)
    # 丢弃价格为 0 的行(停牌日新浪返回 0, 做分母会产生 inf)
    df = df[(df["close"] > 0) & (df["low"] > 0) & (df["high"] > 0)].reset_index(drop=True)
    n = len(df)
    if n < WARMUP + 60:
        return None
    name = str(df["name"].iloc[-1])
    if "ST" in name.upper():
        return None
    code = str(df["code"].iloc[0]).split(".")[-1].zfill(6)

    c = df["close"].to_numpy("float64")
    h = df["high"].to_numpy("float64")
    l = df["low"].to_numpy("float64")
    o = df["open"].to_numpy("float64")
    pct = df["pct"].to_numpy("float64")
    turn = df["turnover"].to_numpy("float64")
    amt = df["amount"].to_numpy("float64")
    fcap = df["float_cap_yi"].to_numpy("float64")
    pc = df["preclose"].to_numpy("float64")
    lu = df["close_up"].fillna(False).to_numpy().astype(np.int8)
    dates = df["date"].to_numpy()
    idx = np.arange(n)

    st = _streak(lu)
    last_lu = np.maximum.accumulate(np.where(lu > 0, idx, -1))
    last_lu_prev = np.concatenate([[-1], last_lu[:-1]])
    days_since = idx - last_lu_prev
    lu_prev5 = pd.Series(lu).shift(1).rolling(LOOK_BACK, min_periods=1).sum().to_numpy()

    lu_close = np.where(last_lu_prev >= 0, c[np.maximum(last_lu_prev, 0)], np.nan)
    lu_streak = np.where(last_lu_prev >= 0, st[np.maximum(last_lu_prev, 0)], 0)
    hold_lu = (c / np.maximum(lu_close, 1e-9) - 1) * 100

    # 量能 / 位置 / 涨跌
    s_amt = pd.Series(amt)
    amt_ma5 = s_amt.rolling(5, min_periods=1).mean().to_numpy()
    amt_ma20 = s_amt.rolling(20, min_periods=1).mean().to_numpy()
    amt_ma60 = s_amt.rolling(60, min_periods=5).mean().to_numpy()
    amt_now = amt / np.maximum(amt_ma20, 1.0)
    turn_ma5 = pd.Series(turn).rolling(5, min_periods=1).mean().to_numpy()
    turn_ma20 = pd.Series(turn).rolling(20, min_periods=1).mean().to_numpy()
    s_c = pd.Series(c)
    hi120 = pd.Series(h).rolling(120, min_periods=20).max().to_numpy()
    lo120 = pd.Series(l).rolling(120, min_periods=20).min().to_numpy()
    pos120 = (c - lo120) / np.maximum(hi120 - lo120, 1e-9) * 100
    w15h = pd.Series(h).rolling(15, min_periods=5).max().to_numpy()
    w15l = pd.Series(l).rolling(15, min_periods=5).min().to_numpy()
    gain15 = (w15h / np.maximum(w15l, 1e-9) - 1) * 100
    dd15 = (c / np.maximum(w15h, 1e-9) - 1) * 100
    ret_5 = (s_c / s_c.shift(5) - 1).to_numpy() * 100
    ret_20 = (s_c / s_c.shift(20) - 1).to_numpy() * 100
    lu60 = pd.Series(lu).rolling(60, min_periods=1).sum().to_numpy()
    maxst120 = pd.Series(st).rolling(120, min_periods=10).max().to_numpy()
    gap = (o / np.maximum(pc, 1e-9) - 1) * 100
    open_pos = (o - l) / np.maximum(h - l, 1e-9)
    rng20 = ((s_c.rolling(20, min_periods=10).max() /
              np.maximum(s_c.rolling(20, min_periods=10).min(), 1e-9) - 1) * 100).to_numpy()

    # 标签
    prefix = np.concatenate([[0], np.cumsum(lu)]).astype(np.int32)

    def fwd(k):
        return prefix[np.minimum(idx + 1 + k, n)] - prefix[idx + 1]

    lu5, lu10, lu15, lu20 = fwd(5), fwd(10), fwd(15), fwd(20)
    lu30 = fwd(30)

    fh = pd.Series(h).shift(-1).rolling(15, min_periods=1).max().shift(-14).to_numpy()
    fwd_max_ret = (fh / c - 1.0) * 100

    m = ((idx >= WARMUP) & (days_since >= DS_MIN) & (days_since <= DS_MAX)
         & (lu_prev5 >= 1) & (lu_prev5 <= 2) & (lu_streak >= 1)
         & (pct >= PCT_MIN) & (pct <= PCT_MAX)
         & (amt_now >= AMT_MIN) & (hold_lu >= HOLD_MIN)
         & (fcap < 500) & (c <= 100) & (c >= 1.5) & (amt >= 0.5e8))
    rows = []
    for i in np.where(m)[0]:
        rows.append((
            code, name, dates[i], c[i], pct[i], turn[i], amt_now[i],
            int(lu_prev5[i]), int(lu_streak[i]), int(days_since[i]),
            float(hold_lu[i]), float(pos120[i]), float(gain15[i]), float(dd15[i]),
            float(ret_5[i]), float(ret_20[i]), float(fcap[i]),
            float(lu60[i]), float(maxst120[i]), float(turn_ma5[i]), float(turn_ma20[i]),
            float(amt_ma5[i] / max(amt_ma60[i], 1.0)), float(gap[i]), float(open_pos[i]),
            float(rng20[i]),
            int(lu5[i]), int(lu10[i]), int(lu15[i]), int(lu20[i]),
            float(fwd_max_ret[i]), int(lu30[i]),
        ))
    return rows if rows else None


COLS = ["code", "name", "date", "close", "pct", "turn", "amt_now",
        "lu_prev5", "lu_streak", "days_since", "hold_lu", "pos120", "gain15", "dd15",
        "ret_5", "ret_20", "float_cap", "lu60", "maxst120", "turn_ma5", "turn_ma20",
        "amt_5_60", "gap_pct", "open_pos", "rng20",
        "lu_next5", "lu_next10", "lu_next15", "lu_next20", "fwd_max_ret", "lu_next30"]



def main():
    files = sorted(glob.glob(os.path.join(ENRICHED_DIR, "*.parquet")))
    print(f"涨停支撑法 候选池: {len(files)} 只")
    os.makedirs(CAND_DIR, exist_ok=True)
    rows = []
    with Pool(min(24, os.cpu_count())) as pool:
        for r in tqdm(pool.imap_unordered(scan, files, chunksize=20),
                      total=len(files), desc="扫描", unit="只"):
            if r:
                rows.extend(r)
    df = pd.DataFrame(rows, columns=COLS)
    df["date"] = pd.to_datetime(df["date"])
    try:
        from core.context import add_context
        df = add_context(df, "date")
    except Exception as ex:
        print(f"  [WARN] 上下文特征失败: {ex}")
    df = df.sort_values(["date", "code"]).reset_index(drop=True)
    df.to_parquet(OUT, index=False)
    print(f"  候选 {len(df):,} 组 × {df.shape[1]} 列 -> {OUT}")
    for k in (10, 15):
        c4 = int((df[f"lu_next{k}"] >= 4).sum())
        print(f"  之后 {k} 日内 >=4 板: {c4:,} ({c4/max(len(df),1)*100:.2f}%)")


if __name__ == "__main__":
    main()

