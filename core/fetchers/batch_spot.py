"""
批量实时行情通道 —— 一次请求拿几百只股票的当日K线

用途: 每日增量更新(只需补"今天"这一根)时, 替代逐只请求
      5584 只 × 1 次 = 5584 个请求(20 分钟, 且必被限流)
      改成每批 300 只 = 19 个请求(约 3~5 秒)

接口: http://hq.sinajs.cn/list=sh600000,sz000001,bj920000,...
      (需要 Referer, 返回 GBK)

字段: 0名称 1今开 2昨收 3现价 4最高 5最低 8成交量(股) 9成交额(元) 30日期 31时间
      停牌股返回全 0 且日期是旧的 → 自动过滤
"""

import time

import requests

from core.board import market_prefix

URL = "http://hq.sinajs.cn/list="
HEADERS = {
    "Referer": "https://finance.sina.com.cn",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}
DEFAULT_BATCH = 300


def _parse_line(line):
    """var hq_str_sh600000="名称,今开,昨收,现价,最高,最低,...,日期,时间,...";"""
    try:
        if '"' not in line:
            return None, None
        head, body = line.split("=", 1)
        key = head.strip().replace("var hq_str_", "")
        f = body.strip().strip('";').split(",")
        if len(f) < 32:
            return key, None
        op, pre, px, hi, lo = (float(f[1]), float(f[2]), float(f[3]),
                               float(f[4]), float(f[5]))
        vol = int(float(f[8] or 0))
        amt = float(f[9] or 0)
        d = f[30]
        # 停牌/无效: 价格全 0 或日期不是 YYYY-MM-DD
        if op <= 0 or px <= 0 or hi <= 0 or lo <= 0 or vol <= 0:
            return key, None
        if len(d) != 10 or d[4] != "-":
            return key, None
        return key, dict(date=d, open=op, high=hi, low=lo, close=px,
                         preclose=pre if pre > 0 else op, volume=vol, amount=amt)
    except Exception:
        return None, None


def fetch_spot(codes, batch=DEFAULT_BATCH, timeout=15, retry=2, sleep=0.15):
    """批量取当日行情

    Args:
        codes: 6 位纯代码列表
    Returns:
        dict: code(6位) -> bar dict (只含有效行)
    """
    out = {}
    codes = [str(c).zfill(6) for c in codes]
    for i in range(0, len(codes), batch):
        chunk = codes[i:i + batch]
        q = ",".join(market_prefix(c) + c for c in chunk)
        for attempt in range(retry + 1):
            try:
                r = requests.get(URL + q, headers=HEADERS, timeout=timeout)
                r.encoding = "gbk"
                for line in r.text.strip().split("\n"):
                    key, bar = _parse_line(line)
                    if key and bar:
                        out[key[-6:]] = bar
                break
            except Exception:
                if attempt >= retry:
                    break
                time.sleep(sleep * (attempt + 2))
        time.sleep(sleep)
    return out
