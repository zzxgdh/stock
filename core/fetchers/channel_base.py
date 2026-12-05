"""
数据源通道基类 - 所有数据源必须继承此类
"""

from abc import ABC, abstractmethod
from typing import Optional


class BaseChannel(ABC):
    """数据源通道基类"""

    @property
    @abstractmethod
    def name(self) -> str:
        """通道名称"""
        ...

    @abstractmethod
    def fetch_daily_bars(
        self,
        code: str,
        start_date: str,
        end_date: str,
    ) -> Optional[list[dict]]:
        """
        获取个股日线数据

        Args:
            code: 股票代码，如 "sh.600000" / "sz.000001"
            start_date: 起始日期 "YYYY-MM-DD"
            end_date: 结束日期 "YYYY-MM-DD"

        Returns:
            list[dict] 格式:
            [
                {
                    "date": "2026-05-19",
                    "code": "sh.600000",
                    "open": 9.08,
                    "high": 9.17,
                    "low": 8.94,
                    "close": 8.95,
                    "volume": 127456859,      # 股
                    "amount": 1234567890.0,    # 成交额（元），可选
                },
                ...
            ]
            失败返回 None
        """
        ...

    def is_available(self) -> bool:
        """检测当前数据源是否可用"""
        try:
            result = self.fetch_daily_bars("sh.600000", "20260519", "20260520")
            return result is not None and len(result) > 0
        except Exception:
            return False
