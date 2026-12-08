"""
网页版选股复盘 — Flask 后端

  GET /                                   首页 (策略选择 + 月度网格 + K线弹窗)
  GET /api/strategies                     两个策略的元信息与整体命中统计
  GET /api/months?strategy=               有信号的月份列表
  GET /api/days?strategy=&month=YYYY-MM   该月每个交易日的信号股
  GET /api/kline?code=&date=&strategy=    个股历史日K + 该信号日指标

启动: python3 web/app.py --host 0.0.0.0 --port 8848
"""

import os
import sys
import math
import argparse
import numpy as np
import pandas as pd
from flask import Flask, jsonify, request, send_from_directory
from flask.json.provider import DefaultJSONProvider

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.rules import STRATEGIES
from core import paths as P

BASE = P.ROOT
DATA = P.SIGNAL_DIR
STATIC = P.STATIC_DIR
ENRICHED = P.ENRICHED_DIR


def strategy_blast_data():
    return P.MAP_DIR



def _clean(o):
    """把 NaN / inf / numpy 标量 递归转成 JSON 安全值 (NaN -> None)"""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, float):
        return None if (math.isnan(o) or math.isinf(o)) else o
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):
        try:
            v = o.item()
        except Exception:
            return o
        if isinstance(v, float):
            return None if (math.isnan(v) or math.isinf(v)) else v
        return v
    return o


class SafeJSONProvider(DefaultJSONProvider):
    """默认 provider 会输出 NaN (非法 JSON), 这里统一清洗"""
    def dumps(self, obj, **kwargs):
        return super().dumps(_clean(obj), **kwargs)


app = Flask(__name__, static_folder=STATIC, static_url_path="/static")
app.json = SafeJSONProvider(app)

def _n(v):
    """单个数值 -> JSON 安全"""
    if v is None:
        return None
    try:
        f = float(v)
    except Exception:
        return None
    return None if (math.isnan(f) or math.isinf(f)) else f



_SIG = {}
_MONTHS = {}
PER_DAY_LIMIT = 30


def load_signals():
    for key in STRATEGIES:
        p = os.path.join(DATA, f"signals_{key}.parquet")
        if not os.path.exists(p):
            print(f"[WARN] 缺少 {p}, 请先运行: python3 scripts/bootstrap.py (或 scripts/update.py --stages signals)")
            continue
        d = pd.read_parquet(p)
        d["date"] = pd.to_datetime(d["date"])
        d["ym"] = d["date"].dt.strftime("%Y-%m")
        _SIG[key] = d
        g = d.groupby("ym").agg(ndays=("date", "nunique"), nsig=("code", "size"))
        _MONTHS[key] = [{"ym": i, "days": int(r["ndays"]), "signals": int(r["nsig"])}
                        for i, r in g.sort_index(ascending=False).iterrows()]
        print(f"  载入 {key}: {len(d):,} 条 / {d['date'].nunique()} 个交易日")


def strategy_meta():
    out = []
    for key, cfg in STRATEGIES.items():
        d = _SIG.get(key)
        item = dict(key=key, label=cfg["label"], desc=cfg["desc"])
        if d is not None and len(d):
            item.update(
                signals=int(len(d)), days=int(d["date"].nunique()),
                start=str(d["date"].min().date()), end=str(d["date"].max().date()),
                ge3=float((d["lu_next15"] >= 3).mean() * 100),
                ge2=float((d["lu_next15"] >= 2).mean() * 100),
                avg_ret=float(d["fwd_max_ret"].mean()),
                med_ret=float(d["fwd_max_ret"].median()),
                types={k: int(v) for k, v in d["subtype"].value_counts().items()},
            )
        out.append(item)
    return out


@app.route("/")
def index():
    return send_from_directory(STATIC, "index.html")


@app.route("/api/strategies")
def api_strategies():
    return jsonify(strategy_meta())


