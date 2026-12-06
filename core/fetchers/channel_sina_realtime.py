"""
数据源通道 - 新浪实时行情 (hq.sinajs.cn)

API: http://hq.sinajs.cn/list=
特点: 支持批量获取盘中实时数据，可在未收盘时拿到当天bar
返回字段: 名称,今开,昨收,现价,最高,最低,竞买价,竞卖价,成交量(股),成交额,...日期,时间,..
"""

import requests
from typing import Optional

from .channel_base import BaseChannel


class SinaRealtimeChannel(BaseChannel):
    """新浪实时行情数据源 - 用于获取盘中当天日线"""

    name = "sina_realtime"

    STOCK_MARKET_MAP = {
        "sh": "sh",
        "sz": "sz",
        "bj": "bj",   # 北交所(43/83/87/88/920)新浪实时用 bj 前缀
    }

    def fetch_daily_bars(
        self,
        code: str,
        start_date: str,
        end_date: str,
    ) -> Optional[list[dict]]:
        """
        获取实时行情，仅返回当天（盘中/收盘后均可）的日线bar。

        如果请求范围不包含今天，返回None交由其他通道处理。
        """
        from datetime import datetime

        today_str = datetime.now().strftime("%Y%m%d")
        end_clean = end_date.replace("-", "")
        start_clean = start_date.replace("-", "")

        # 只处理包含今天的请求
        if start_clean > today_str or end_clean < today_str:
            return None

        try:
            market, scode = code.split(".")
            query_code = f"{self.STOCK_MARKET_MAP.get(market, 'sh')}{scode}"

            url = f"http://hq.sinajs.cn/list={query_code}"
            headers = {"Referer": "https://finance.sina.com.cn"}

            resp = requests.get(url, headers=headers, timeout=(3, 5))
            raw = resp.text

            if not raw or "hq_str_" not in raw:
                return None

            # 解析: var hq_str_sh600000="字段1,字段2,...";
            data_str = raw.split('"')[1] if '"' in raw else ""
            if not data_str:
                return None

            fields = data_str.split(",")
            if len(fields) < 32:
                return None

            # 字段索引:
            # 0:名称 1:今开 2:昨收 3:现价 4:最高 5:最低
            # 8:成交量(股) 9:成交额(元) 30:日期 31:时间
            name = fields[0]
            open_p = float(fields[1])
            high = float(fields[4])
            low = float(fields[5])
            price = float(fields[3])      # 当前价（收盘后即收盘价）
            volume = int(float(fields[8]))
            amount = float(fields[9])
            date_str = fields[30]
            time_str = fields[31]

            # 按请求范围过滤
            date_norm = date_str.replace("-", "")
            if date_norm < start_clean or date_norm > end_clean:
                return None

            return [{
                "date": date_str,
                "code": code,
                "open": open_p,
                "high": high,
                "low": low,
                "close": price,
                "volume": volume,
                "amount": amount,
            }]

        except requests.exceptions.RequestException as e:
            raise
        except Exception:
            return None
