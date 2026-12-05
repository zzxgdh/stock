"""
数据源通道 - Baostock (原数据源)

特点: 原脚本使用的数据源，目前服务不可用，保留作为将来恢复时的备选
"""

import os
import contextlib
from typing import Optional

from .channel_base import BaseChannel


class BaostockChannel(BaseChannel):
    """Baostock 数据源 - 原方案保留"""

    name = "baostock"

    def __init__(self):
        self._logged_in = False

    def _ensure_login(self):
        if not self._logged_in:
            import baostock as bs
            with open(os.devnull, "w") as f, contextlib.redirect_stdout(f):
                lg = bs.login()
            if lg.error_code == "0":
                self._logged_in = True

    def fetch_daily_bars(
        self,
        code: str,
        start_date: str,
        end_date: str,
    ) -> Optional[list[dict]]:
        try:
            import baostock as bs

            self._ensure_login()
            if not self._logged_in:
                return None

            rs = bs.query_history_k_data_plus(
                code=code,
                fields="date,code,open,high,low,close,preclose,volume,amount,adjustflag",
                start_date=start_date,
                end_date=end_date,
                frequency="d",
                adjustflag="3",
            )

            if rs.error_code != "0":
                return None

            results = []
            while rs.next():
                row = rs.get_row_data()
                results.append({
                    "date": row[0],
                    "code": row[1],
                    "open": float(row[2]),
                    "high": float(row[3]),
                    "low": float(row[4]),
                    "close": float(row[5]),
                    "volume": int(row[7]),
                    "amount": float(row[8]),
                })

            return results if results else None

        except Exception as e:
            print(f"    [Baostock] {code} 请求失败: {e}")
            raise  # Baostock 抛给上层，让熔断机制感知
