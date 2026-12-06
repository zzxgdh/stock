"""
数据源通道 - 新浪财经 (money.finance.sina.com.cn)

API: http://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData
特点: 数据较为完整，含成交量(股)
返回格式: day, open, high, low, close, volume, ...

当日数据: K线API盘中不返回当天未收盘的bar，此时自动用新浪实时行情API补充。
"""

import requests
import json
from datetime import datetime
from typing import Optional

from .channel_base import BaseChannel


class SinaChannel(BaseChannel):
    """新浪财经数据源 - 日K线"""

    name = "sina"

    STOCK_MARKET_MAP = {
        "sh": "sh",
        "sz": "sz",
        "bj": "bj",     # 北交所(43/83/87/88/920)新浪用 bj 前缀; 写成 sh 会拿到 null
    }

    def fetch_daily_bars(
        self,
        code: str,
        start_date: str,
        end_date: str,
    ) -> Optional[list[dict]]:
        try:
            market, scode = code.split(".")
            query_code = f"{self.STOCK_MARKET_MAP.get(market, 'sh')}{scode}"

            # Sina scale=240 表示日线, datalen 最大取 8000 条
            url = (
                "http://money.finance.sina.com.cn/quotes_service/api/json_v2.php"
                "/CN_MarketData.getKLineData"
            )
            params = {
                "symbol": query_code,
                "scale": "240",
                "datalen": "8000",
            }

            resp = requests.get(url, params=params, timeout=(3, 5))
            raw_text = resp.text

            # Sina 返回 JSON 数组字符串
            if not raw_text or raw_text.startswith("<"):
                return None

            rows = json.loads(raw_text)
            if not rows or not isinstance(rows, list):
                return None

            # 过滤日期范围
            # 统一转为 YYYYMMDD 格式比较，避免 "2026-06-16" vs "20260616" 字符串比较出错
            start_clean = start_date.replace("-", "")
            end_clean = end_date.replace("-", "")
            results = []
            for row in rows:
                day = row.get("day", "")
                if not day:
                    continue
                # day 格式: "2026-05-19 15:00:00" -> date_part="2026-05-19", date_norm="20260519"
                date_part = day.split(" ")[0]
                date_norm = date_part.replace("-", "")

                if date_norm < start_clean:
                    continue
                if date_norm > end_clean:
                    continue

                o = float(row["open"])
                h = float(row["high"])
                l = float(row["low"])
                c = float(row["close"])
                vol = int(float(row["volume"]))

                # 估算成交额
                avg_price = (o + c) / 2.0
                amount = avg_price * vol

                results.append({
                    "date": date_part,
                    "code": code,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                    "volume": vol,
                    "amount": round(amount, 2),
                })

            # Sina 返回从最新往前推的数据，需要反转
            results.reverse()

            # === 当日实时行情补充 ===
            # K线API在盘中不返回当天未收盘的bar，此时从实时API补充
            today_clean = datetime.now().strftime("%Y%m%d")
            if start_clean <= today_clean <= end_clean:
                existing_dates = {r["date"] for r in results}
                today_fmt = f"{today_clean[:4]}-{today_clean[4:6]}-{today_clean[6:8]}"
                if today_fmt not in existing_dates:
                    rt_bar = self._fetch_realtime_bar(code, today_fmt)
                    if rt_bar:
                        results.append(rt_bar)

            return results

        except requests.exceptions.RequestException as e:
            print(f"    [新浪] {code} 请求失败: {e}")
            raise  # 网络异常抛给上层，让熔断机制感知
        except (json.JSONDecodeError, KeyError, ValueError) as e:
            print(f"    [新浪] {code} 数据解析失败: {e}")
            return None
        except Exception as e:
            print(f"    [新浪] {code} 未知错误: {e}")
            return None

    @staticmethod
    def _fetch_realtime_bar(code: str, date_str: str) -> Optional[dict]:
        """
        从新浪实时行情API获取当日bar（盘中/收盘后均可）。

        Args:
            code: "sh.600000" 格式
            date_str: "2026-06-26" 格式

        Returns:
            dict | None: 标准格式的日线bar，失败返回None
        """
        try:
            market, scode = code.split(".")
            query_code = f"{self.STOCK_MARKET_MAP.get(market, 'sh')}{scode}"

            url = f"http://hq.sinajs.cn/list={query_code}"
            headers = {"Referer": "https://finance.sina.com.cn"}

            resp = requests.get(url, headers=headers, timeout=(3, 5))
            raw = resp.text

            if not raw or "hq_str_" not in raw:
                return None

            data_str = raw.split('"')[1] if '"' in raw else ""
            if not data_str:
                return None

            fields = data_str.split(",")
            if len(fields) < 32:
                return None

            # 字段: 0:名称 1:今开 2:昨收 3:现价 4:最高 5:最低 8:成交量 9:成交额 30:日期
            return {
                "date": fields[30],
                "code": code,
                "open": float(fields[1]),
                "high": float(fields[4]),
                "low": float(fields[5]),
                "close": float(fields[3]),
                "volume": int(float(fields[8])),
                "amount": float(fields[9]),
            }

        except Exception:
            return None
