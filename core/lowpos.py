"""
低位 / 股性 指标计算 (给候选信号用)

三个指标 (全部只用信号日及之前的数据, 无未来函数):
  gain15 : 前 15 个交易日「最高价 / 最低价 - 1」        —— 前期有没有已经暴涨过
  dd15   : 前 15 个交易日最高点 → 信号日收盘的跌幅      —— 从高点回落了多少
  pos120 : 信号日收盘在近 120 日「最低~最高」区间的位置 —— 越接近 0 越是低位

用户口径:
  「必须是低位的」           -> pos120 不能太高
  「前 15 日涨超 30% 又跌掉很多 = 消耗股性」 -> 排除 (gain15 > 30% 且 dd15 <= -30%) 的过山车

用法:
  from core.lowpos import add_lowpos
  sig = add_lowpos(sig, "date")     # 就地补 gain15 / dd15 / pos120 / float_cap / industry / boards
"""

import os
import sys
import glob
import numpy as np
import pandas as pd
from multiprocessing import Pool
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.paths import ENRICHED_DIR, SECTOR_MAP, BOARD_MAP


_NEED = None


def _init(need):
    global _NEED
    _NEED = need


def _scan(path):
    code = os.path.basename(path)[:-8]
    want = _NEED.get(code)
    if not want:
        return None
    try:
        df = pd.read_parquet(path, columns=["date", "high", "low", "close", "float_cap_yi"])
    except Exception:
        return None
    df = df.sort_values("date").reset_index(drop=True)
    ds = df["date"].dt.strftime("%Y-%m-%d").to_numpy()
    pos = {s: i for i, s in enumerate(ds)}
    h = df["high"].to_numpy("float64")
    l = df["low"].to_numpy("float64")
    c = df["close"].to_numpy("float64")
    fc = df["float_cap_yi"].to_numpy("float64")
    n = len(df)
    out = []
    for d, rid in want.items():
        i = pos.get(d)
        if i is None or i < 20:
            continue
        lo15 = max(0, i - 14)
        lo120 = max(0, i - 119)
        w15h = np.nanmax(h[lo15:i + 1])
        w15l = np.nanmin(l[lo15:i + 1])
        w120h = np.nanmax(h[lo120:i + 1])
        w120l = np.nanmin(l[lo120:i + 1])
        gain15 = (w15h / max(w15l, 1e-9) - 1) * 100 if w15l > 0 else np.nan
        dd15 = (c[i] / max(w15h, 1e-9) - 1) * 100 if w15h > 0 else np.nan
        rng = max(w120h - w120l, 1e-9)
        pos120 = (c[i] - w120l) / rng * 100
        out.append((rid, round(float(gain15), 1), round(float(dd15), 1),
                    round(float(pos120), 1), round(float(fc[i]), 1)))
    return out


def add_lowpos(sig: pd.DataFrame, date_col: str) -> pd.DataFrame:
    """并行扫描个股日线, 给每个信号补 低位/股性 指标 + 流通市值 + 行业/板块"""
    if len(sig) == 0:
        return sig
    sig = sig.reset_index(drop=True).copy()
    sig["_rid"] = np.arange(len(sig))
    need = {}
    for code, d, rid in zip(sig["code"].astype(str),
                            pd.to_datetime(sig[date_col]).dt.strftime("%Y-%m-%d"),
                            sig["_rid"]):
        need.setdefault(code, {})[d] = rid

    rows = []
    files = sorted(glob.glob(os.path.join(ENRICHED_DIR, "*.parquet")))
    with Pool(min(24, os.cpu_count()), initializer=_init, initargs=(need,)) as pool:
        for r in tqdm(pool.imap_unordered(_scan, files, chunksize=20),
                      total=len(files), desc="低位指标", unit="只"):
            if r:
                rows.extend(r)
    lp = pd.DataFrame(rows, columns=["_rid", "gain15", "dd15", "pos120", "fcap_lp"])
    sig = sig.merge(lp, on="_rid", how="left")
    # 流通市值: 用逐日的值覆盖(若原表已有则补齐空值)
    if "float_cap" in sig.columns:
        sig["float_cap"] = sig["float_cap"].fillna(sig["fcap_lp"])
    else:
        sig["float_cap"] = sig["fcap_lp"]
    sig = sig.drop(columns=["_rid", "fcap_lp"])


    # 行业
    if os.path.exists(SECTOR_MAP):
        sm = pd.read_csv(SECTOR_MAP, dtype={"code": str})
        sm["code"] = sm["code"].str.zfill(6)
        sig = sig.merge(sm, on="code", how="left")
    # 板块/题材 (取前 6 个, 按名称长度排序保证稳定)
    if os.path.exists(BOARD_MAP):
        bm = pd.read_csv(BOARD_MAP, dtype={"code": str})
        bm["code"] = bm["code"].str.zfill(6)
        agg = (bm.sort_values("board_name")
                 .groupby("code")["board_name"]
                 .apply(lambda s: "|".join(list(dict.fromkeys(s))[:8])))
        sig = sig.merge(agg.rename("boards").reset_index(), on="code", how="left")
        # 行业缺失时, 用所属板块里第一个(按字母序)兜底, 至少让页面有分类可看
        if "industry" in sig.columns:
            first_board = sig["boards"].astype(str).str.split("|").str[0]
            ind = sig["industry"].astype("object")
            blank = ind.isna() | (ind.astype(str).str.strip().isin(["", "nan", "None"]))
            sig.loc[blank, "industry"] = first_board[blank]
        else:
            sig["industry"] = sig["boards"].astype(str).str.split("|").str[0]
    return sig


