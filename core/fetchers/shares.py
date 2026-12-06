"""
2buy 策略 — 补齐缺失数据: 历史流通股本 → 历史换手率 / 流通市值 / 涨跌停标记

【本地数据缺什么】
  data/process/a_stock_daily_all/*.csv 只有:
      date, code, open, high, low, close, preclose, volume, amount
  2buy 策略需要而本地没有的:
    1. 换手率 —— 「周四、周五换手率均 > 15%」无法直接计算
       本地只有成交量; market_cap.csv 只有"当前"股本快照, 无历史
       => 用「历史流通股本」+ 成交量 还原每日换手率
    2. 历史流通股本 —— 换手率与流通市值过滤都需要
    3. ST 状态历史 —— 影响涨跌停幅度 (主板 ST 为 ±5%), 本地只有当前名称
       (见 PLAN.txt「数据缺口」)
    4. 精确前收盘 (除权除息日) —— 本地 preclose = 上一行 close, 送转/高分红日失真

【数据来源调研结论 (本机网络实测, 2026-12)】
  x 东方财富 push2his kline   -> 不可达 (Connection aborted; 仅 IPv6, 请求被拦)
  x 网易 chddata (自带换手率) -> 502 Bad Gateway
  x baostock 登录             -> 无响应 (项目注释亦标注"服务不可用")
  OK 新浪 getAmountBySymbol   -> 历史流通股本变动序列(万股), 002197 末值
     53400.0012万股 = 534,000,012 股, 与东财 f85 完全一致
  OK 新浪 K线 (项目已用)       -> 不复权 OHLC + 成交量(股), 与本地 CSV 完全一致
  => 方案: 新浪流通股本(1 请求/股) + 本地成交量 = 历史换手率; 涨跌停由 OHLC 计算

【输出】
  strategy_2buy/data/float_shares/<code>.parquet   流通股本变动历史缓存
  strategy_2buy/data/enriched/<code>.parquet       日线 + 换手率 + 涨跌停标记
  strategy_2buy/data/daily_enriched.parquet        合并总表 (screen.py 读取)

【用法】
  python3 strategy_2buy/fetch_extra_data.py           # 增量补齐
  python3 strategy_2buy/fetch_extra_data.py --force   # 全量重抓
  python3 strategy_2buy/fetch_extra_data.py --limit 10
"""

import os
import sys
import json
import glob
import time
import argparse
import threading
import requests
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.paths import RAW_DIR as DATA_DIR, FLOAT_DIR as FLOAT_SHARE_DIR, ENRICHED_DIR, MARKET_CAP_CSV
from core.enrich import read_stock_csv, enrich_daily, ENRICH_COLS


AMOUNT_URL = (
    "https://stock.finance.sina.com.cn/stock/api/jsonp.php/"
    "var%20KKE_ShareAmount_{sym}=/StockService.getAmountBySymbol?_=20&symbol={sym}"
)
WORKERS = 8
RETRY = 2
TIMEOUT = (5, 15)

_thread_local = threading.local()


def get_session():
    if not hasattr(_thread_local, "s"):
        s = requests.Session()
        s.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
            "Referer": "https://finance.sina.com.cn/",
        })
        _thread_local.s = s
    return _thread_local.s


def fetch_float_shares(sina_code: str):
    """新浪历史流通股本 (万股) -> DataFrame[date, float_shares]"""
    last = None
    for _ in range(RETRY + 1):
        try:
            r = get_session().get(AMOUNT_URL.format(sym=sina_code), timeout=TIMEOUT)
            txt = r.text
            body = txt[txt.find("["): txt.rfind("]") + 1]
            if not body:
                return None
            data = json.loads(body)
            if not data:
                return None
            df = pd.DataFrame(data)
            df["date"] = pd.to_datetime(df["date"], errors="coerce")
            df["float_shares"] = pd.to_numeric(df["amount"], errors="coerce") * 1e4
            df = df.dropna(subset=["date", "float_shares"])
            df = df[df["float_shares"] > 0]
            df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date")
            return df[["date", "float_shares"]].reset_index(drop=True)
        except Exception as e:
            last = e
            time.sleep(0.5)
    print(f"  [WARN] {sina_code} 流通股本抓取失败: {last}")
    return None


def code_name_of(path: str):
    base = os.path.basename(path)[:-4]
    code, _, name = base.partition("_")
    return code, name


