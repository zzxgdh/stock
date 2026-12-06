"""
网页版选股复盘 — 两个策略的定义

策略一 2buy 双杀起飞 (用户原型):
    周四跌幅<=-4% 或 炸涨停板 + 周五触及跌停 + 两日换手>15%
    + 两日累计跌<=-4% + 周五收盘<周四 + 周五最高<=+3%
    + 前期(<=10日)有涨停/炸板 + 流通<=100亿 + 股价<=20
    子类型: 周四真跌停 / 周四炸板; 附加标记: 竞价大幅低开(<=-4%)

策略二 横盘起飞 (九阳型 + 放量突破 + 连板接力):
    B  九阳型: 横盘>=6天 + 振幅<=12% + 连续小红>=3 + 10日内有涨停
              + 流通<=100亿 + 股价<=20 + 20日均换手>=1.5%
    B2 放量突破: 横盘>=5天 + 振幅<=13% + 突破20日新高 + 当日额>=20日均2倍
              + 距上次3连板<=30日 + 流通<=100亿 + 股价<=20
    C  连板接力: 横盘>=5天 + 振幅<=13% + 20日涨停>=2 + 20日最高连板>=2
              + 当日换手>=10% + 流通<=100亿

输出给前端: 信号日 / 股票 / 分数 / 参数摘要 / 事后结果(未来15日涨停数、最大涨幅)
"""

import os
import sys
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import candstore
from core.paths import CAND_2BUY, CAND_SIDEWAYS, CAND_SUPPORT
from core.params import (FILTERS, LOWPOS, SUPPORT_PARAMS, SUPPORT_TIERS, SIGNAL_START,
                         BUY2_POST)

# 用于展示的事后结果列
OUT_COLS = ["lu_next15", "lu_next30", "fwd_max_ret"]

# ---- 每个策略实际需要的候选池列(读的时候只取这些, 省内存) ----
# 说明: candstore 会与文件里的真实 schema 取交集, 多写的列无害, 缺列会自动忽略
_COLS_2BUY = [
    "code", "name", "fri_date", "thu_pct", "thu_zhaban", "thu_turn", "fri_turn",
    "two_day_drop", "fri_high_pct", "days_since_lu", "float_cap", "price", "gap_pct",
    "lu_cnt_20", "max_streak_20", "fri_amt_yi", "vol_ratio",
    "lu_next5", "lu_next10", "lu_next15", "lu_next30", "fwd_max_ret",
]
_COLS_SIDEWAYS = [
    "code", "name", "date", "close", "price", "w", "rng_pct", "consec_red",
    "lu_cnt_10", "lu_cnt_20", "max_streak_20", "float_cap", "turn_ma20",
    "break20", "amt_now", "days_since_streak3", "turn", "gap_pct",
    "lu_next5", "lu_next10", "lu_next15", "lu_next30", "fwd_max_ret",
]
_COLS_SUPPORT = [
    "code", "name", "date", "close", "price", "float_cap", "pos120", "gain15", "dd15",
    "lhb_cnt_10", "lu60", "amt_5_60", "days_since_lhb", "sec_lu_5d", "con_lu_sum",
    "rng20", "turn_ma20", "lu_prev5", "days_since", "pct", "amt_now", "hold_lu",
    "gap_pct", "lu_next5", "lu_next10", "lu_next15", "lu_next20", "lu_next30",
    "fwd_max_ret", "industry", "boards",
]


def _read_cand(kind, want):
    """按需读候选池: 只取 want 里真实存在的列, 且跳过 2020 年以前(留 60 天余量)"""
    have = set(candstore.columns(kind))
    cols = [c for c in want if c in have] if have else None
    start = pd.Timestamp(SIGNAL_START) - pd.Timedelta(days=60)
    return candstore.read(kind, columns=cols, start=start)



# 规模过滤 FILTERS 由 core.params 提供



def _pick(df, mask, date_col, strat, subtype):
    d = df.loc[mask].copy()
    d["strategy"] = strat
    d["subtype"] = subtype
    d["date"] = pd.to_datetime(d[date_col])
    return d