@app.route("/api/strategy_detail")
def api_strategy_detail():
    """策略详情: 条件明细 + 子类型 + 统计 + 逐年表现"""
    key = request.args.get("strategy", "2buy")
    from core.rules import STRATEGY_META
    from core.params import LOWPOS
    meta = dict(STRATEGY_META.get(key, {}))
    meta["lowpos"] = LOWPOS

    d = _SIG.get(key)
    if d is not None and len(d):
        d = d.copy()
        d["year"] = d["date"].dt.year
        yearly = []
        for y, g in d.groupby("year"):
            n = len(g)
            ge3 = int((g["lu_next15"] >= 3).sum())
            yearly.append(dict(
                year=int(y), signals=n, ge2=int((g["lu_next15"] >= 2).sum()),
                ge3=ge3, ge5=int((g["lu_next15"] >= 5).sum()),
                hit_rate=round(ge3 / n * 100, 1) if n else 0.0,
                avg_ret=round(float(g["fwd_max_ret"].mean()), 1),
                win20=int((g["fwd_max_ret"] >= 20).sum()),
            ))
        meta["yearly"] = yearly
        meta["stats"] = dict(
            signals=int(len(d)), days=int(d["date"].nunique()),
            start=str(d["date"].min().date()), end=str(d["date"].max().date()),
            ge2=round(float((d["lu_next15"] >= 2).mean() * 100), 1),
            ge3=round(float((d["lu_next15"] >= 3).mean() * 100), 1),
            ge5=round(float((d["lu_next15"] >= 5).mean() * 100), 1),
            avg_ret=round(float(d["fwd_max_ret"].mean()), 1),
            med_ret=round(float(d["fwd_max_ret"].median()), 1),
            win20=round(float((d["fwd_max_ret"] >= 20).mean() * 100), 1),
        )
        meta["type_count"] = {k: int(v) for k, v in d["subtype"].value_counts().items()}
    return jsonify(meta)



@app.route("/api/months")
def api_months():
    return jsonify(_MONTHS.get(request.args.get("strategy", "2buy"), []))


@app.route("/api/health")
def health():
    return jsonify(ok=True, strategies=list(_SIG.keys()))


# ==================== 数据更新 (手动按钮 / 每日自动) ====================
import threading as _threading
from datetime import datetime as _dt

UPDATE_HOUR = int(os.environ.get("UPDATE_HOUR", "15"))
UPDATE_MINUTE = int(os.environ.get("UPDATE_MINUTE", "40"))
AUTO_ENABLED = os.environ.get("AUTO_UPDATE", "1") not in ("0", "false", "False")
_UPDATE_LOCK = _threading.Lock()
_UPDATE_THREAD = None
_last_auto_day = None


def _reload_signals_after_update():
    """更新完成后热加载新信号表, 页面立刻能看到"""
    try:
        load_signals()
    except Exception as e:
        print(f"[update] 重载信号表失败: {e}")


def _run_update(stages=None, lookback=None, workers=8, source="manual"):
    global _UPDATE_THREAD
    if not _UPDATE_LOCK.acquire(blocking=False):
        return False
    try:
        from core import update as updater
        updater._write_status(trigger=source)
        updater.run(stages=stages, lookback=lookback or updater.DEFAULT_LOOKBACK,
                    workers=workers)
        _reload_signals_after_update()
    except Exception as e:
        print(f"[update] 失败: {e}")
    finally:
        _UPDATE_LOCK.release()
        _UPDATE_THREAD = None
    return True


def _start_update_thread(**kw):
    global _UPDATE_THREAD
    if _UPDATE_THREAD and _UPDATE_THREAD.is_alive():
        return False
    _UPDATE_THREAD = _threading.Thread(target=_run_update, kwargs=kw, daemon=True)
    _UPDATE_THREAD.start()
    return True


@app.route("/api/update", methods=["POST", "GET"])
def api_update():
    """手动触发数据更新 (异步)。可传 ?stages=raw,enrich,candidates,signals,xlsx"""
    stages_raw = request.args.get("stages", "")
    stages = [s.strip() for s in stages_raw.split(",") if s.strip()] or None
    lookback = request.args.get("lookback", type=int)
    ok = _start_update_thread(stages=stages, lookback=lookback, source="manual")
    return jsonify(started=ok, message="已开始更新" if ok else "已有更新任务在运行"), \
        (202 if ok else 409)


