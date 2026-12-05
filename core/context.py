"""
起飞策略 — 外部上下文特征 (板块共振 / 概念共振 / 龙虎榜)

在 build_candidates.py 产出候选表之后调用 (main 末尾), 给候选行补齐:
  [板块] sec_lu(同行业当日涨停数) sec_tu sec_max_streak sec_pct
         sec_lu_5d(近5日) sec_lu_ratio(板块涨停占比) sec_rank
  [概念] con_lu_max / con_lu_sum / con_tu_max / con_n / con_lu_5d_max
  [龙虎榜] lhb_cnt_5 / lhb_cnt_10 / lhb_net_10(亿) / days_since_lhb / lhb_inst

用法 (一般由 build_candidates 自动调用):
  from strategy_blast.add_context import add_context
  cand = add_context(cand, date_col)
"""

import os
import sys
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.paths import SECTOR_MAP, BOARD_MAP, SECTOR_DAILY, BOARD_DAILY, LHB_PARQUET as LHB



def _add_sector(cand, date_col):
    if not (os.path.exists(SECTOR_MAP) and os.path.exists(SECTOR_DAILY)):
        return cand
    sm = pd.read_csv(SECTOR_MAP, dtype={"code": str})
    sm["code"] = sm["code"].str.zfill(6)
    sd = pd.read_parquet(SECTOR_DAILY)
    sd["date"] = pd.to_datetime(sd["date"])
    cand = cand.merge(sm, on="code", how="left")
    cand["_sd"] = pd.to_datetime(cand[date_col])
    cand = cand.merge(sd, left_on=["_sd", "industry"], right_on=["date", "industry"],
                      how="left", suffixes=("", "_sd"))
    cand = cand.drop(columns=["_sd", "date_sd"], errors="ignore")
    if "sec_lu" in cand.columns:
        cand["sec_rank"] = cand.groupby(date_col)["sec_lu"].rank(pct=True)
    return cand


def _board_members():
    bm = pd.read_csv(BOARD_MAP, dtype={"code": str})
    bm["code"] = bm["code"].str.zfill(6)
    return bm[["code", "board_name"]].drop_duplicates()


def _add_concept(cand, date_col):
    """板块/概念共振: 取该股所属板块中「当日涨停家数」的最大值/合计"""
    if not (os.path.exists(BOARD_MAP) and os.path.exists(BOARD_DAILY)):
        return cand
    ex = _board_members()
    cd = pd.read_parquet(BOARD_DAILY)
    cd["date"] = pd.to_datetime(cd["date"])

    base = cand[["code", date_col]].copy()
    base["_row"] = np.arange(len(base))
    base = base.rename(columns={date_col: "date"})
    base["date"] = pd.to_datetime(base["date"])
    m = base.merge(ex, on="code", how="inner").merge(cd, on=["date", "board_name"], how="left")
    if len(m) == 0:
        return cand
    for c in ("board_lu", "board_tu", "board_lu_5d", "board_lu_ratio"):
        m[c] = m[c].fillna(0)
    agg = m.groupby("_row").agg(con_lu_max=("board_lu", "max"),
                                con_lu_sum=("board_lu", "sum"),
                                con_tu_max=("board_tu", "max"),
                                con_n=("board_name", "nunique"),
                                con_lu_5d_max=("board_lu_5d", "max"),
                                con_lu_ratio_max=("board_lu_ratio", "max"))
    return cand.join(agg, how="left")



def _add_lhb(cand, date_col):
    if not os.path.exists(LHB):
        return cand
    lb = pd.read_parquet(LHB)
    lb["date"] = pd.to_datetime(lb["date"])
    lb = lb.sort_values(["code", "date"])
    cand = cand.reset_index(drop=True)

    cnt5 = np.zeros(len(cand))
    cnt10 = np.zeros(len(cand))
    net10 = np.zeros(len(cand))
    since = np.full(len(cand), 999, dtype=np.int32)

    # 机构席位标记: 上榜原因/解读里含"机构"
    inst_keys = set()
    for col in ("reason", "explain"):
        if col in lb.columns:
            s = lb[lb[col].astype(str).str.contains("机构", na=False)]
            inst_keys |= set(zip(s["code"].to_numpy(), pd.to_datetime(s["date"]).to_numpy()))
    inst = np.zeros(len(cand), dtype=np.int8)

    lb_by_code = {}
    for c, g in lb.groupby("code"):
        lb_by_code[c] = (np.asarray(g["date"].values, dtype="datetime64[D]"),
                         g["net_buy"].to_numpy("float64"))

    cvals = cand["code"].to_numpy()
    dvals = pd.to_datetime(cand[date_col]).to_numpy()
    for i in range(len(cand)):
        arr = lb_by_code.get(cvals[i])
        if arr is None:
            continue
        dates, nb = arr
        d0 = np.datetime64(dvals[i], "D")
        hi = np.searchsorted(dates, d0, side="right")
        lo10 = np.searchsorted(dates, d0 - np.timedelta64(10, "D"), side="left")
        lo5 = np.searchsorted(dates, d0 - np.timedelta64(5, "D"), side="left")
        cnt10[i] = hi - lo10
        cnt5[i] = hi - lo5
        if hi > lo10:
            net10[i] = np.nansum(nb[lo10:hi]) / 1e8
        if hi > 0:
            since[i] = int((d0 - dates[hi - 1]).astype(int))
        # 机构: 近10日任一次含机构
        for k in range(lo10, hi):
            if (cvals[i], dates[k].astype("datetime64[ns]")) in inst_keys:
                inst[i] = 1
                break
    cand["lhb_cnt_5"] = cnt5
    cand["lhb_cnt_10"] = cnt10
    cand["lhb_net_10"] = net10
    cand["days_since_lhb"] = since
    cand["lhb_inst"] = inst
    return cand


def add_context(cand: pd.DataFrame, date_col: str) -> pd.DataFrame:
    if len(cand) == 0:
        return cand
    cand = cand.reset_index(drop=True)
    cand = _add_sector(cand, date_col)
    cand = _add_concept(cand, date_col)
    cand = _add_lhb(cand, date_col)
    return cand

