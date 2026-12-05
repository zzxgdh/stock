"""
统一数据获取器 - 多数据源自动切换 + 通道熔断

按优先级尝试各个数据源，当前通道失败时自动切换到下一个可用通道。
连续失败 N 次的通道会被熔断，本次批量更新中不再尝试。

数据源清单（按优先级排列）:
  1. 新浪财经  - 日K线，当前最稳定
  2. 新浪实时   - 盘中行情，用于获取当天未收盘数据
  3. 腾讯财经  - 前复权数据（注意WAF限流）
  4. 东方财富  - 数据最全面，含真实成交额
  5. 网易财经  - CSV格式，含前收盘价
  6. Baostock  - 原始方案，需安装baostock库
"""

from typing import Optional

from .channel_base import BaseChannel
from .channel_eastmoney import EastMoneyChannel
from .channel_tencent import TencentChannel
from .channel_netease import NeteaseChannel
from .channel_sina import SinaChannel
from .channel_sina_realtime import SinaRealtimeChannel
from .channel_baostock import BaostockChannel
from .stock_converter import convert_code


# ================== 全局通道注册表 ==================
# 按优先级排序，越靠前优先级越高
# 可以通过外部配置动态修改
CHANNEL_REGISTRY: list[type[BaseChannel]] = [
    SinaChannel,          # 新浪日K线 - 历史数据首选
    SinaRealtimeChannel,  # 新浪实时行情 - 当天盘中数据
    TencentChannel,       # 腾讯财经 - 前复权数据（注意WAF限流）
    EastMoneyChannel,     # 东方财富 - 数据最全面
    NeteaseChannel,       # 网易财经 - CSV格式数据
    BaostockChannel,      # Baostock - 原始方案(需baostock库)
]

# 熔断阈值：连续网络异常多少次后跳过该通道
# 注意：返回空数据不计入熔断（可能只是该股票在此数据源不存在）
CIRCUIT_BREAK_THRESHOLD = 10


class StockDataFetcher:
    """
    统一股票数据获取器（带通道熔断）

    用法:
        fetcher = StockDataFetcher()
        bars = fetcher.fetch("sh.600000", "2026-05-19", "2026-06-15")
        if bars:
            print(f"获取到 {len(bars)} 条记录")

    熔断机制:
        某个通道连续失败 >= CIRCUIT_BREAK_THRESHOLD 次后，
        本次批量更新中自动跳过该通道，避免无效等待。
        下次新建 StockDataFetcher 实例时重置。
    """

    def __init__(self, channels: Optional[list[BaseChannel]] = None):
        """
        Args:
            channels: 自定义通道列表，不传则使用全局 CHANNEL_REGISTRY
        """
        if channels is not None:
            self.channels = channels
        else:
            self.channels = [cls() for cls in CHANNEL_REGISTRY]

        # 熔断状态追踪
        self._dead_channels: set[str] = set()        # 已被熔断的通道名
        self._consecutive_failures: dict[str, int] = {}  # 连续失败计数

    def fetch(
        self,
        code: str,
        start_date: str,
        end_date: str,
    ) -> Optional[list[dict]]:
        """
        从多个数据源依次尝试获取股票日线数据

        Args:
            code: 股票代码，支持 "600000" 或 "sh.600000" 格式
            start_date: 起始日期 "YYYY-MM-DD" 或 "YYYYMMDD"
            end_date: 结束日期 "YYYY-MM-DD" 或 "YYYYMMDD"

        Returns:
            list[dict] | None: 统一格式的日线数据，全部失败返回 None
        """
        # 规范化日期格式
        start = start_date.replace("-", "")
        end = end_date.replace("-", "")

        # 规范化股票代码
        full_code = code if "." in code else convert_code(code)

        first_channel = self.channels[0].name if self.channels else None

        for channel in self.channels:
            ch_name = channel.name

            # === 熔断检查 ===
            if ch_name in self._dead_channels:
                continue

            try:
                result = channel.fetch_daily_bars(full_code, start, end)
                if result is not None and len(result) > 0:
                    # 成功 → 重置该通道的熔断计数
                    self._consecutive_failures[ch_name] = 0
                    # 只在非首选通道成功时打印（说明发生了切换），减少噪音
                    if ch_name != first_channel:
                        print(f"    → [{ch_name}] 兜底成功 {len(result)} 条")
                    return result
                # 返回空数据：通道正常但该股票无数据，不计入熔断
            except Exception as e:
                # 网络异常才计入熔断
                self._mark_failure(ch_name)

        print(f"    ✗ {full_code} 所有可用数据源均失败")
        return None

    def _mark_failure(self, channel_name: str):
        """记录一次失败，达到阈值则熔断"""
        self._consecutive_failures[channel_name] = \
            self._consecutive_failures.get(channel_name, 0) + 1

        if self._consecutive_failures[channel_name] >= CIRCUIT_BREAK_THRESHOLD:
            if channel_name not in self._dead_channels:
                self._dead_channels.add(channel_name)
                print(f"    ⚡ [{channel_name}] 连续失败 {CIRCUIT_BREAK_THRESHOLD} 次，已熔断（本次跳过）")

    def fetch_batch(
        self,
        codes: list[str],
        start_date: str,
        end_date: str,
    ) -> dict[str, Optional[list[dict]]]:
        """
        批量获取多只股票数据

        Args:
            codes: 股票代码列表
            start_date: 起始日期
            end_date: 结束日期

        Returns:
            dict: {code: bars_or_None}
        """
        results = {}
        for code in codes:
            results[code] = self.fetch(code, start_date, end_date)
        return results