@app.route("/api/update/status")
def api_update_status():
    from core import update as updater
    st = updater.read_status()
    running = bool(_UPDATE_THREAD and _UPDATE_THREAD.is_alive())
    st["running"] = running
    st["auto"] = {"enabled": AUTO_ENABLED,
                  "time": f"{UPDATE_HOUR:02d}:{UPDATE_MINUTE:02d}",
                  "last_auto_day": _last_auto_day}
    st["xlsx"] = {"exists": os.path.exists(P.XLSX_PATH),
                  "updated_at": _dt.fromtimestamp(
                      os.path.getmtime(P.XLSX_PATH)
                  ).strftime("%Y-%m-%d %H:%M:%S")
                  if os.path.exists(P.XLSX_PATH) else None}
    # 已经跑了多久(秒) —— 方便判断"是不是卡住了"
    try:
        t0 = _dt.strptime(st.get("started", ""), "%Y-%m-%d %H:%M:%S")
        st["elapsed"] = int((_dt.now() - t0).total_seconds())
    except Exception:
        st["elapsed"] = None
    return jsonify(st)


@app.route("/api/download/xlsx")
def api_download_xlsx():
    p = P.XLSX_PATH
    if not os.path.exists(p):
        return jsonify(error="还没有生成, 请先点『更新数据』"), 404
    from flask import send_file
    return send_file(p, as_attachment=True, download_name="recent_week.xlsx")



def start_scheduler():
    """每天 UPDATE_HOUR:UPDATE_MINUTE 自动更新一次 (周末跳过)"""
    global _last_auto_day

    if not AUTO_ENABLED:
        print("每日自动更新已关闭 (AUTO_UPDATE=0)")
        return

    def loop():
        global _last_auto_day
        while True:
            try:
                now = _dt.now()
                today = now.strftime("%Y-%m-%d")
                if (AUTO_ENABLED and now.weekday() < 5
                        and now.hour == UPDATE_HOUR and now.minute >= UPDATE_MINUTE
                        and _last_auto_day != today
                        and not (_UPDATE_THREAD and _UPDATE_THREAD.is_alive())):
                    _last_auto_day = today
                    print(f"[auto] {now:%H:%M} 触发每日自动更新")
                    _start_update_thread(source="auto")
            except Exception as e:
                print(f"[auto] 调度异常: {e}")
            _threading.Event().wait(60)

    t = _threading.Thread(target=loop, daemon=True, name="auto-update")
    t.start()
    print(f"每日自动更新已启用: 工作日 {UPDATE_HOUR:02d}:{UPDATE_MINUTE:02d} "
          f"(可用 --no-scheduler 或 AUTO_UPDATE=0 关闭)")



@app.route("/api/latest")
def api_latest():
    """最近一个交易日 · 三大策略各自最推荐的几只 (给首页大卡片用)"""
    out = []
    for key, cfg in STRATEGIES.items():
        d = _SIG.get(key)
        if d is None or len(d) == 0:
            continue
        last = d["date"].max()
        g = d[d["date"] == last].sort_values(["win_rate", "score"], ascending=False)
        picks = []
        for _, r in g.head(3).iterrows():
            picks.append(dict(
                code=str(r["code"]), name=str(r["name"]),
                subtype=str(r["subtype"]), win=_n(r.get("win_rate")),
                pos120=_n(r.get("pos120")), industry=str(r.get("industry", "") or ""),
                v=[_n(r[c]) for c in ("v1", "v2", "v3", "v4", "v5")],
                lu15=None if pd.isna(r.get("lu_next15")) else int(r["lu_next15"]),
                lu20=None if pd.isna(r.get("lu_next20")) else int(r["lu_next20"]),
                ret=_n(r.get("fwd_max_ret")),
                fcap=_n(r.get("float_cap")), price=_n(r.get("price")),
            ))
        out.append(dict(key=key, label=cfg["label"], desc=cfg["desc"],
                        date=str(pd.Timestamp(last).date()),
                        weekday="一二三四五六日"[pd.Timestamp(last).weekday()],
                        count=int(len(g)), picks=picks))
    return jsonify(out)