def build_2buy():
    df = _read_cand("2buy", _COLS_2BUY)
    df["fri_date"] = pd.to_datetime(df["fri_date"])
    base = (
        (df["thu_turn"] > 15) & (df["fri_turn"] > 15)
        & (df["two_day_drop"] <= -4) & (df["fri_high_pct"] <= 3)
        & (df["days_since_lu"] <= 10)
        & (df["float_cap"] < FILTERS["float_cap_max"])
        & (df["price"] <= FILTERS["price_max"])
    )

    sub = np.where(df["thu_zhaban"] == 1, "周四炸板",
                   np.where(df["thu_pct"] <= -8, "周四真跌停", "周四跌幅>4%"))
    d = df.loc[base].copy()
    d["subtype"] = sub[base]
    d["date"] = d["fri_date"]
    d["strategy"] = "2buy"
    # 展示字段
    d["badge_auction_low"] = (d.get("gap_pct", 0) <= -4).astype(int)
    d["v1"] = d["thu_pct"].round(2)      # 周四涨跌幅
    d["v2"] = d["thu_turn"].round(1)     # 周四换手
    d["v3"] = d["fri_turn"].round(1)     # 周五换手
    d["v4"] = d["two_day_drop"].round(2)  # 两日累计
    d["v5"] = d["gap_pct"].round(1) if "gap_pct" in d.columns else np.nan
    d["score"] = ((d["thu_turn"] + d["fri_turn"]).clip(upper=80) / 2
                  + d["lu_cnt_20"].clip(upper=5) * 4
                  + d["max_streak_20"].clip(upper=5) * 2).round(1)
    return d


def build_support():
    """涨停支撑法: 1~2个涨停 → 放量小实体K线(收在±3%内) → 支撑住不破涨停日收盘"""
    df = _read_cand("support", _COLS_SUPPORT)
    df["date"] = pd.to_datetime(df["date"])
    p = SUPPORT_PARAMS
    m = (
        (df["pos120"] <= LOWPOS["pos120_max"])                 # 低位
        & (df["lhb_cnt_10"] >= p["lhb_min"])                   # 近期上过龙虎榜(有资金)
        & (df["dd15"] <= p["dd15_max"])                        # 从15日高点已回落
        & (df["float_cap"] < FILTERS["float_cap_max"])
        & (df["close"] <= FILTERS["price_max"])
    )
    d = df.loc[m].copy()
    d["strategy"] = "support"
    # ---- 档位: 高概率档优先, 其余按强度分级 ----
    t_hp, t_lp = SUPPORT_TIERS["hp"], SUPPORT_TIERS["lowpos"]
    m_hp = ((d["lu60"] >= t_hp["lu60_min"]) & (d["amt_5_60"] >= t_hp["amt_5_60_min"])
            & (d["days_since_lhb"] <= t_hp["ds_lhb_max"])
            & (d["sec_lu_5d"] >= t_hp["sec_lu_5d_min"])
            & (d["con_lu_sum"] >= t_hp["con_lu_sum_min"]))
    m_lp = ((d["pos120"] <= LOWPOS["pos120_max"])
            & (d["rng20"] >= t_lp["rng20_min"])
            & (d["days_since_lhb"] <= t_lp["ds_lhb_max"])
            & (d["turn_ma20"] >= t_lp["turn_ma20_min"])
            & (d["dd15"] <= t_lp["dd15_max"])
            & (d["float_cap"] >= t_lp["float_cap_min"]))
    d["subtype"] = np.where(m_hp, "支撑·极致高概率",
                            np.where(m_lp, "支撑·低位高概率", "支撑·标准"))

    d["badge_auction_low"] = (d["gap_pct"] <= -4).astype(int)
    d["v1"] = d["lu_prev5"]            # 前 5 日涨停数 (1/2)
    d["v2"] = d["days_since"]          # 距最近涨停的交易日数
    d["v3"] = d["pct"].round(2)        # 支撑日涨跌幅
    d["v4"] = d["amt_now"].round(2)    # 放量倍数
    d["v5"] = d["hold_lu"].round(2)    # 相对涨停日收盘%
    d["price"] = d["close"]
    d["float_cap"] = d["float_cap"]
    d["score"] = (d["amt_now"].clip(upper=5) * 8
                  + d["lu_prev5"] * 6
                  + (d["hold_lu"] + 5).clip(0, 8) * 2
                  + d["rng20"].clip(upper=80) / 10).round(1)
    # 同一只股票 5 日内只留一条
    d = d.sort_values(["code", "date"])
    gap = d.groupby("code")["date"].diff().dt.days
    d = d[gap.isna() | (gap > 5)].reset_index(drop=True)
    return d


