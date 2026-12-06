"""
起飞策略 — 候选池构建 (两套策略共用一次扫描)

对每只股票逐日(无未来函数)计算:
  1) 标签: 未来 15 个交易日内收盘涨停次数 (lu_next15 / lu_next30 / 最大连板)
  2) 2buy 宽松候选: 周四(跌2%或炸板) + 周五触跌停 + 两日换手>10% + 前20日有涨停/炸板
  3) 横盘宽松候选: 最近 W(5~12) 日收盘振幅<=15% 且 收盘>开盘占比>=60%
     记录横盘天数/振幅/小红天数/量能/位置/近期涨停次数等特征

输出:
  strategy_blast/data/cand_2buy.parquet
  strategy_blast/data/cand_sideways.parquet

用法:
  python3 strategy_blast/build_candidates.py
"""

import os
import sys
import glob
import numpy as np
import pandas as pd
from multiprocessing import Pool
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.paths import ENRICHED_DIR, CAND_DIR, CAND_2BUY, CAND_SIDEWAYS
from core.params import CAND_2BUY_PARAMS, CAND_SIDEWAYS_PARAMS

WARMUP = 120
FWD = 15            # 标签窗口
FWD_MAX = 30        # 额外统计窗口


def _rolling_sum(arr, w):
    return pd.Series(arr).rolling(w, min_periods=1).sum().to_numpy()


def _streak(arr):
    """连续 1 的长度 (arr 为 0/1)"""
    out = np.zeros(len(arr), dtype=np.int32)
    c = 0
    for i, v in enumerate(arr):
        c = c + 1 if v else 0
        out[i] = c
    return out


