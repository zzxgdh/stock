"""
统一参数 —— 全项目唯一的阈值来源（逻辑层，全部进 Git）

改完这里，重跑 `python3 scripts/update.py --stages signals,xlsx` 即可生效。
"""

# ==================== 涨跌停规则 ====================
LIMIT_RATE = {
    "main": 0.10,   # 主板
    "gem": 0.20,    # 创业板 300/301, 科创板 688/689
    "bj": 0.30,     # 北交所 43/83/87/88 + 920 新段
    "st": 0.05,     # 主板 ST
}
TICK_TOL = 0.011    # 涨跌停价判定的价格容差(元)

# ==================== 候选池构建参数 ====================
CAND_2BUY_PARAMS = {
    "thu_drop_pct": -1.0,       # 周四跌幅(宽松, 规则再收紧)
    "turnover_min": 8.0,        # 换手率下限(宽松)
    "prior_lookback": 20,       # 之前多少日内有涨停/炸板
    "min_history_days": 120,
}
CAND_SIDEWAYS_PARAMS = {
    "w_min": 5,                 # 最短横盘天数
    "w_max": 12,                # 最长横盘天数
    "range_max": 0.13,          # 窗口内收盘振幅上限
    "red_ratio_min": 0.65,      # 收盘>开盘 的天数占比下限
    "min_history_days": 120,
}
# 涨停支撑法候选池构建参数
SUPPORT_CAND = {
    "look_back": 5,             # 回看多少个交易日内的涨停
    "ds_min": 1, "ds_max": 4,   # 距最近涨停的交易日数范围
    "pct_min": -3.0, "pct_max": 3.0,   # 支撑日涨跌幅区间
    "amt_min": 1.2,             # 放量倍数下限
    "hold_min": -3.0,           # 相对涨停日收盘的回撤下限(%)
    "warmup": 120,
}

# ==================== 标签 / 训练测试切分 ====================
TRAIN_END = "2024-12-31"
TEST_START = "2025-01-01"
LABEL = {"fwd_window": 15, "min_limit_ups": 5}

# ==================== 三大策略的最终规则参数 ====================
# 通用规模过滤
FILTERS = {
    "float_cap_max": 500.0,   # 流通市值上限(亿)
    "price_max": 100.0,       # 股价上限(元)
}
# 低位 / 股性
LOWPOS = {
    "pos120_max": 65.0,       # 120日区间位置 <= 65%
    "overheat_gain": 30.0,    # 前15日涨幅 > 30%
    "overheat_dd": -30.0,     # 且从高点回落 >= 30% → 视为过山车剔除
}
# 涨停支撑法
SUPPORT_PARAMS = {
    "lhb_min": 1,             # 近10日龙虎榜上榜次数 >= 1
    "dd15_max": -7.72,        # 距15日高点回落 <= -7.72%
    "rng20_min": 64.37,       # 20日振幅(仅用于档位标注)
}
# 高概率档（探索得到，目标=之后20日内涨停>=4）
SUPPORT_TIERS = {
    "hp": dict(lu60_min=7, amt_5_60_min=3.44, ds_lhb_max=51,
               sec_lu_5d_min=3, con_lu_sum_min=49),
    "lowpos": dict(rng20_min=66.26, ds_lhb_max=72, turn_ma20_min=3.93,
                   dd15_max=-5.23, float_cap_min=8.63),
}

# ==================== 2buy 二阶过滤（数据拟合: 命中率 6.6% → 14.4%）====================
# 依据: 2299 个 2buy 候选(2015~2026), 标签=信号后最大涨幅>40%
#   现规则 348 条 → 6.6% ; 加本过滤 90 条 → 14.4% (训练 12% / 测试 14%)
#   三个参考样本(证通电子/东方海洋/圣阳股份) 全部满足
BUY2_POST = dict(
    dd15_max=-5.0,        # 前15日从高点回落 ≥5%  (洗盘要够深)
    fri_turn_min=18.0,    # 周五换手 ≥18%
    amt_yi_min=2.0,       # 周五成交额 ≥2 亿 (要有真金白银)
    vol_ratio_min=1.5,    # 当日额 / 20日均 ≥1.5 倍 (放量)
    float_cap_min=30.0,   # 流通市值 ≥30 亿 (剔除超小盘)
)

# ==================== 经验胜率口径 ====================
WINRATE_LABEL = {
    "2buy": ("lu_next15", 3),
    "sideways": ("lu_next15", 3),
    "support": ("lu_next20", 4),
}
WINRATE_MIN_BUCKET = 15
WINRATE_SMOOTH = 8.0

# ==================== 输出/展示 ====================
SIGNAL_START = "2020-01-01"     # 信号表只保留该日期之后
PER_DAY_LIMIT = 30              # 网格每天最多展示多少只
XLSX_DAYS = 7                   # 近一周导出
UPDATE_LOOKBACK = 45            # 增量更新时重算多少个交易日的候选池
DEDUPE_DAYS = 10                # 同股去重天数