@app.route("/api/days")
def api_days():
    key = request.args.get("strategy", "2buy")
    ym = request.args.get("month", "")
    yms = request.args.get("months", "")          # 逗号分隔, 支持多个月连续视图
    limit = int(request.args.get("limit", PER_DAY_LIMIT))
    d = _SIG.get(key)
    if d is None:
        return jsonify([])
    if yms:
        keep = [x for x in yms.split(",") if x]
        sub = d[d["ym"].isin(keep)]
    elif ym:
        sub = d[d["ym"] == ym]
    else:
        sub = d
    out = []
    for date, g in sub.groupby("date", sort=False):
        g = g.sort_values(["win_rate", "score"], ascending=False)
        stocks = []
        for _, r in g.head(limit).iterrows():
            stocks.append({
                "code": str(r["code"]),
                "name": str(r["name"]),
                "score": float(r["score"]),
                "win": _n(r.get("win_rate")),
                "subtype": str(r["subtype"]),

                "auction_low": int(r["badge_auction_low"]) if "badge_auction_low" in g else 0,
                "lu15": None if pd.isna(r["lu_next15"]) else int(r["lu_next15"]),
                "lu20": None if ("lu_next20" not in r or pd.isna(r.get("lu_next20")))
                        else int(r["lu_next20"]),
                "lu30": None if pd.isna(r["lu_next30"]) else int(r["lu_next30"]),

                "ret": None if pd.isna(r["fwd_max_ret"]) else round(float(r["fwd_max_ret"]), 1),
                "pos120": None if pd.isna(r.get("pos120")) else round(float(r["pos120"]), 0),
                "gain15": None if pd.isna(r.get("gain15")) else round(float(r["gain15"]), 0),
                "dd15": None if pd.isna(r.get("dd15")) else round(float(r["dd15"]), 0),
                "fcap": None if pd.isna(r.get("float_cap")) else round(float(r["float_cap"]), 0),
                "industry": str(r.get("industry", "") or ""),
                "v": [None if pd.isna(r[c]) else round(float(r[c]), 2)
                      for c in ("v1", "v2", "v3", "v4", "v5")],
            })

        ts = pd.Timestamp(date)
        out.append({
            "date": str(ts.date()),
            "weekday": "一二三四五六日"[ts.weekday()],
            "count": int(len(g)),
            "shown": len(stocks),
            "stocks": stocks,
        })
    out.sort(key=lambda x: x["date"], reverse=True)
    return jsonify(out)


