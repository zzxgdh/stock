"""
数据源通道 - 腾讯财经 (ifzq.gtimg.cn)

API: https://web.ifzq.gtimg.cn/appstock/app/fqkline/get
参数格式: code,day,start_date,,count,adjust
注意: 第5个参数是 返回条数(count)，不是结束日期！
返回格式: [date, open, close, high, low, volume(百股)]
"""

import requests
from datetime import datetime, timedelta
from typing import Optional

from .channel_base import BaseChannel


class TencentChannel(BaseChannel):
    """腾讯财经数据源"""

    name = "tencent"

    STOCK_MARKET_MAP = {
        "sh": "sh",
        "sz": "sz",
        "bj": "bj",   # 北交所(43/83/87/88/920)腾讯用 bj 前缀
    }

    # 单次请求最大条数（300条约覆盖1年+交易日数据，足够了）
    REQUEST_COUNT = 300

    def fetch_daily_bars(
        self,
        code: str,
        start_date: str,
        end_date: str,
    ) -> Optional[list[dict]]:
        try:
            # 转换代码格式: "sh.600000" -> "sh600000"
            market, scode = code.split(".")
            query_code = f"{self.STOCK_MARKET_MAP.get(market, 'sh')}{scode}"

            # 日期转为 YYYY-MM-DD 格式（Tencent API 要求）
            start_fmt = f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:8]}"

            # 腾讯API在请求日期=今天且未收盘时返回空数据。
            # 解决：始终把API的起始日往前挪一天，确保至少有一个已完成的交易日。
            api_start_dt = datetime.strptime(start_fmt, "%Y-%m-%d") - timedelta(days=1)
            api_start_fmt = api_start_dt.strftime("%Y-%m-%d")

            # Tencent API 第5个参数是返回条数(count)，不是结束日期
            url = (
                f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                f"?param={query_code},day,{api_start_fmt},,{self.REQUEST_COUNT},qfq"
            )

            resp = requests.get(url, timeout=5)
            data = resp.json()

            if data.get("code") != 0:
                return None

            # Tencent 返回结构: data.{code}.qfqday
            dd = data.get("data")
            if not isinstance(dd, dict):
                return None

            klines = dd.get(query_code, {}).get("qfqday", [])
            if not klines:
                # 北交所股票可能挂在 sh 前缀下
                klines = dd.get(f"sh{scode}", {}).get("qfqday", [])

            if not klines:
                return None

            results = []
            for row in klines:
                # [date, open, close, high, low, volume(百股)]
                # 注意: 除权除息日可能会有第7个元素(分红信息dict)
                d, o, c, h, l, v, *_ = row

                # 按 start_date / end_date 过滤（统一去除日期中的 "-" 再比较）
                start_clean = start_date.replace("-", "")
                end_clean = end_date.replace("-", "")
                d_clean = d.replace("-", "")
                if d_clean < start_clean or d_clean > end_clean:
                    continue

                vol = int(float(v) * 100)  # 百股 -> 股

                # 估算成交额 = 均价 * 成交量
                avg_price = (float(o) + float(c)) / 2.0
                amount = avg_price * vol

                results.append({
                    "date": d,
                    "code": code,
                    "open": float(o),
                    "high": float(h),
                    "low": float(l),
                    "close": float(c),
                    "volume": vol,
                    "amount": round(amount, 2),
                })

            return results if results else None

        except requests.exceptions.RequestException as e:
            print(f"    [腾讯] {code} 请求失败: {e}")
            raise  # 网络异常抛给上层，让熔断机制感知
        except (KeyError, ValueError, TypeError) as e:
            print(f"    [腾讯] {code} 数据解析失败: {e}")
            return None
        except Exception as e:
            print(f"    [腾讯] {code} 未知错误: {e}")
            return None


class TencentRealtimeChannel(BaseChannel):
    """
    腾讯实时行情通道 (备用)

    后续可扩展港股通等数据
    """

    name = "tencent_realtime"

    def fetch_daily_bars(
        self,
        code: str,
        start_date: str,
        end_date: str,
    ) -> Optional[list[dict]]:
        return None