def fallback_float_shares(code: str):
    """新浪无股本数据(长期停牌/退市风险股)时, 用 market_cap.csv 的当前流通股本近似

    注意: 该方式假定流通股本全程不变, 仅作兜底, 换手率会有偏差
    """
    try:
        mc = pd.read_csv(MARKET_CAP_CSV, dtype={"code": str})
        row = mc[mc["code"].str.zfill(6) == code]
        if len(row) == 0:
            return None
        shares = float(row["shares_yi"].iloc[0]) * 1e8
        if not shares > 0:
            return None
        print(f"  [WARN] {code} 新浪无股本历史, 回退 market_cap.csv 当前流通股本 {shares/1e8:.2f}亿股")
        return pd.DataFrame({"date": [pd.Timestamp("1990-01-01")], "float_shares": [shares]})
    except Exception:
        return None


def float_cache_path(code: str) -> str:
    return os.path.join(FLOAT_SHARE_DIR, f"{code}.parquet")


def enriched_cache_path(code: str) -> str:
    return os.path.join(ENRICHED_DIR, f"{code}.parquet")


def task_one(csv_path: str, force: bool):
    """单只股票: 流通股本(带缓存) -> enrich -> 落盘"""
    code, name = code_name_of(csv_path)
    out = enriched_cache_path(code)
    if not force and os.path.exists(out):
        if os.path.getmtime(out) >= os.path.getmtime(csv_path):
            return "skip"

    # 1) 流通股本 (按代码缓存, 只有缺失或 force 才重新抓)
    fc = float_cache_path(code)
    float_df = None
    if os.path.exists(fc) and not force:
        try:
            float_df = pd.read_parquet(fc)
        except Exception:
            float_df = None
    if float_df is None or force:
        from core.board import market_prefix
        market = market_prefix(code)          # sh / sz / bj (含北交所 920 段)
        float_df = fetch_float_shares(f"{market}{code}")
        if float_df is None:
            float_df = fallback_float_shares(code)      # 新浪无数据时兜底
        if float_df is not None:
            float_df.to_parquet(fc, index=False)

    if float_df is None:
        return "fail"

    # 2) enrich
    df = read_stock_csv(csv_path)
    if df.empty:
        return "fail"
    df = enrich_daily(df, name, float_df)
    df[ENRICH_COLS].to_parquet(out, index=False)
    return "ok"


def merge_all():
    files = sorted(glob.glob(os.path.join(ENRICHED_DIR, "*.parquet")))
    if not files:
        print("  无 enriched 缓存, 跳过合并")
        return
    parts = []
    for f in tqdm(files, desc="合并", unit="只"):
        try:
            parts.append(pd.read_parquet(f))
        except Exception:
            continue
    all_df = pd.concat(parts, ignore_index=True)
    all_df["date"] = pd.to_datetime(all_df["date"])
    all_df = all_df.drop_duplicates(subset=["date", "code"], keep="last")
    all_df = all_df.sort_values(["code", "date"]).reset_index(drop=True)
    all_df.to_parquet(ENRICHED_PARQUET, index=False)
    print(f"  合并完成: {len(all_df):,} 行 / {all_df['code'].nunique()} 只 "
          f"| {all_df['date'].min().date()} ~ {all_df['date'].max().date()}")
    print(f"  → {ENRICHED_PARQUET}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="全量重抓")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 只 (调试)")
    ap.add_argument("--workers", type=int, default=WORKERS)
    ap.add_argument("--merge-only", action="store_true", help="只重新合并总表")
    args = ap.parse_args()

    os.makedirs(FLOAT_SHARE_DIR, exist_ok=True)
    os.makedirs(ENRICHED_DIR, exist_ok=True)

    if not args.merge_only:
        files = sorted(glob.glob(os.path.join(DATA_DIR, "*.csv")))
        if args.limit:
            files = files[: args.limit]
        print(f"2buy 数据补齐 (新浪历史流通股本 → 换手率/涨跌停): {len(files)} 只 | "
              f"并发 {args.workers} | force={args.force}")
        stats = {"ok": 0, "skip": 0, "fail": 0}
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(task_one, f, args.force): f for f in files}
            for fut in tqdm(as_completed(futs), total=len(futs), desc="补齐", unit="只"):
                try:
                    stats[fut.result()] += 1
                except Exception:
                    stats["fail"] += 1
        print(f"  完成: 更新 {stats['ok']} | 跳过 {stats['skip']} | 失败 {stats['fail']}")

    merge_all()


if __name__ == "__main__":
    main()
