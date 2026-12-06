"""
起飞策略 — 板块/概念共振特征构建

为什么要有这一步:
  "连板高度"很大程度由题材/板块资金决定: 同一板块当天多少只涨停、板块最高连板、
  该股所属概念当天涨停家数 —— 这些是K线形态给不了的"资金在场"证据。

数据来源:
  行业归属: data/maps/sector_map.csv   (新浪行业板块)
  概念归属: data/maps/board_map.csv    (东财题材板块)
  个股日线: data/enriched/*.parquet    (含涨停/触板/连续板标记)

产出:
  data/maps/sector_daily.parquet  date, industry, sec_lu, sec_tu, sec_max_streak,
                                  sec_pct, sec_n, sec_lu_5d, sec_lu_ratio, sec_tu_5d
  data/maps/board_daily.parquet   date, board_name, board_lu, board_tu, board_n,
                                  board_lu_5d, board_lu_ratio

内存说明 (2026-12 重写):
  5581 只 × ~5500 天 ≈ 3000 万行, 一次性读进内存要 5~6 GB,
  在 2 核 2G 的小机器上会疯狂 swap(表现成"卡住")。
  现在改成「按批读取 → 批内算连板 → 增量聚合到 (日期,板块) 小表」,
  峰值内存只与批次大小有关(~几百 MB), 结果与一次性算法一致。

用法: python3 -m core.resonance [--batch 400]
"""

import argparse
import glob
import os
import sys

import numpy as np
import pandas as pd
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.paths import (ENRICHED_DIR, MAP_DIR, SECTOR_MAP, BOARD_MAP,
                        SECTOR_DAILY, BOARD_DAILY)

DEFAULT_BATCH = 400      # 每批处理多少只股票(越小内存越省, 越大越快)


def _streak(lu: np.ndarray) -> np.ndarray:
    """连续涨停板数(输入已按单只股票内部按日期排序) —— 向量化

    streak[i] = i - 该股票内「最近一次非涨停」的位置
    """
    pos = np.arange(1, len(lu) + 1)
    last_zero = np.maximum.accumulate(np.where(lu == 0, pos, 0))
    return (pos - last_zero).astype(np.int16)


def _read_batch(files):
    """读取一批股票的日线, 规范成 (code, date, lu, tu, streak, pct)"""
    frames = []
    for f in files:
        try:
            d = pd.read_parquet(f, columns=["code", "date", "close_up", "touch_up", "pct"])
        except Exception:
            continue
        if d.empty:
            continue
        # "sz.002197" / "002197" -> "002197" (取末 6 位比 split 快很多)
        d["code"] = d["code"].astype(str).str[-6:].str.zfill(6)
        d["date"] = pd.to_datetime(d["date"])
        d["lu"] = d["close_up"].fillna(False).to_numpy(dtype=bool).astype(np.int8)
        d["tu"] = d["touch_up"].fillna(False).to_numpy(dtype=bool).astype(np.int8)
        d["pct"] = pd.to_numeric(d["pct"], errors="coerce")
        d = d.sort_values("date", ignore_index=True)
        d["streak"] = _streak(d["lu"].to_numpy())
        frames.append(d[["code", "date", "lu", "tu", "streak", "pct"]])
    if not frames:
        return None
    return pd.concat(frames, ignore_index=True)


def _load_industry():
    if not os.path.exists(SECTOR_MAP):
        print("  缺 sector_map.csv, 跳过行业共振")
        return None
    sm = pd.read_csv(SECTOR_MAP, dtype={"code": str})
    sm["code"] = sm["code"].str.zfill(6)
    return sm[["code", "industry"]].drop_duplicates()


def _load_boards():
    if not os.path.exists(BOARD_MAP):
        print("  缺 board_map.csv, 跳过板块共振")
        return None
    bm = pd.read_csv(BOARD_MAP, dtype={"code": str})
    bm["code"] = bm["code"].str.zfill(6)
    bm = bm[["code", "board_name"]].drop_duplicates()
    print(f"  板块成员: {len(bm):,} 条 / {bm['board_name'].nunique()} 个板块")
    return bm