def build_sideways():
    df = _read_cand("sideways", _COLS_SIDEWAYS)

    df["date"] = pd.to_datetime(df["date"])
    if "price" not in df.columns and "close" in df.columns:
        df["price"] = df["close"]
    b = (
        (df["w"] >= 6) & (df["rng_pct"] <= 12) & (df["consec_red"] >= 3)
        & (df["lu_cnt_10"] >= 1)
        & (df["float_cap"] < FILTERS["float_cap_max"])
        & (df["price"] <= FILTERS["price_max"])
        & (df["turn_ma20"] >= 1.5)
    )
    b2 = (
        (df["w"] >= 5) & (df["rng_pct"] <= 13) & (df["break20"] >= 1)
        & (df["amt_now"] >= 2) & (df["days_since_streak3"] <= 30)
        & (df["float_cap"] < FILTERS["float_cap_max"])
        & (df["price"] <= FILTERS["price_max"])
    )
    c = (
        (df["w"] >= 5) & (df["rng_pct"] <= 13) & (df["lu_cnt_20"] >= 2)
        & (df["max_streak_20"] >= 2) & (df["turn"] >= 10)
        & (df["float_cap"] < FILTERS["float_cap_max"])
    )

    parts = []
    for m, name in ((b, "九阳型"), (b2, "放量突破"), (c, "连板接力")):
        if m.sum():
            parts.append(_pick(df, m, "date", "sideways", name))
    d = pd.concat(parts, ignore_index=True)
    # 同一只股票同一天被多个子类型命中时保留第一条
    d = d.sort_values(["date", "code"]).drop_duplicates(subset=["date", "code"], keep="first")
    d["badge_auction_low"] = (d.get("gap_pct", 0) <= -4).astype(int)
    d["v1"] = d["w"]                      # 横盘天数
    d["v2"] = d["rng_pct"].round(1)       # 横盘振幅
    d["v3"] = d["consec_red"]             # 连续小红
    d["v4"] = d["lu_cnt_20"]              # 20日涨停数
    d["v5"] = d["amt_now"].round(2) if "amt_now" in d.columns else np.nan
    d["score"] = (d["consec_red"].clip(upper=6) * 3
                  + (13 - d["rng_pct"]).clip(lower=0)
                  + d["lu_cnt_20"].clip(upper=4) * 2
                  + d["amt_now"].clip(upper=4) * 3).round(1)
    return d


# 支撑法参数 SUPPORT_PARAMS / SUPPORT_TIERS 由 core.params 提供


# 2buy 二阶过滤（低位指标算完之后才能用 dd15 等列）
def post_2buy(d):
    """实盘强化: 洗盘要够深(前15日回落)、周五换手够大、成交额/放量够、避开超小盘

    数据依据(2299 个候选, 2015~2026):
      现规则 348 条 → 之后涨>40% 6.6% / 15日≥3板 9.8%
      加本过滤 90 条 → 之后涨>40% 14.4% / 15日≥3板 17.8%   (训练12%/测试14%, 双段一致)
    """
    p = BUY2_POST
    return ((d["dd15"] <= p["dd15_max"])
            & (d["fri_turn"] >= p["fri_turn_min"])
            & (d["fri_amt_yi"] >= p["amt_yi_min"])
            & (d["vol_ratio"] >= p["vol_ratio_min"])
            & (d["float_cap"] >= p["float_cap_min"]))


STRATEGIES = {

    "2buy": dict(label="2buy 双杀起飞", builder=build_2buy, post=post_2buy,
                 desc="周四跌4%/炸板 + 周五触跌停 + 两日换手>15% + 前期有涨停/炸板"),
    "sideways": dict(label="横盘起飞", builder=build_sideways,
                     desc="横盘N天(振幅<=12%) + 四连小红 / 放量突破 / 连板接力"),
    "support": dict(label="涨停支撑法", builder=build_support,
                    desc="低位1~2个涨停 → 放量小实体(+3%~-3%)支撑不破 → 之后多板"),
}


