"""
2buy 策略 — 公共工具: 容错读取 / 涨跌停价计算 / 换手率与形态标记

涨跌停判定说明 (A 股):
  涨停价 = 前收盘 * (1 + 幅度), 跌停价 = 前收盘 * (1 - 幅度), 结果按 0.01 元四舍五入
  幅度: 主板 ±10%, 创业板/科创板 ±20%, 北交所 ±30%; 主板 ST ±5%
  「触及」= 当日最高/最低价打到涨跌停价 (容差 TICK_TOL 元)
  「炸板」= 触及但收盘不在涨跌停价 (炸涨停板 / 炸跌停)

注意: 本地 preclose 由「上一行 close」得到, 除权除息日 ≠ 交易所前收盘。
      因此对当日涨跌幅明显超出板块幅度的行 (送转/数据异常) 不做涨跌停判定。
"""

import os
import numpy as np
import pandas as pd

from core.params import LIMIT_RATE, TICK_TOL

COLS9 = ["date", "code", "open", "high", "low", "close", "preclose", "volume", "amount"]
COLS10 = COLS9 + ["adjustflag"]


def read_stock_csv(path: str) -> pd.DataFrame:
    """容错读取本地日线 (兼容有无表头 / 9 或 10 列 / 同日重复行 / 脏行)"""
    with open(path, encoding="utf-8-sig") as f:
        first = f.readline().rstrip("\n")
    kw = dict(encoding="utf-8-sig", on_bad_lines="skip")
    if first.strip().lower().startswith("date"):
        df = pd.read_csv(path, **kw)
    else:
        names = COLS10 if len(first.split(",")) == 10 else COLS9
        df = pd.read_csv(path, header=None, names=names, **kw)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"])
    df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date")
    return df.reset_index(drop=True)



def round_half_up(x: float, nd: int = 2) -> float:
    """交易所口径的四舍五入 (Python 内置 round 是银行家舍入, 不能直接用)"""
    from decimal import Decimal, ROUND_HALF_UP
    q = Decimal("1").scaleb(-nd)
    return float(Decimal(repr(x)).quantize(q, rounding=ROUND_HALF_UP))


def limit_rate_of(code: str, name: str = "") -> float:
    """按板块/ST 返回当日涨跌停幅度"""
    c = code.zfill(6)
    is_st = "ST" in name.upper()
    if c.startswith(("300", "301", "688", "689")):
        return LIMIT_RATE["gem"]
    if c.startswith(("4", "8")):
        return LIMIT_RATE["bj"]
    if is_st:
        return LIMIT_RATE["st"]
    return LIMIT_RATE["main"]


def enrich_daily(df: pd.DataFrame, name: str, float_df: pd.DataFrame | None) -> pd.DataFrame:
    """给本地日线补上 涨跌幅/换手率/流通市值/涨跌停标记

    Args:
        df: 本地日线 (date, code, open, high, low, close, preclose, volume, amount)
        name: 股票名称 (用于 ST 判断)
        float_df: 历史流通股本 [date, float_shares] (新浪), 可为 None
    """
    df = df.copy()
    code = str(df["code"].iloc[0]).split(".")[-1].zfill(6) if len(df) else ""
    rate = limit_rate_of(code, name)

    for col in ["open", "high", "low", "close", "preclose", "volume", "amount"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")

    # 当日涨跌幅 (用本地前收盘; 除权日会失真, 下面对越界行做屏蔽)
    prev = df["close"].shift(1)
    pc = df["preclose"].where(df["preclose"] > 0, prev)
    df["pct"] = (df["close"] / pc - 1.0) * 100.0

    # ---- 流通股本 / 换手率 / 流通市值 ----
    if float_df is not None and len(float_df):
        f = float_df.sort_values("date")
        df = pd.merge_asof(df.sort_values("date"), f, on="date",
                           direction="backward", allow_exact_matches=True)
        df = df.sort_values("date").reset_index(drop=True)
    else:
        df["float_shares"] = np.nan
    df["turnover"] = df["volume"] / df["float_shares"] * 100.0     # %
    df["float_cap_yi"] = df["float_shares"] * df["close"] / 1e8     # 亿元

    # ---- 涨跌停价与触及/封板标记 ----
    lim_up = pc.map(lambda x: round_half_up(x * (1 + rate)) if x > 0 else np.nan)
    lim_dn = pc.map(lambda x: round_half_up(x * (1 - rate)) if x > 0 else np.nan)
    df["limit_up_price"] = lim_up
    df["limit_down_price"] = lim_dn

    # 越界屏蔽: 送转/数据异常日的涨跌幅远超板块幅度, 不可信
    sane = df["pct"].abs() <= rate * 100 + 1.0
    df["sane"] = sane

    df["touch_up"] = sane & (df["high"] >= lim_up - TICK_TOL)
    df["close_up"] = sane & (df["close"] >= lim_up - TICK_TOL)
    df["touch_down"] = sane & (df["low"] <= lim_dn + TICK_TOL)
    df["close_down"] = sane & (df["close"] <= lim_dn + TICK_TOL)
    # 炸涨停板 / 炸跌停
    df["zhaban_up"] = df["touch_up"] & ~df["close_up"]
    df["zhaban_down"] = df["touch_down"] & ~df["close_down"]

    df["name"] = name
    df["limit_rate"] = rate
    return df


ENRICH_COLS = [
    "date", "code", "name", "open", "high", "low", "close", "preclose",
    "volume", "amount", "pct", "turnover", "float_shares", "float_cap_yi",
    "limit_rate", "limit_up_price", "limit_down_price",
    "touch_up", "close_up", "touch_down", "close_down", "zhaban_up", "zhaban_down",
    "sane",
]
