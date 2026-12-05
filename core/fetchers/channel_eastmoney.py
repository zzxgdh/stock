"""
数据源通道 - 东方财富 (push2his.eastmoney.com)

API: http://push2his.eastmoney.com/api/qt/stock/kline/get
特点: 数据最全面，含成交量(手)、成交额、换手率、涨跌幅等
返回格式: JSON, klines 数组逗号分隔字符串

字段顺序: 日期,开盘,收盘,最高,最低,成交量,成交额,振幅,涨跌幅,涨跌额,换手率
"""

import requests
from typing import Optional

from .channel_base import BaseChannel


class EastMoneyChannel(BaseChannel):
    """东方财富数据源 - 日K线"""

    name = "eastmoney"

    # 市场代码映射：sh -> 1 (沪市), sz -> 0 (深市), bj -> 0 (北交所归深市查询)
    MARKET_MAP = {
        "sh": "1",
        "sz": "0",
        "bj": "0",
    }

    # K线类型：101=日线, 102=周线, 103=月线
    KLT_DAILY = "101"
    # 复权类型：1=前复权, 0=不复权, 2=后复权
    FQT_FORWARD = "1"

    # 单次请求最大条数
    MAX_COUNT = 3000

    def fetch_daily_bars(
        self,
        code: str,
        start_date: str,
        end_date: str,
    ) -> Optional[list[dict]]:
        """
        获取个股日线数据

        Args:
            code: "sh.600000" 或 "sz.000001" 格式
            start_date: "YYYYMMDD"
            end_date: "YYYYMMDD"
        """
        try:
            market, scode = code.split(".")
            market_id = self.MARKET_MAP.get(market, "1")
            secid = f"{market_id}.{scode}"

            url = "http://push2his.eastmoney.com/api/qt/stock/kline/get"
            params = {
                "secid": secid,
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                "klt": self.KLT_DAILY,
                "fqt": self.FQT_FORWARD,
                "end": "20500101",
                "lmt": self.MAX_COUNT,
            }
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Referer": "https://quote.eastmoney.com/",
            }

            resp = requests.get(url, params=params, headers=headers, timeout=5)
            data = resp.json()

            if data is None or data.get("data") is None:
                return None

            klines = data["data"].get("klines", [])
            if not klines:
                return None

            results = []
            for row in klines:
                # 字段: 日期,开盘,收盘,最高,最低,成交量,成交额,振幅,涨跌幅,涨跌额,换手率
                parts = row.split(",")
                if len(parts) < 7:
                    continue

                date_str = parts[0]
                # 过滤日期范围
                if date_str < start_date:
                    continue
                if date_str > end_date:
                    continue

                o = float(parts[1])
                c = float(parts[2])
                h = float(parts[3])
                l = float(parts[4])
                vol = int(float(parts[5]))       # 成交量(手) -> 股
                amount = float(parts[6])          # 成交额(元)

                results.append({
                    "date": date_str,
                    "code": code,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                    "volume": vol,
                    "amount": amount,
                })

            return results if results else None

        except requests.exceptions.RequestException as e:
            print(f"    [东方财富] {code} 请求失败: {e}")
            raise  # 网络异常抛给上层，让熔断机制感知
        except (KeyError, ValueError, TypeError) as e:
            print(f"    [东方财富] {code} 数据解析失败: {e}")
            return None
        except Exception as e:
            print(f"    [东方财富] {code} 未知错误: {e}")
            return None
