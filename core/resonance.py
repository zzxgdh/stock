"""
起飞策略 — 板块/概念共振特征构建

为什么要有这一步:
  "连板高度"很大程度由题材/板块资金决定: 同一板块当天多少只涨停、板块最高连板、
  该股所属概念当天涨停家数 —— 这些是K线形态给不了的"资金在场"证据。

数据来源:
  行业归属: data/sector_map.csv   (新浪行业板块, fetch_sector.py)
  概念归属: data/concept_map.csv  (同花顺概念, fetch_sector.py --with-concept)
  个股日线: strategy_2buy/data/enriched/*.parquet (含涨停/触板/连续板标记)

产出:
  data/sector_daily.parquet     date, industry, sec_lu, sec_tu, sec_max_streak,
                                sec_pct, sec_lu_5d, sec_lu_ratio
  data/concept_daily.parquet    date, concept, con_lu, con_tu

用法: python3 strategy_blast/build_resonance.py
"""

import os
import sys
import glob
import numpy as np
import pandas as pd
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.paths import (ENRICHED_DIR, MAP_DIR, SECTOR_MAP, BOARD_MAP,
                        SECTOR_DAILY, BOARD_DAILY)




def load_panel():
    """读取全部个股的 (code, date, lu, tu, streak, pct) —— 只保留必要列"""
    rows = []
    files = sorted(glob.glob(os.path.join(ENRICHED_DIR, "*.parquet")))
    for f in tqdm(files, desc="读取日线", unit="只"):
        try:
            d = pd.read_parquet(f, columns=["code", "date", "close_up", "touch_up",
                                            "pct", "turnover", "amount"])
        except Exception:
            continue
        d["code"] = d["code"].astype(str).str.split(".").str[-1].str.zfill(6)
        rows.append(d)
    df = pd.concat(rows, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    df["lu"] = df["close_up"].fillna(False).astype(np.int8)
    df["tu"] = df["touch_up"].fillna(False).astype(np.int8)
    df = df.sort_values(["code", "date"]).reset_index(drop=True)
    # 连续板
    st = np.zeros(len(df), dtype=np.int32)
    prev_code = None
    c = 0
    for i, (code, v) in enumerate(zip(df["code"].to_numpy(), df["lu"].to_numpy())):
        if code != prev_code:
            c = 0
            prev_code = code
        c = c + 1 if v else 0
        st[i] = c
    df["streak"] = st
    return df[["code", "date", "lu", "tu", "streak", "pct", "turnover", "amount"]]


def build_sector(df):
    if not os.path.exists(SECTOR_MAP):
        print("  缺 sector_map.csv, 跳过行业共振")
        return
    sm = pd.read_csv(SECTOR_MAP, dtype={"code": str})
    sm["code"] = sm["code"].str.zfill(6)
    d = df.merge(sm, on="code", how="inner")
    g = d.groupby(["date", "industry"]).agg(
        sec_lu=("lu", "sum"), sec_tu=("tu", "sum"),
        sec_max_streak=("streak", "max"), sec_pct=("pct", "mean"),
        sec_n=("code", "size")).reset_index()
    g = g.sort_values(["industry", "date"])
    g["sec_lu_5d"] = (g.groupby("industry")["sec_lu"]
                      .rolling(5, min_periods=1).sum().reset_index(level=0, drop=True))
    g["sec_lu_ratio"] = g["sec_lu"] / g["sec_n"]
    g["sec_tu_5d"] = (g.groupby("industry")["sec_tu"]
                      .rolling(5, min_periods=1).sum().reset_index(level=0, drop=True))
    g.to_parquet(SECTOR_DAILY, index=False)
    print(f"  行业共振: {len(g):,} 行 / {g['industry'].nunique()} 个行业 -> sector_daily.parquet")


def build_boards(df):
    """个股板块/概念共振: 每(日期,板块)统计涨停家数/触板家数, 再映射回个股"""
    if not os.path.exists(BOARD_MAP):
        print("  缺 board_map.csv, 跳过板块共振")
        return
    bm = pd.read_csv(BOARD_MAP, dtype={"code": str})
    bm["code"] = bm["code"].str.zfill(6)
    bm = bm[["code", "board_name"]].drop_duplicates()
    print(f"  板块成员: {len(bm):,} 条 / {bm['board_name'].nunique()} 个板块")

    lu = df.loc[df["lu"] == 1, ["code", "date", "lu"]]
    m = lu.merge(bm, on="code", how="inner")
    g = m.groupby(["date", "board_name"]).agg(board_lu=("lu", "sum")).reset_index()

    tu = df.loc[df["tu"] == 1, ["code", "date"]]
    t = (tu.merge(bm, on="code", how="inner")
         .groupby(["date", "board_name"]).size().rename("board_tu").reset_index())
    g = g.merge(t, on=["date", "board_name"], how="left").fillna({"board_tu": 0})

    size = bm.groupby("board_name").size().rename("board_n").reset_index()
    g = g.merge(size, on="board_name", how="left")
    g = g.sort_values(["board_name", "date"])
    g["board_lu_5d"] = (g.groupby("board_name")["board_lu"]
                        .rolling(5, min_periods=1).sum().reset_index(level=0, drop=True))
    g["board_lu_ratio"] = g["board_lu"] / g["board_n"].clip(lower=1)
    g.to_parquet(BOARD_DAILY, index=False)
    print(f"  板块共振: {len(g):,} 行 (稀疏) -> board_daily.parquet")


def main():
    df = load_panel()
    print(f"  个股面板: {len(df):,} 行 / {df['code'].nunique()} 只")
    build_sector(df)
    build_boards(df)



if __name__ == "__main__":
    main()
