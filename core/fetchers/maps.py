"""
映射 / 基础数据抓取：股票列表、市值股本、板块题材、行业归属、龙虎榜

全部写入 data/raw 或 data/maps（由 core.paths 提供路径，不进 Git）
"""

import os
import time
import glob
import json

import pandas as pd
import requests

from core import paths as P

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36"}


# ---------------- 股票列表 ----------------
def fetch_stock_list() -> int:
    """沪深A股列表 → data/raw/stock_list.txt (代码\\t名称)"""
    url = ("http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "Market_Center.getHQNodeData")
    rows = []
    for node in ("hs_a",):
        for page in range(1, 80):
            try:
                r = requests.get(url, params=dict(page=page, num=100, sort="symbol",
                                                  asc=1, node=node), headers=UA, timeout=15)
                arr = json.loads(r.text) if r.text.strip().startswith("[") else []
            except Exception:
                arr = []
            if not arr:
                break
            for it in arr:
                code = str(it.get("symbol", ""))[-6:]
                name = str(it.get("name", ""))
                if len(code) == 6:
                    rows.append((code, name))
            time.sleep(0.2)
    df = pd.DataFrame(rows, columns=["code", "name"]).drop_duplicates("code")
    os.makedirs(os.path.dirname(P.STOCK_LIST_TXT), exist_ok=True)
    df.to_csv(P.STOCK_LIST_TXT, sep="\t", index=False, header=False, encoding="utf-8")
    return len(df)


# ---------------- 市值/股本快照 ----------------
def fetch_market_cap() -> int:
    """腾讯行情批量取总股本 → data/raw/market_cap.csv"""
    codes = []
    if os.path.exists(P.STOCK_LIST_TXT):
        for line in open(P.STOCK_LIST_TXT, encoding="utf-8"):
            c = line.split("\t")[0].strip()
            if len(c) == 6:
                codes.append(c)
    else:
        for f in glob.glob(os.path.join(P.RAW_DIR, "*.csv")):
            codes.append(os.path.basename(f).split("_")[0])

    def tcode(c):
        from core.board import market_prefix
        return market_prefix(c) + c      # 北交所(43/83/87/88/920) 走 bj 前缀

    out = []
    B = 80
    for i in range(0, len(codes), B):
        batch = [tcode(c) for c in codes[i:i + B]]
        try:
            r = requests.get("http://qt.gtimg.cn/q=" + ",".join(batch), timeout=15)
            r.encoding = "gbk"
            txt = r.text
        except Exception:
            continue
        for line in txt.strip().split("\n"):
            if "=" not in line:
                continue
            try:
                parts = line.split("=", 1)[1].strip('";\n ').split("~")
                if len(parts) < 46:
                    continue
                code, name = parts[2], parts[1]
                price = float(parts[3]) if parts[3] else 0.0
                if price <= 0:
                    continue
                shares = None
                for j in range(len(parts) - 1, 20, -1):
                    try:
                        v = float(parts[j])
                    except Exception:
                        continue
                    if 1e7 < v < 2e13 and 0.5 < v / 1e8 * price < 50000:
                        shares = v
                        break
                if shares:
                    out.append(dict(code=code, name=name, price=price,
                                    shares_yi=round(shares / 1e8, 2),
                                    total_cap_yi=round(shares / 1e8 * price, 2)))
            except Exception:
                continue
        time.sleep(0.2)
    df = pd.DataFrame(out).drop_duplicates("code") if out else pd.DataFrame(
        columns=["code", "name", "price", "shares_yi", "total_cap_yi"])
    os.makedirs(os.path.dirname(P.MARKET_CAP_CSV), exist_ok=True)
    df.to_csv(P.MARKET_CAP_CSV, index=False, encoding="utf-8-sig")
    return len(df)


def seed_raw_files(limit=0) -> int:
    """为每只股票建一个空的原始日线 CSV（后续 raw 阶段往里追加）"""
    os.makedirs(P.RAW_DIR, exist_ok=True)
    pairs = []
    if os.path.exists(P.STOCK_LIST_TXT):
        for line in open(P.STOCK_LIST_TXT, encoding="utf-8"):
            parts = line.strip().split("\t")
            if len(parts) >= 2 and len(parts[0]) == 6:
                pairs.append((parts[0], parts[1].strip()))
    if limit:
        pairs = pairs[:limit]
    n = 0
    for code, name in pairs:
        p = os.path.join(P.RAW_DIR, f"{code}_{name}.csv")
        if not os.path.exists(p):
            with open(p, "w", encoding="utf-8-sig") as f:
                f.write("date,code,open,high,low,close,preclose,volume,amount,adjustflag\n")
        n += 1
    return n


# ---------------- 板块 / 题材 (东财 datacenter) ----------------
def fetch_boards() -> int:
    base = "http://datacenter-web.eastmoney.com/api/data/v1/get"
    rows, page, pages = [], 1, 1
    while page <= pages:
        url = (f"{base}?reportName=RPT_F10_CORETHEME_BOARDTYPE"
               f"&columns=SECURITY_CODE,SECURITY_NAME_ABBR,BOARD_NAME,BOARD_CODE"
               f"&pageNumber={page}&pageSize=10000&source=WEB&client=WEB")
        data, pages = [], pages
        for _ in range(3):
            try:
                j = requests.get(url, headers=UA, timeout=30).json()
                res = j.get("result") or {}
                data = res.get("data") or []
                pages = int(res.get("pages") or 1)
                break
            except Exception:
                time.sleep(1.5)
        if not data:
            break
        rows.extend(data)
        page += 1
        time.sleep(0.3)
    df = pd.DataFrame(rows)
    if len(df) == 0:
        raise RuntimeError("板块映射为空(网络?)")
    df = df.rename(columns={"SECURITY_CODE": "code", "BOARD_NAME": "board_name",
                            "BOARD_CODE": "board_code"})
    df["code"] = df["code"].astype(str).str.zfill(6)
    os.makedirs(P.MAP_DIR, exist_ok=True)
    df[["code", "board_name", "board_code"]].drop_duplicates().to_csv(
        P.BOARD_MAP, index=False, encoding="utf-8-sig")
    return len(df)


# ---------------- 行业归属 (新浪, 需 akshare) ----------------
def fetch_sector() -> int:
    import warnings
    warnings.filterwarnings("ignore")
    import akshare as ak
    spot = ak.stock_sector_spot(indicator="新浪行业")
    rows = []
    for _, r in spot.iterrows():
        label, name = str(r["label"]), str(r["板块"])
        try:
            d = ak.stock_sector_detail(sector=label)
        except Exception:
            continue
        if d is None or len(d) == 0:
            continue
        col = "code" if "code" in d.columns else (
            "symbol" if "symbol" in d.columns else d.columns[0])
        for c in d[col].astype(str):
            cc = "".join(ch for ch in c if ch.isdigit())[-6:]
            if len(cc) == 6:
                rows.append((cc, name))
        time.sleep(0.2)
    df = pd.DataFrame(rows, columns=["code", "industry"]).drop_duplicates("code")
    os.makedirs(P.MAP_DIR, exist_ok=True)
    df.to_csv(P.SECTOR_MAP, index=False, encoding="utf-8-sig")
    return len(df)


# ---------------- 龙虎榜 (东财, 需 akshare) ----------------
def fetch_lhb(start="2019-01-01", end=None) -> int:
    import warnings
    warnings.filterwarnings("ignore")
    import akshare as ak
    end = end or pd.Timestamp.today().strftime("%Y-%m-%d")
    months = pd.date_range(start, end, freq="MS")
    parts = []
    for m in months:
        s = m.strftime("%Y-%m-%d")
        e = min((m + pd.offsets.MonthEnd(0)).strftime("%Y-%m-%d"), end)
        for _ in range(3):
            try:
                d = ak.stock_lhb_detail_em(start_date=s.replace("-", ""),
                                           end_date=e.replace("-", ""))
                if d is not None and len(d):
                    parts.append(d)
                break
            except Exception:
                time.sleep(2)
        time.sleep(0.2)
    if not parts:
        raise RuntimeError("龙虎榜为空(网络?)")
    df = pd.concat(parts, ignore_index=True)
    ren = {"代码": "code", "上榜日": "date", "龙虎榜净买额": "net_buy",
           "上榜原因": "reason", "解读": "explain", "换手率": "turnover",
           "龙虎榜买入额": "buy", "龙虎榜卖出额": "sell", "涨跌幅": "pct"}
    keep = {k: v for k, v in ren.items() if k in df.columns}
    df = df[list(keep)].rename(columns=keep)
    df["code"] = df["code"].astype(str).str.zfill(6)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"])
    agg = {"net_buy": "sum"}
    for c in ("buy", "sell", "turnover", "pct"):
        if c in df.columns:
            agg[c] = "first"
    for c in ("reason", "explain"):
        if c in df.columns:
            agg[c] = lambda s: " | ".join(sorted(set(map(str, s)))[:3])
    out = df.groupby(["code", "date"], as_index=False).agg(agg)
    os.makedirs(P.MAP_DIR, exist_ok=True)
    out.to_parquet(P.LHB_PARQUET, index=False)
    return len(out)

