"""
数据源通道 - 网易财经 (quotes.money.163.com)

API: http://quotes.money.163.com/service/chddata.html
特点: 返回CSV格式，含前收盘价、涨跌幅、换手率等丰富字段
返回格式: GBK编码的CSV

字段: 日期,股票代码,名称,收盘价,最高价,最低价,开盘价,前收盘,
       涨跌额,涨跌幅,换手率,成交量,成交金额,总市值,流通市值
"""

import requests
import time
import random
from io import StringIO
from typing import Optional

from .channel_base import BaseChannel


class NeteaseChannel(BaseChannel):
    """网易财经数据源 - 历史日K线（CSV格式）"""

    name = "netease"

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

            # 网易代码格式：沪市(6开头)加前缀0, 深市/创业板加前缀1
            if market == "sh":
                netease_code = "0" + scode
            else:
                netease_code = "1" + scode

            # 日期格式转换：YYYYMMDD -> YYYYMMDD (网易接受此格式)
            url = "http://quotes.money.163.com/service/chddata.html"
            params = {
                "code": netease_code,
                "start": start_date,
                "end": end_date,
                "fields": (
                    "TCLOSE;HIGH;LOW;TOPEN;LCLOSE;"
                    "CHG;PCHG;TURNOVER;VOTURNOVER;VATURNOVER;TCAP;MCAP"
                ),
            }
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Referer": "https://money.163.com/",
            }

            resp = requests.get(url, params=params, headers=headers, timeout=5)
            resp.encoding = "gbk"

            text = resp.text
            if not text or "暂无数据" in text or text.strip().startswith("<"):
                return None

            # 跳过第一行说明文字，解析CSV
            lines = text.strip().split("\n")
            if len(lines) < 2:
                return None

            # 第一行可能是说明，第二行是表头，从第三行开始是数据
            data_start = 1
            for i, line in enumerate(lines):
                if "日期" in line and "收盘价" in line:
                    data_start = i + 1
                    break

            if data_start >= len(lines):
                return None

            results = []
            for line in lines[data_start:]:
                # 字段: 日期,代码,名称,收盘价,最高价,最低价,开盘价,前收盘,
                #        涨跌额,涨跌幅,换手率,成交量,成交额,总市值,流通市值
                # 注意：CSV中可能有引号包裹的字段
                parts = self._parse_csv_line(line)
                if len(parts) < 13:
                    continue

                date_str = parts[0].strip().strip("'").strip('"')
                if not date_str or date_str == "None":
                    continue
                # 日期格式: "2024-01-02" -> "2024-01-02"
                date_str = date_str.replace("-", "")

                # 过滤日期范围
                if date_str < start_date or date_str > end_date:
                    continue

                try:
                    o = float(parts[6]) if parts[6] and parts[6] != "None" else 0.0
                    h = float(parts[4]) if parts[4] and parts[4] != "None" else 0.0
                    l = float(parts[5]) if parts[5] and parts[5] != "None" else 0.0
                    c = float(parts[3]) if parts[3] and parts[3] != "None" else 0.0
                    vol = int(float(parts[11])) if parts[11] and parts[11] != "None" else 0
                    amount = float(parts[12]) if parts[12] and parts[12] != "None" else 0.0
                except (ValueError, IndexError):
                    continue

                if o == 0.0 and c == 0.0:
                    continue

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

            # 网易返回数据是倒序的（最新在前），需要反转
            results.reverse()
            return results if results else None

        except requests.exceptions.RequestException as e:
            print(f"    [网易] {code} 请求失败: {e}")
            raise  # 网络异常抛给上层，让熔断机制感知
        except (ValueError, IndexError) as e:
            print(f"    [网易] {code} 数据解析失败: {e}")
            return None
        except Exception as e:
            print(f"    [网易] {code} 未知错误: {e}")
            return None

    @staticmethod
    def _parse_csv_line(line: str) -> list[str]:
        """简易CSV行解析，处理引号包裹的字段"""
        result = []
        current = ""
        in_quotes = False
        for ch in line:
            if ch == '"':
                in_quotes = not in_quotes
            elif ch == "," and not in_quotes:
                result.append(current)
                current = ""
            else:
                current += ch
        result.append(current)
        return result