def build(batch=DEFAULT_BATCH):
    """流式构建行业/板块共振日序列"""
    files = sorted(glob.glob(os.path.join(ENRICHED_DIR, "*.parquet")))
    if not files:
        raise RuntimeError("data/enriched 为空, 请先运行 enrich 阶段")

    sm = _load_industry()
    bm = _load_boards()

    part_sec = []      # (date, industry) -> sum_lu, sum_tu, max_streak, sum_pct, n
    part_brd_lu = []   # (date, board_name) -> 涨停家数
    part_brd_tu = []
    n_rows = 0

    for i in tqdm(range(0, len(files), batch), desc="分批聚合", unit="批"):
        d = _read_batch(files[i:i + batch])
        if d is None:
            continue
        n_rows += len(d)

        if sm is not None:
            m = d.merge(sm, on="code", how="inner")
            if len(m):
                part_sec.append(
                    m.groupby(["date", "industry"], observed=True).agg(
                        sum_lu=("lu", "sum"), sum_tu=("tu", "sum"),
                        max_streak=("streak", "max"), sum_pct=("pct", "sum"),
                        n=("pct", "size"),      # 总行数(含 pct 为空的行) -> sec_n
                        n_pct=("pct", "count")  # 非空 pct 行数, 与 pandas mean 口径一致
                    ).reset_index())
            del m

        if bm is not None:
            lu = d.loc[d["lu"] == 1, ["code", "date"]]
            if len(lu):
                part_brd_lu.append(lu.merge(bm, on="code", how="inner")
                                   .groupby(["date", "board_name"], observed=True)
                                   .size().rename("board_lu").reset_index())
            tu = d.loc[d["tu"] == 1, ["code", "date"]]
            if len(tu):
                part_brd_tu.append(tu.merge(bm, on="code", how="inner")
                                   .groupby(["date", "board_name"], observed=True)
                                   .size().rename("board_tu").reset_index())
        del d

    print(f"  个股面板: {n_rows:,} 行 / {len(files)} 只 (每批 {batch})")

    if sm is not None and part_sec:
        g = (pd.concat(part_sec, ignore_index=True)
             .groupby(["date", "industry"], observed=True)
             .agg(sec_lu=("sum_lu", "sum"), sec_tu=("sum_tu", "sum"),
                  sec_max_streak=("max_streak", "max"),
                  sum_pct=("sum_pct", "sum"), sec_n=("n", "sum"),
                  n_pct=("n_pct", "sum"))
             .reset_index())
        # 与 pandas groupby(...)["pct"].mean() 完全等价: 只对非空 pct 求均值
        g["sec_pct"] = g["sum_pct"] / g["n_pct"].clip(lower=1)
        g.loc[g["n_pct"] == 0, "sec_pct"] = float("nan")
        g = (g.drop(columns=["sum_pct", "n_pct"])
             .sort_values(["industry", "date"], ignore_index=True))
        g["sec_lu_5d"] = (g.groupby("industry")["sec_lu"]
                          .rolling(5, min_periods=1).sum().reset_index(level=0, drop=True))
        g["sec_lu_ratio"] = g["sec_lu"] / g["sec_n"].clip(lower=1)
        g["sec_tu_5d"] = (g.groupby("industry")["sec_tu"]
                          .rolling(5, min_periods=1).sum().reset_index(level=0, drop=True))
        g = g[["date", "industry", "sec_lu", "sec_tu", "sec_max_streak", "sec_pct",
               "sec_n", "sec_lu_5d", "sec_lu_ratio", "sec_tu_5d"]]
        g.to_parquet(SECTOR_DAILY, index=False)
        print(f"  行业共振: {len(g):,} 行 / {g['industry'].nunique()} 个行业 -> sector_daily.parquet")

    if bm is not None and part_brd_lu:
        g = (pd.concat(part_brd_lu, ignore_index=True)
             .groupby(["date", "board_name"], observed=True)
             .agg(board_lu=("board_lu", "sum")).reset_index())
        if part_brd_tu:
            t = (pd.concat(part_brd_tu, ignore_index=True)
                 .groupby(["date", "board_name"], observed=True)
                 .agg(board_tu=("board_tu", "sum")).reset_index())
            g = g.merge(t, on=["date", "board_name"], how="left")
        if "board_tu" not in g.columns:
            g["board_tu"] = 0
        g["board_tu"] = g["board_tu"].fillna(0)
        size = bm.groupby("board_name", observed=True).size().rename("board_n").reset_index()
        g = g.merge(size, on="board_name", how="left")
        g = g.sort_values(["board_name", "date"], ignore_index=True)
        g["board_lu_5d"] = (g.groupby("board_name")["board_lu"]
                            .rolling(5, min_periods=1).sum().reset_index(level=0, drop=True))
        g["board_lu_ratio"] = g["board_lu"] / g["board_n"].clip(lower=1)
        g.to_parquet(BOARD_DAILY, index=False)
        print(f"  板块共振: {len(g):,} 行 (稀疏) -> board_daily.parquet")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=DEFAULT_BATCH,
                    help=f"每批处理多少只股票(默认 {DEFAULT_BATCH}; 内存小时调小, 如 200)")
    a, _ = ap.parse_known_args()
    build(batch=a.batch)


if __name__ == "__main__":
    main()