def scan_stock(path):
    try:
        df = pd.read_parquet(path)
    except Exception:
        return None, None
    n = len(df)
    if n < WARMUP + FWD + 20:
        return None, None
    df = df.sort_values("date").reset_index(drop=True)
    # 丢弃价格为 0 的行(停牌日新浪返回 0, 会让下面 close/low 做分母时产生 inf)
    df = df[(df["close"] > 0) & (df["low"] > 0) & (df["high"] > 0)].reset_index(drop=True)
    n = len(df)
    if n < WARMUP + FWD + 20:
        return None, None
    name = str(df["name"].iloc[-1])
    if "ST" in name.upper():
        return None, None
    code = str(df["code"].iloc[0]).split(".")[-1].zfill(6)

    close = df["close"].to_numpy("float64")
    open_ = df["open"].to_numpy("float64")
    high = df["high"].to_numpy("float64")
    low = df["low"].to_numpy("float64")
    pct = df["pct"].to_numpy("float64")
    turn = df["turnover"].to_numpy("float64")
    amount = df["amount"].to_numpy("float64")
    fcap = df["float_cap_yi"].to_numpy("float64")
    lu = df["close_up"].fillna(False).to_numpy().astype(np.int8)
    tu = df["touch_up"].fillna(False).to_numpy().astype(np.int8)
    td = df["touch_down"].fillna(False).to_numpy().astype(np.int8)
    cld = df["close_down"].fillna(False).to_numpy().astype(np.int8)
    zb = df["zhaban_up"].fillna(False).to_numpy().astype(np.int8)
    dates = df["date"].to_numpy()
    idx = np.arange(n)

    # ================= 标签: 未来涨停次数 =================
    prefix = np.concatenate([[0], np.cumsum(lu)]).astype(np.int32)

    def fwd_cnt(k):
        i1 = idx + 1
        i2 = np.minimum(idx + 1 + k, n)
        return prefix[i2] - prefix[i1]

    lu_next5, lu_next10 = fwd_cnt(5), fwd_cnt(10)
    lu_next15, lu_next30 = fwd_cnt(FWD), fwd_cnt(FWD_MAX)

    # 未来 N 日最大涨幅 (以信号日收盘为基准)
    fut_hi = pd.Series(high).shift(-1).rolling(FWD, min_periods=1).max().shift(-(FWD - 1))
    fwd_max_ret = (fut_hi.to_numpy() / close - 1.0) * 100.0

    # ================= 当日及历史上下文特征 =================
    s_close = pd.Series(close)
    ret_5 = (s_close / s_close.shift(5) - 1).to_numpy() * 100
    ret_20 = (s_close / s_close.shift(20) - 1).to_numpy() * 100
    ret_60 = (s_close / s_close.shift(60) - 1).to_numpy() * 100
    hi60 = pd.Series(high).rolling(60, min_periods=20).max().to_numpy()
    lo60 = pd.Series(low).rolling(60, min_periods=20).min().to_numpy()
    pos_60 = close / hi60
    dd_60 = (close / hi60 - 1) * 100
    amp_60 = (hi60 / lo60 - 1) * 100
    amt_ma5 = pd.Series(amount).rolling(5, min_periods=1).mean().to_numpy()
    amt_ma20 = pd.Series(amount).rolling(20, min_periods=1).mean().to_numpy()
    vol_ratio = amt_ma5 / np.maximum(amt_ma20, 1.0)
    turn_ma5 = pd.Series(turn).rolling(5, min_periods=1).mean().to_numpy()
    turn_ma20 = pd.Series(turn).rolling(20, min_periods=1).mean().to_numpy()

    lu_cnt_10 = _rolling_sum(lu, 10)
    lu_cnt_20 = _rolling_sum(lu, 20)
    tu_cnt_20 = _rolling_sum(tu, 20)
    max_streak_20 = pd.Series(_streak(lu)).rolling(20, min_periods=1).max().to_numpy()
    last_lu = np.maximum.accumulate(np.where(lu > 0, idx, -1))
    last_lu_prev = np.concatenate([[-1], last_lu[:-1]])
    days_since_lu = np.where(last_lu_prev >= 0, idx - last_lu_prev, 999)

    red = (close > open_).astype(np.int8)          # 小红K (收盘>开盘)
    consec_red = _streak(red)
    red_cnt_20 = _rolling_sum(red, 20)

    # ================= 新增: 涨停基因 / 低位 / 放量 特征 =================
    s_amt = pd.Series(amount)
    amt_ma5 = s_amt.rolling(5, min_periods=1).mean().to_numpy()
    amt_ma20 = s_amt.rolling(20, min_periods=1).mean().to_numpy()
    amt_ma60 = s_amt.rolling(60, min_periods=5).mean().to_numpy()
    s_turn = pd.Series(turn)
    turn_ma60 = s_turn.rolling(60, min_periods=5).mean().to_numpy()
    s_hi = pd.Series(high)
    s_lo = pd.Series(low)
    hi250 = s_hi.rolling(250, min_periods=60).max().to_numpy()
    lo250 = s_lo.rolling(250, min_periods=60).min().to_numpy()

    lu60 = _rolling_sum(lu, 60)
    lu120 = _rolling_sum(lu, 120)
    lu250 = _rolling_sum(lu, 250)
    st = _streak(lu)
    maxstreak120 = pd.Series(st).rolling(120, min_periods=10).max().to_numpy()
    big3 = st >= 3
    last3 = np.maximum.accumulate(np.where(big3, idx, -1))
    last3_prev = np.concatenate([[-1], last3[:-1]])
    days_since_streak3 = np.where(last3_prev >= 0, idx - last3_prev, 999)

    dd250 = (close / np.maximum(hi250, 1e-9) - 1) * 100          # 距250日高点%
    pos250 = close / np.maximum(hi250, 1e-9)
    ret250 = (s_close / s_close.shift(250) - 1).to_numpy() * 100
    low250_dist = (close / np.maximum(lo250, 1e-9) - 1) * 100    # 距250日低点%
    amt_now5 = amount / np.maximum(amt_ma20, 1.0)                # 当日 成交额/20日均 (放量倍数)
    amt_now5d = amount / np.maximum(amt_ma5, 1.0)
    amt_20_60 = amt_ma20 / np.maximum(amt_ma60, 1.0)
    turn_ratio = turn / np.maximum(pd.Series(turn).rolling(20, min_periods=1).mean().to_numpy(), 0.1)
    amp_today = (high - low) / np.maximum(df["preclose"].to_numpy("float64"), 1e-9) * 100
    break20 = (close > s_close.shift(1).rolling(20, min_periods=5).max().to_numpy()).astype(np.int8)
    break60 = (close > s_close.shift(1).rolling(60, min_periods=10).max().to_numpy()).astype(np.int8)
    rng20 = ((s_close.rolling(20, min_periods=10).max() /
              np.maximum(s_close.rolling(20, min_periods=10).min(), 1e-9) - 1) * 100).to_numpy()

    # ================= 新增: 竞价代理特征 (集合竞价量无历史数据, 用开盘价特征代理) ====
    preclose = df["preclose"].to_numpy("float64")
    vwap = amount / np.maximum(df["volume"].to_numpy("float64"), 1.0)
    gap_pct = (open_ / np.maximum(preclose, 1e-9) - 1) * 100            # 竞价高开幅度
    open_pos = (open_ - low) / np.maximum(high - low, 1e-9)             # 开盘在当日区间位置
    open_vwap = (open_ / np.maximum(vwap, 1e-9) - 1) * 100              # 开盘 vs 当日均价
    prev_lu = np.concatenate([[0], lu[:-1]])
    prev_lu_gap = np.where(prev_lu > 0, gap_pct, np.nan)                # 昨日涨停→今日竞价溢价
    gap5 = pd.Series(gap_pct).rolling(5, min_periods=1).mean().to_numpy()  # 近5日平均高开

    base_ok = (idx >= WARMUP) & (fcap >= 8.0) & (amount >= 0.8e8) & \
              (close >= 1.5) & (close <= 80.0)


    out2, outs = [], []
    cap = CAND_2BUY_PARAMS
    sw = CAND_SIDEWAYS_PARAMS

    # ================= 策略一: 2buy 宽松候选 =================
    wd = df["date"].dt.weekday.to_numpy()
    nxt_wd = np.concatenate([wd[1:], [-1]])
    is_thu = (wd == 3) & (nxt_wd == 4)
    sh = lambda a: np.concatenate([a[1:], [np.nan]])       # 次日(周五)
    n_turn, n_amount, n_pct, n_fcap = sh(turn), sh(amount), sh(pct), sh(fcap)
    n_td = np.concatenate([td[1:], [0]])
    n_cld = np.concatenate([cld[1:], [0]])
    n_high, n_pre = sh(high), sh(df["preclose"].to_numpy("float64"))
    n_ld, n_open = sh(df["limit_down_price"].to_numpy("float64")), sh(open_)
    n_close = sh(close)
    prior_tu = pd.Series(tu).shift(1).rolling(cap["prior_lookback"],
                                             min_periods=1).sum().to_numpy()

    m = (is_thu & base_ok
         & ((pct <= cap["thu_drop_pct"]) | (zb > 0))
         & (turn > cap["turnover_min"]) & (n_turn > cap["turnover_min"])
         & (n_td > 0) & (prior_tu >= 1)
         & (n_amount >= 0.8e8) & (n_fcap >= 8.0))
    m = m & ~np.isnan(n_turn)

    for i in np.where(m)[0]:
        j = i + 1                                    # 周五
        out2.append((
            code, name, dates[i], dates[j],
            pct[i], zb[i], turn[i],
            (high[i] - low[i]) / df["preclose"].iloc[i] * 100,
            n_pct[i], n_close[i] / n_pre[i] * 100 - 100,
            n_turn[i], n_cld[i],
            n_high[i] / n_pre[i] * 100 - 100,
            (n_close[i] / close[i - 1] - 1) * 100 if i > 0 else np.nan,
            n_amount[i] / 1e8, n_fcap[i], close[i],
            lu_cnt_10[i], lu_cnt_20[i], tu_cnt_20[i], max_streak_20[i],
            days_since_lu[i], ret_20[i], pos_60[i], dd_60[i], vol_ratio[i],
            turn_ma20[i],
            lu_next5[j], lu_next10[j], lu_next15[j], lu_next30[j], fwd_max_ret[j],
            int(n_open[i] <= n_ld[i] + 0.011),
            # ---- 涨停基因 / 低位 / 放量 (以周五为信号日) ----
            lu60[j], lu120[j], lu250[j], maxstreak120[j], days_since_streak3[j],
            dd250[j], pos250[j], ret250[j], low250_dist[j],
            amt_now5[j], amt_now5d[j], amt_20_60[j], turn_ratio[j], turn_ma60[j],
            amp_today[j], tu[j], break20[j], break60[j], rng20[j],
            # ---- 竞价代理 (周五为信号日) ----
            gap_pct[j], open_pos[j], open_vwap[j], prev_lu_gap[j], gap5[j],
        ))



    # ================= 策略二: 横盘宽松候选 =================
    s_close_s = pd.Series(close)
    s_red = pd.Series(red)
    best_w = np.zeros(n, dtype=np.int16)
    best_rng = np.full(n, np.nan)
    best_red = np.full(n, np.nan)
    for w in range(sw["w_max"], sw["w_min"] - 1, -1):
        rmax = s_close_s.rolling(w, min_periods=w).max().to_numpy()
        rmin = s_close_s.rolling(w, min_periods=w).min().to_numpy()
        rng = rmax / np.maximum(rmin, 1e-9) - 1
        rr = s_red.rolling(w, min_periods=w).mean().to_numpy()
        ok = (rng <= sw["range_max"]) & (rr >= sw["red_ratio_min"]) & (best_w == 0)
        best_w[ok] = w
        best_rng[ok] = rng[ok] * 100
        best_red[ok] = rr[ok] * 100

    m2 = (best_w > 0) & base_ok
    for i in np.where(m2)[0]:
        w = int(best_w[i])
        lo_w = max(0, i - w + 1)
        outs.append((
            code, name, dates[i], close[i], w, best_rng[i], best_red[i],
            consec_red[i], red_cnt_20[i],
            ret_5[i], ret_20[i], ret_60[i], pos_60[i], dd_60[i], amp_60[i],
            vol_ratio[i], turn[i], turn_ma5[i], turn_ma20[i], amount[i] / 1e8,
            fcap[i],
            lu_cnt_10[i], lu_cnt_20[i], max_streak_20[i], days_since_lu[i],
            lu[lo_w:i + 1].sum(), tu[lo_w:i + 1].sum(),
            (np.max(high[lo_w:i + 1]) / np.min(low[lo_w:i + 1]) - 1) * 100,
            lu_next5[i], lu_next10[i], lu_next15[i], lu_next30[i], fwd_max_ret[i],
            # ---- 涨停基因 / 低位 / 放量 (以信号日为基准) ----
            lu60[i], lu120[i], lu250[i], maxstreak120[i], days_since_streak3[i],
            dd250[i], pos250[i], ret250[i], low250_dist[i],
            amt_now5[i], amt_now5d[i], amt_20_60[i], turn_ratio[i], turn_ma60[i],
            amp_today[i], tu[i], break20[i], break60[i], rng20[i],
            # ---- 竞价代理 (信号日) ----
            gap_pct[i], open_pos[i], open_vwap[i], prev_lu_gap[i], gap5[i],
        ))



    return (out2 if out2 else None), (outs if outs else None)