@app.route("/api/kline")
def api_kline():
    """个股K线（支持分段懒加载，适配 1Mbps 小带宽）

    参数:
      code/date/strategy   同前
      before=<date>        取该日之前的 limit 根（更早数据）
      after=<date>         取该日之后的 limit 根（更晚数据）
      all=1                全历史
      不传 before/after/all  → 以 date 为中心 ±days 天（默认 110 天 ≈ 半年）
      limit                分段大小(默认 200)
    """
    code = request.args.get("code", "").zfill(6)
    date = request.args.get("date", "")
    key = request.args.get("strategy", "2buy")
    before = request.args.get("before") or ""
    after = request.args.get("after") or ""
    want_all = request.args.get("all") == "1"

    def _int(name, dflt):
        try:
            return int(request.args.get(name, "") or dflt)
        except ValueError:
            return dflt

    limit = _int("limit", 200)
    half_days = _int("days", 110)

    p = os.path.join(ENRICHED, f"{code}.parquet")
    if not os.path.exists(p):
        return jsonify(error=f"没有 {code} 的本地数据"), 404
    df = pd.read_parquet(p).sort_values("date").reset_index(drop=True)
    # 去掉停牌/脏数据行 (OHLC 为 NaN 或 <=0), 否则前端蜡烛图会出现 NaN
    for c in ("open", "high", "low", "close"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[(df["open"] > 0) & (df["high"] > 0) & (df["low"] > 0) & (df["close"] > 0)]
    df = df.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
    # 停牌日 (成交量 0 / 空) 也去掉, 否则蜡烛与量柱会出现 null
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
    df = df[df["volume"].fillna(0) > 0].reset_index(drop=True)

    if not len(df):
        return jsonify(error=f"{code} 无有效K线数据"), 404
    name = str(df["name"].iloc[-1])
    total = len(df)
    close = df["close"].astype(float)

    # ---------- 窗口选择 ----------
    # 注意: 这里不能 reset_index, 后面要用「原始位置」判断前后是否还有数据
    if before:
        sel = df[df["date"] < pd.Timestamp(before)].tail(limit)
    elif after:
        sel = df[df["date"] > pd.Timestamp(after)].head(limit)
    elif want_all:
        sel = df
    elif date:
        d0 = pd.Timestamp(date)
        half = pd.Timedelta(days=half_days)
        sel = df[(df["date"] >= d0 - half) & (df["date"] <= d0 + half)]
    else:
        sel = df.tail(limit)

    if not len(sel):
        return jsonify(error=f"{code} 该区间无数据"), 404

    # 均线按「全历史」算, 再截取窗口 → 窗口首根也有正确的 MA
    def ma(n):
        full = close.rolling(n, min_periods=n).mean()
        return [_n(full.iloc[i]) for i in sel.index]

    rows = []
    for _, r in sel.iterrows():
        rows.append([
            r["date"].strftime("%Y-%m-%d"),
            round(float(r["open"]), 2), round(float(r["close"]), 2),
            round(float(r["low"]), 2), round(float(r["high"]), 2),
            _n(r["volume"]),
            _n(r["turnover"]),
            int(bool(r["close_up"])),
            int(bool(r["zhaban_up"])),
            _n(r.get("float_cap_yi")),          # 当日的流通市值(亿), 随价格变化
        ])
    # 该股所属行业 / 板块题材 (当前口径)
    industry, boards = "", ""
    try:
        sm = pd.read_csv(os.path.join(strategy_blast_data(), "sector_map.csv"),
                         dtype={"code": str})
        hit = sm[sm["code"].str.zfill(6) == code]
        if len(hit):
            industry = str(hit["industry"].iloc[0])
        bm = pd.read_csv(os.path.join(strategy_blast_data(), "board_map.csv"),
                         dtype={"code": str})
        hb = bm[bm["code"].str.zfill(6) == code]
        if len(hb):
            boards = "|".join(list(dict.fromkeys(sorted(hb["board_name"])))[:8])
    except Exception:
        pass

    sig = {}
    if key in _SIG and date:
        d = _SIG[key]
        hit = d[(d["code"] == code) & (d["date"] == pd.Timestamp(date))]
        if len(hit):
            r = hit.iloc[0]
            for k in ("v1", "v2", "v3", "v4", "v5", "float_cap", "price",
                      "lu_next15", "lu_next30", "fwd_max_ret", "score",
                      "gain15", "dd15", "pos120"):
                if k in hit.columns:
                    sig[k] = _n(r[k])
            sig["subtype"] = str(r["subtype"]) if "subtype" in hit.columns else ""
            sig["date"] = date

    # ---------- 分段加载用的元信息 ----------
    i0, i1 = int(sel.index[0]), int(sel.index[-1])
    meta = {
        "total": total,
        "count": len(sel),
        "full_first": df["date"].iloc[0].strftime("%Y-%m-%d"),
        "full_last": df["date"].iloc[-1].strftime("%Y-%m-%d"),
        "first": rows[0][0], "last": rows[-1][0],
        "has_prev": i0 > 0,
        "has_next": i1 < total - 1,
        "prev_end": df["date"].iloc[i0 - 1].strftime("%Y-%m-%d") if i0 > 0 else None,
        "next_start": df["date"].iloc[i1 + 1].strftime("%Y-%m-%d") if i1 < total - 1 else None,
    }

    return jsonify(code=code, name=name, dates=[r[0] for r in rows], rows=rows,
                   ma5=ma(5), ma10=ma(10), ma20=ma(20), ma60=ma(60), signal=sig,
                   industry=industry, boards=boards, meta=meta)



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8848)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--no-scheduler", action="store_true", help="关闭每日自动更新线程")
    args = ap.parse_args()
    if not _SIG:
        load_signals()
    if not args.no_scheduler:
        start_scheduler()
    print(f"服务启动: http://{args.host}:{args.port}/")
    app.run(host=args.host, port=args.port, debug=args.debug, threaded=True)


# 模块导入时即载入信号表
# gunicorn -w 1 "api.server:app" 只 import 不执行 main(), 不在这里载入的话所有接口都是空的
load_signals()


if __name__ == "__main__":
    main()


