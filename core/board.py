"""
板块识别 —— 全项目唯一的「股票属于哪个板块 / 涨跌停多少」判定入口

背景（2026-12 修复）:
  北交所 2024+ 起启用 920xxx 新代码段，之前各处的判断都只认 ("4", "8")，
  导致 920xxx 被当成沪市主板:
    - convert_code("920000") -> "sh.920000"     (应为 bj.920000)
    - 新浪/腾讯通道 bj 映射写成 "sh"            (应为 bj)
    - enrich 用 10% 阈值判断北交所股票涨停      (应为 30%)  -> 会产生假涨停信号
  所以这里统一: 北交所 = 43/83/87/88/920 段。

注意:
  900xxx 是沪市 B 股(仍在上交所)，不要和 920 混；本模块先判北交所前缀再判 "9"。
"""

from core.params import LIMIT_RATE

# 北交所: 43/83/87/88 老段 + 920 新段
BSE_PREFIXES = ("43", "83", "87", "88", "920")
# 创业板/科创板: ±20%
GEM_PREFIXES = ("300", "301", "688", "689")


def norm(code) -> str:
    """统一成 6 位纯数字 (兼容 'sh.600000' / '600000' / 600000)"""
    c = str(code).split(".")[-1].strip()
    return c.zfill(6) if c.isdigit() else c


def is_bse(code) -> bool:
    """是否北交所"""
    return norm(code).startswith(BSE_PREFIXES)


def is_gem(code) -> bool:
    """是否创业板/科创板"""
    return norm(code).startswith(GEM_PREFIXES)


def market_prefix(code) -> str:
    """交易所前缀 sh / sz / bj (用于拼新浪、腾讯等接口的查询代码)"""
    c = norm(code)
    if c.startswith(BSE_PREFIXES):
        return "bj"
    if c.startswith(("6", "5", "9")):     # 6xxxxx 沪A, 5xxxxx 沪基金, 900xxx 沪B
        return "sh"
    return "sz"


def limit_rate_of(code, name: str = "") -> float:
    """当日涨跌停幅度: 创业板/科创板 20%, 北交所 30%, 主板 ST 5%, 其它 10%"""
    c = norm(code)
    if c.startswith(GEM_PREFIXES):
        return LIMIT_RATE["gem"]
    if c.startswith(BSE_PREFIXES):
        return LIMIT_RATE["bj"]
    if "ST" in str(name).upper():
        return LIMIT_RATE["st"]
    return LIMIT_RATE["main"]