NEWCOLS = ["lu60", "lu120", "lu250", "maxstreak120", "days_since_streak3",
           "dd250", "pos250", "ret250", "low250_dist",
           "amt_now", "amt_now_d", "amt_20_60", "turn_ratio", "turn_ma60",
           "amp_today", "touch_today", "break20", "break60", "rng20",
           "gap_pct", "open_pos", "open_vwap", "prev_lu_gap", "gap5"]


COL2 = ["code", "name", "thu_date", "fri_date", "thu_pct", "thu_zhaban",
        "thu_turn", "thu_amp", "fri_pct", "fri_low_pct", "fri_turn",
        "fri_close_ld", "fri_high_pct", "two_day_drop", "fri_amt_yi", "float_cap",
        "price", "lu_cnt_10", "lu_cnt_20", "tu_cnt_20", "max_streak_20",
        "days_since_lu", "ret_20", "pos_60", "dd_60", "vol_ratio", "turn_ma20",
        "lu_next5", "lu_next10", "lu_next15", "lu_next30", "fwd_max_ret",
        "fri_one_word"] + NEWCOLS

COLS = ["code", "name", "date", "close", "w", "rng_pct", "red_ratio",
        "consec_red", "red_cnt_20", "ret_5", "ret_20", "ret_60", "pos_60",
        "dd_60", "amp_60", "vol_ratio", "turn", "turn_ma5", "turn_ma20",
        "amt_yi", "float_cap", "lu_cnt_10", "lu_cnt_20", "max_streak_20",
        "days_since_lu", "lu_in_window", "tu_in_window", "hl_range_window",
        "lu_next5", "lu_next10", "lu_next15", "lu_next30", "fwd_max_ret"] + NEWCOLS