# ---------------- 页面展示用的策略详情 ----------------
STRATEGY_META = {
    "2buy": {
        "title": "2buy 双杀起飞",
        "logic": ("前期有涨停/炸板（说明有资金关注过的「强庄」票），在周四、周五两天被连续砸下来："
                  "周四要么大跌≥4%、要么冲涨停后炸板；周五盘中直接打到跌停（允许炸跌停，收盘可以不在跌停价）。"
                  "两天都是极高换手（>15%），等于把浮筹洗透。博弈的是随后 15 个交易日内重新启动、走出多连板。"),
        "conditions": [
            ("周四走势", "收盘跌幅 ≤ -4%  或  炸涨停板", "炸板 = 盘中触及涨停价但收盘未封住"),
            ("周五走势", "盘中触及跌停（可炸跌停）", "最低价打到跌停价，收盘可在跌停价上方"),
            ("换手率", "周四 > 15%  且  周五 > 15%", "两日都必须是极高换手"),
            ("两日累计", "周三收盘 → 周五收盘 ≤ -4%", "用周三收盘做基准，避免炸板日虚高"),
            ("两日形态", "周五收盘 < 周四收盘", "「两次跌」"),
            ("周五强弱", "周五最高涨幅 ≤ +3%", "周五大幅反包的形态已变味，剔除"),
            ("前期热度", "10 个交易日内出现过涨停或炸板", "强庄基因"),
            ("规模过滤", "流通市值 < 500 亿　且　股价 ≤ 20 元", "大市值拉不动；放宽到 500 亿覆盖更多中盘"),
            ("数据过滤", "上市满 120 个交易日；剔除 ST；周四/周五成交额 ≥ 0.8 亿", "保证可交易、可进出"),
            ("低位（新）", "信号日收盘在近 120 日价格区间的位置 ≤ 65%",
             "必须在低位，不能买在已经拉高的位置"),
            ("股性（新）", "排除「前 15 日涨幅 > 30% 且 已从高点回落 ≥ 30%」的过山车",
             "涨过头又崩掉 = 股性被消耗，后面很难再起"),
            ("洗盘深度（拟合）", "前 15 日从高点回落 ≥ 5%", "洗得越深、浮筹越干净"),
            ("周五换手（拟合）", "≥ 18%", "原 15% 太松，18% 以上才是真换手"),
            ("真金白银（拟合）", "周五成交额 ≥ 2 亿　且　当日额/20日均 ≥ 1.5 倍",
             "缩量跌停是没人接，放量跌停才是换手洗盘"),
            ("流通下限（拟合）", "流通市值 ≥ 30 亿", "太小的票容易被庄控、也容易一字板无法进出"),
        ],

        "subtypes": {
            "周四真跌停": "周四收盘跌幅 ≤ -8%（真被打到跌停，洗得更彻底，实测最可靠）",
            "周四炸板": "周四盘中触板后炸板，收盘可能是红的（如证通电子）",
            "周四跌幅>4%": "周四普通大跌 4~8%",
        },
        "hit_def": "命中 = 信号日（周五）之后 15 个交易日内，收盘涨停 ≥ 3 板",
        "usage": ("信号日收盘后选股，次日（下周一）开盘附近介入；适合做「洗盘后反抽/反包」，"
                  "持有观察 5~15 个交易日，跌破周五低点或3日内不启动即退出。"),
    },
    "sideways": {
        "title": "横盘起飞",
        "logic": ("股价在窄幅区间内横盘整理若干天（振幅≤12~13%），筹码换手充分、抛压被消化，"
                  "同时保留前期涨停留下的热度；一旦出现放量突破、或连续小阳（四连小红）后启动，"
                  "容易直接进入连板段。核心参考：九阳股份 2026-09-14~09-24 横盘后连续 8 个涨停。"),
        "conditions": [
            ("横盘定义", "最近 W 日（W=5~12）收盘振幅 ≤ 12~13%", "自动取满足条件的最长横盘天数"),
            ("九阳型", "横盘 ≥6 天 + 连续小红 ≥3 + 10 日内有涨停 + 20日均换手≥1.5%",
             "连续小红 = 每天收盘 > 开盘（如九阳 9/17~9/23 五连小红）"),
            ("放量突破", "突破 20 日新高 + 当日成交额 ≥ 20 日均量 ×2 + 距上次3连板 ≤30 天",
             "横盘末端放量向上突破，热点仍在"),
            ("连板接力", "20 日涨停 ≥2 + 20 日最高连板 ≥2 + 当日换手 ≥10%",
             "连板股高位横盘换手后再加速"),
            ("规模过滤", "流通市值 < 500 亿　且　股价 ≤ 20 元", "放宽到 500 亿，覆盖更多中盘股"),
            ("数据过滤", "上市满 120 个交易日；剔除 ST；成交额 ≥ 0.8 亿", "同 2buy"),
            ("低位（新）", "信号日收盘在近 120 日价格区间的位置 ≤ 65%",
             "横盘也要在低位横，不在高位横"),
            ("股性（新）", "排除「前 15 日涨幅 > 30% 且 已从高点回落 ≥ 30%」的过山车",
             "同 2buy，避免接已透支的票"),
        ],
        "subtypes": {
            "九阳型": "横盘 + 多连小红 + 10日内有涨停（首板后横盘洗盘）",
            "放量突破": "横盘 + 突破20日新高 + 放巨量（启动确认）",
            "连板接力": "前期已多板，横盘换手后继续",
        },
        "hit_def": "命中 = 信号日之后 15 个交易日内，收盘涨停 ≥ 3 板",
        "usage": ("信号日收盘后选股；放量突破型次日可追、九阳型宜等突破/回踩不破再介入；"
                  "信号较密（日均约 9 只），建议优先看分数高、且属于当日最强板块的标的。"),
    },
    "support": {
        "title": "涨停支撑法",
        "logic": ("低位先出现过 1 个或 2 个涨停（说明有资金在做），随后出现一根「放量、"
                  "收盘涨跌幅在 -3% ~ +3%」的小实体K线，且这根K线没有跌破涨停日的收盘价"
                  "（回踩支撑成立）。这种「涨停 → 放量换手 → 支撑住」的结构，往往是主升段"
                  "的中继，后面容易接着走出多个涨停。"),
        "conditions": [
            ("涨停基因", "最近 5 个交易日内有 1~2 个涨停，最近一次涨停在 1~4 天前", "1板/2板支撑都算"),
            ("支撑日K线", "收盘涨跌幅在 -3% ~ +3%（小实体，不追高也不破位）", "既有换手又不破坏结构"),
            ("放量", "当日成交额 ≥ 20 日均额 ×1.2", "要有资金真金白银承接"),
            ("支撑成立", "收盘不低于涨停日收盘价的 97%", "回踩不破涨停收盘 = 支撑有效"),
            ("低位（新）", "信号日收盘在近 120 日区间位置 ≤ 65%", "不在高位接力"),
            ("资金（新）", "近 10 个交易日上过龙虎榜 ≥1 次", "有游资/机构痕迹，实测显著提升"),
            ("回踩空间（新）", "距 15 日高点已回落 ≤ -7.72%", "回踩出空间，不是刚拉完就买"),
            ("规模过滤", "流通市值 < 500 亿　且　股价 ≤ 100 元", "放宽后覆盖更多标的"),
        ],
        "subtypes": {
            "支撑·极致高概率": "探索得到的最优组合(不强求低位)：2020+ 共 8 条，之后20日≥4板 37.5%，均最大涨幅 29.5%",
            "支撑·低位高概率": "在低位(120日位置≤65%)的高概率组合：53 条，20日≥4板 26.4%，均涨 25.7%",
            "支撑·标准": "其余满足支撑形态的票：1,482 条，20日≥4板 4.0% —— 只作观察/等待确认",
        },
        "hit_def": "命中 = 信号日之后 20 个交易日内，收盘涨停 ≥ 4 板",
        "usage": ("支撑日收盘后选股，次日回踩不破当日低点可介入；跌破涨停日收盘价止损。"
                  "点顶部橙色『仅高概率档』只看前两档：2020 年以来 61 个信号，"
                  "之后 20 日内 ≥4 板 27.9%、≥3 板 27.9%、平均最大涨幅 26%，中位 15.7%。"),
    },
}



KEEP = ["date", "code", "name", "strategy", "subtype", "score", "win_rate",
        "v1", "v2", "v3", "v4", "v5", "badge_auction_low",
        "lu_next15", "lu_next20", "lu_next30", "fwd_max_ret", "float_cap", "price",
        "gain15", "dd15", "pos120", "industry", "boards"]



# 低位/股性 LOWPOS 由 core.params 提供