def main():
    files = sorted(glob.glob(os.path.join(ENRICHED_DIR, "*.parquet")))
    print(f"候选池构建: {len(files)} 只")
    os.makedirs(CAND_DIR, exist_ok=True)

    rows2, rows_s = [], []
    with Pool(min(24, os.cpu_count())) as pool:
        for r2, rs in tqdm(pool.imap_unordered(scan_stock, files, chunksize=20),
                           total=len(files), desc="扫描", unit="只"):
            if r2:
                rows2.extend(r2)
            if rs:
                rows_s.extend(rs)

    df2 = pd.DataFrame(rows2, columns=COL2)
    df2["thu_date"] = pd.to_datetime(df2["thu_date"])
    df2["fri_date"] = pd.to_datetime(df2["fri_date"])
    from strategy_blast.add_context import add_context
    try:
        df2 = add_context(df2, "fri_date")
    except Exception as ex:
        print(f"  [WARN] 2buy 上下文特征失败: {ex}")
    df2.to_parquet(CAND_2BUY, index=False)
    print(f"  2buy 候选: {len(df2):,} 组 × {df2.shape[1]} 列 -> {CAND_2BUY}")

    dfs = pd.DataFrame(rows_s, columns=COLS)
    dfs["date"] = pd.to_datetime(dfs["date"])
    try:
        dfs = add_context(dfs, "date")
    except Exception as ex:
        print(f"  [WARN] 横盘 上下文特征失败: {ex}")
    dfs.to_parquet(CAND_SIDEWAYS, index=False)

    print(f"  横盘候选: {len(dfs):,} 组 × {dfs.shape[1]} 列 -> {CAND_SIDEWAYS}")



if __name__ == "__main__":
    main()

