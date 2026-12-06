"""
核心更新流水线 —— 所有数据操作都在这里（不含任何 Flask 代码）

阶段:
  bootstrap  首次初始化: 股票列表 → 全量原始行情 → 市值快照 → 股本/enrich
             → 板块/行业/龙虎榜映射 → 共振 → 候选池 → 信号 → xlsx
  raw        增量补最原始日线 CSV
  enrich     补流通股本 → 换手率/涨跌停/逐日流通市值
  maps       更新板块/行业/龙虎榜映射
  resonance  板块/行业共振日序列
  candidates 只重算最近 N 个交易日的候选池并合并
  signals    重算三大策略信号表
  xlsx       导出最近一周「原始 + 加工 + 信号」

用法:
  from core import update
  update.run(stages=["raw", "enrich", "candidates", "signals", "xlsx"])
  update.run(stages=["bootstrap"], workers=8)
"""

import os
import glob
import json
import socket
import threading
import time
from datetime import datetime, timedelta

import pandas as pd

from core import paths as P
from core import params as CFG

ALL_STAGES = ["raw", "enrich", "maps", "resonance", "candidates", "signals", "xlsx"]
UPDATE_STAGES = ["raw", "enrich", "candidates", "signals", "xlsx"]
DEFAULT_LOOKBACK = CFG.UPDATE_LOOKBACK
HOST = socket.gethostname()
STALE_HOURS = int(os.environ.get("UPDATE_STALE_HOURS", "6"))
# raw 阶段每次行情请求后的间隔(秒)。8 并发无间隔打全市场会被新浪/东财限流。
RAW_SLEEP = float(os.environ.get("RAW_SLEEP", "0.15"))



# ---------------- 状态 ----------------
def _write_status(**kw):
    try:
        old = {}
        if os.path.exists(P.STATUS_PATH):
            with open(P.STATUS_PATH, encoding="utf-8") as f:
                old = json.load(f)
        old.update(kw)
        old["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        os.makedirs(os.path.dirname(P.STATUS_PATH), exist_ok=True)
        with open(P.STATUS_PATH, "w", encoding="utf-8") as f:
            json.dump(old, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def read_status():
    if not os.path.exists(P.STATUS_PATH):
        return {"state": "idle"}
    try:
        with open(P.STATUS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"state": "unknown"}


def _log(msg):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    st = read_status()
    logs = st.get("log", [])
    logs.append(line)
    _write_status(log=logs[-500:], message=msg)


def _last_date(path):
    """文件里最后一个有效交易日期 (跳过表头/空行; 只有表头时返回 None)"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size == 0:
                return None
            f.seek(-min(8192, size), os.SEEK_END)
            tail = f.read(min(8192, size)).decode("utf-8-sig", errors="ignore")
            lines = [x for x in tail.strip().split("\n")
                     if x and not x.startswith("date,")]
            if not lines:
                return None
            last = lines[-1].split(",")[0].strip()
            # 必须是 YYYY-MM-DD，否则视为脏数据
            if len(last) == 10 and last[4] == "-" and last[7] == "-":
                return last
            return None
    except Exception:
        return None



def _ncols(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return len(f.readline().strip().split(","))
    except Exception:
        return 9


# ---------------- 阶段 1: 原始日线 ----------------
def _last_weekday(d=None):
    """最近的工作日(周一~周五, 含当天)

    周末/节假日跑更新时用它当「增量目标日期」: 数据本来就只到最近的交易日,
    若拿 today 当目标, 每只股票都会发一次注定拿不到新数据的请求
    (5223 只 → 直接被新浪/东财限流, 日志里一片「所有数据源均失败」)。
    """
    d = d or datetime.now().date()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def stage_raw(workers=8, limit=0, sleep=None):
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from core.fetchers.multi_fetcher import StockDataFetcher
    from core.fetchers.stock_converter import to_target_format, convert_code

    if sleep is None:
        sleep = RAW_SLEEP

    files = sorted(glob.glob(os.path.join(P.RAW_DIR, "*.csv")))
    if limit:
        files = files[:limit]
    today = datetime.now().strftime("%Y-%m-%d")
    target = _last_weekday().strftime("%Y-%m-%d")
    if target != today:
        _log(f"[raw] 今天 {today} 非交易日 → 增量目标用 {target}（不会空打全市场）")
    _log(f"[raw] 原始日线: {len(files)} 只, 目标日期 {target}"
         + (f", 请求间隔 {sleep}s" if sleep else ", 无间隔"))

    stats = {"updated": 0, "skipped": 0, "failed": 0}
    done = 0
    lock = threading.Lock()
    errs = {}

    def one(path):
        nonlocal done
        code = os.path.basename(path).split("_")[0]
        try:
            ld = _last_date(path)
            if ld and ld >= target:
                return "skipped"
            start = (datetime.strptime(ld, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d") \
                if ld else "2001-01-01"
            if sleep:
                time.sleep(sleep)
            bars = StockDataFetcher().fetch(convert_code(code), start, target)
            if not bars:
                errs["空数据(数据源限流/代码无数据)"] = errs.get("空数据(数据源限流/代码无数据)", 0) + 1
                return "failed"
            df = to_target_format(bars)
            if _ncols(path) == 9:
                df = df.iloc[:, :-1]
            df.to_csv(path, mode="a", index=False, header=False, encoding="utf-8-sig")
            return "updated"
        except Exception as ex:
            k = f"{type(ex).__name__}: {str(ex)[:60]}"
            errs[k] = errs.get(k, 0) + 1
            return "failed"
        finally:
            with lock:
                done += 1
                if done % 300 == 0:
                    _write_status(progress=round(done / len(files) * 100, 1))
                    _log(f"[raw] {done}/{len(files)}")

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, f) for f in files]
        for fu in as_completed(futs):
            try:
                stats[fu.result()] += 1
            except Exception:
                stats["failed"] += 1
    if errs:
        top = sorted(errs.items(), key=lambda x: -x[1])[:3]
        _log("[raw] 失败原因 Top3: " + " | ".join(f"{k}×{v}" for k, v in top))
    _log(f"[raw] 完成: 更新 {stats['updated']} / 已最新 {stats['skipped']} / 失败 {stats['failed']}")
    if stats["updated"] + stats["skipped"] == 0:
        raise RuntimeError(
            f"[raw] 一只都没成功({stats['failed']} 只失败)。请检查: "
            f"① 能否访问行情源(新浪/腾讯/东财) ② data/raw/stock_list.txt 是否存在 "
            f"③ 失败原因见上面的 Top3")
    return stats



# ---------------- 阶段 2: 换手率/涨跌停 enrich ----------------
def stage_enrich(force=False, limit=0):
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from core.fetchers.shares import task_one, enriched_cache_path

    files = sorted(glob.glob(os.path.join(P.RAW_DIR, "*.csv")))
    todo = []
    for f in files:
        code = os.path.basename(f).split("_")[0]
        out = enriched_cache_path(code)
        if force or not os.path.exists(out) or os.path.getmtime(f) > os.path.getmtime(out):
            todo.append(f)
    if limit:
        todo = todo[:limit]
    _log(f"[enrich] 需更新 {len(todo)} 只 (共 {len(files)})")
    if not todo:
        return {"ok": 0, "fail": 0}
    stats = {"ok": 0, "skip": 0, "fail": 0}
    done = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(task_one, f, force): f for f in todo}
        for fu in as_completed(futs):
            done += 1
            try:
                stats[fu.result()] += 1
            except Exception:
                stats["fail"] += 1
            if done % 200 == 0:
                _write_status(progress=round(done / len(todo) * 100, 1))
                _log(f"[enrich] {done}/{len(todo)}")
    _log(f"[enrich] 完成: 更新 {stats['ok']} / 失败 {stats['fail']}")
    if stats["ok"] == 0 and stats["fail"] > 0:
        raise RuntimeError(
            f"[enrich] {stats['fail']} 只全部失败。常见原因: "
            f"① 新浪流通股本接口不通(https://stock.finance.sina.com.cn) "
            f"② data/raw/market_cap.csv 缺失(兜底用它) ③ 原始CSV里没有数据(先跑 raw)")
    return stats



# ---------------- 阶段 3: 映射 (板块/行业/龙虎榜) ----------------
def stage_maps(skip_lhb=False):
    from core.fetchers.maps import fetch_boards, fetch_sector, fetch_lhb
    out = {}
    for name, fn in [("boards", fetch_boards), ("sector", fetch_sector)]:
        try:
            out[name] = fn()
        except Exception as e:
            _log(f"[maps] {name} 失败(可忽略, 用已有文件): {e}")
    if not skip_lhb:
        try:
            out["lhb"] = fetch_lhb()
        except Exception as e:
            _log(f"[maps] lhb 失败(可忽略): {e}")
    _log(f"[maps] 完成: {out}")
    return out


# ---------------- 阶段 4: 共振 ----------------
def stage_resonance():
    import glob as _g
    n = len(_g.glob(os.path.join(P.ENRICHED_DIR, "*.parquet")))
    if n == 0:
        msg = ("[resonance] 跳过: data/enriched 里没有数据。"
               "请先成功跑完 raw + enrich (看上面 raw/enrich 的失败原因)")
        _log(msg)
        return {"skipped": True, "reason": msg}
    from core.resonance import build as build_resonance
    _log(f"[resonance] 重建板块/行业共振 (基于 {n} 只, 分批流式) ...")
    build_resonance(batch=int(os.environ.get("RESONANCE_BATCH", "400")))
    _log("[resonance] 完成")
    return True



# ---------------- 阶段 5: 候选池 (增量) ----------------
def _scan_one(path):
    """模块级函数 (multiprocessing 需要可 pickle)"""
    try:
        from core import candidates as bc
        from core import support as bs
    except Exception:
        return None, None, None
    try:
        r2, rs = bc.scan_stock(path)
        su = None
        try:
            su = bs.scan(path)
        except Exception:
            su = None
        return r2, rs, su
    except Exception:
        return None, None, None


def stage_candidates(lookback=DEFAULT_LOOKBACK, workers=16, full=False, limit=0):
    from multiprocessing import Pool
    from core import candidates as bc
    from core import support as bs
    from core.context import add_context

    files = sorted(glob.glob(os.path.join(P.ENRICHED_DIR, "*.parquet")))
    if not files:
        raise RuntimeError("[candidates] data/enriched 为空, 请先成功跑完 raw + enrich")
    if limit:
        files = files[:limit]
    _log(f"[candidates] {'全量' if full else f'最近约 {lookback} 个交易日'} / 股票 {len(files)} 只")

    last_dates = []
    for f in files[::40][:80]:
        try:
            d = pd.read_parquet(f, columns=["date"])
            if len(d):
                last_dates.append(pd.to_datetime(d["date"].max()))
        except Exception:
            continue
    last_day = max(last_dates) if last_dates else pd.Timestamp.today()
    floor = pd.Timestamp("1990-01-01") if full else \
        (last_day - pd.Timedelta(days=int(lookback * 1.6))).normalize()
    _log(f"[candidates] 最新交易日 {last_day.date()} → 起点 {floor.date()}")

    rows2, rows_s, rows_u = [], [], []
    done = 0
    with Pool(min(workers, os.cpu_count())) as pool:
        for r2, rs, su in pool.imap_unordered(_scan_one, files, chunksize=20):
            done += 1
            if r2:
                rows2.extend(r2)
            if rs:
                rows_s.extend(rs)
            if su:
                rows_u.extend(su)
            if done % 500 == 0:
                _write_status(progress=round(done / len(files) * 100, 1))
                _log(f"[candidates] 扫描 {done}/{len(files)}")

    def merge(cand_path, new, date_col):
        if new is None or len(new) == 0:
            return 0
        new = new.copy()
        new[date_col] = pd.to_datetime(new[date_col])
        new = new[new[date_col] >= floor]
        if len(new) == 0:
            return 0
        if os.path.exists(cand_path) and not full:
            old = pd.read_parquet(cand_path)
            old[date_col] = pd.to_datetime(old[date_col])
            old = old[old[date_col] < floor]
            for c in new.columns:
                if c not in old.columns:
                    old[c] = None
            for c in old.columns:
                if c not in new.columns:
                    new[c] = None
            merged = pd.concat([old, new[old.columns]], ignore_index=True)
        else:
            merged = new
        merged = merged.sort_values([date_col, "code"]).reset_index(drop=True)
        os.makedirs(os.path.dirname(cand_path), exist_ok=True)
        merged.to_parquet(cand_path, index=False)
        return len(new)

    n2 = merge(P.CAND_2BUY, pd.DataFrame(rows2, columns=bc.COL2) if rows2 else None, "fri_date")
    ns = merge(P.CAND_SIDEWAYS, pd.DataFrame(rows_s, columns=bc.COLS) if rows_s else None, "date")
    nu = 0
    if rows_u:
        newu = pd.DataFrame(rows_u, columns=bs.COLS)
        newu["date"] = pd.to_datetime(newu["date"])
        newu = newu[newu["date"] >= floor]
        if len(newu):
            try:
                newu = add_context(newu, "date")
            except Exception as ex:
                _log(f"[candidates] 上下文特征失败(可忽略): {ex}")
            nu = merge(P.CAND_SUPPORT, newu, "date")
    _log(f"[candidates] 完成: 2buy +{n2} / 横盘 +{ns} / 支撑 +{nu} (>= {floor.date()})")
    return {"2buy": n2, "sideways": ns, "support": nu}


# ---------------- 阶段 6: 信号表 ----------------
def stage_signals():
    import importlib
    from core import signals as sg
    importlib.reload(sg)
    _log("[signals] 重算三大策略信号表 ...")
    sg.main()
    _log("[signals] 完成")
    return True


# ---------------- 阶段 7: 近一周 xlsx ----------------
def stage_xlsx(days=None):
    from core.export import export_recent_week
    _log(f"[xlsx] 导出最近一周数据 ...")
    r = export_recent_week(days or CFG.XLSX_DAYS)
    _log(f"[xlsx] 完成: 原始 {r['raw']} 行 / 加工 {r['enriched']} 行 / 信号 {r['signals']} 行")
    return r


# ---------------- 首次初始化 ----------------
def stage_bootstrap(workers=8, skip_lhb=False, limit=0, raw_sleep=None):
    """首次初始化: 从零把数据拉下来并跑通全流程"""
    from core.fetchers.maps import fetch_stock_list, fetch_market_cap, seed_raw_files
    P.ensure_dirs()
    _log("[bootstrap] 1/8 股票列表")
    n = fetch_stock_list()
    _log(f"[bootstrap] 股票列表 {n} 只")
    _log("[bootstrap] 2/8 市值/股本快照")
    fetch_market_cap()
    _log("[bootstrap] 3/8 初始化原始日线文件")
    seed_raw_files(limit=limit)
    _log("[bootstrap] 4/8 拉全量历史行情 (耗时较长)")
    stage_raw(workers=workers, limit=limit, sleep=raw_sleep)
    _log("[bootstrap] 5/8 流通股本 + 换手率/涨跌停")
    stage_enrich(limit=limit)
    _log("[bootstrap] 6/8 板块 / 行业 / 龙虎榜映射")
    stage_maps(skip_lhb=skip_lhb)
    _log("[bootstrap] 7/8 板块/行业共振 + 候选池(全量)")
    stage_resonance()
    stage_candidates(full=True, workers=min(16, workers * 2))
    _log("[bootstrap] 8/8 信号表 + xlsx")
    stage_signals()
    stage_xlsx()
    _log("[bootstrap] 全部完成")
    return {"ok": True}


# ---------------- 串联执行 ----------------
def _stage_call(s, workers=8, lookback=DEFAULT_LOOKBACK, full=False, limit=0, raw_sleep=None):
    if s == "raw":
        return stage_raw(workers=workers, limit=limit, sleep=raw_sleep)
    if s == "enrich":
        return stage_enrich(limit=limit)
    if s == "maps":
        return stage_maps()
    if s == "resonance":
        return stage_resonance()
    if s == "candidates":
        return stage_candidates(lookback=lookback, full=full, limit=limit)
    if s == "signals":
        return stage_signals()
    if s == "xlsx":
        return stage_xlsx()
    return None


def _pid_alive(pid) -> bool:
    """进程是否还活着（僵尸状态识别）"""
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True      # 进程存在但没有权限探测
    except OSError:
        return False


def _status_is_live(st=None, stale_hours=None) -> bool:
    """当前 status 是否代表「真的有一个任务在跑」

    以下都算僵尸状态（可安全接管）:
      - state 不是 running
      - 没有 pid / pid 已不存在（被 kill、Ctrl-C、OOM）
      - 来自别的机器（从老机器拷过来的 data/）
      - 开始时间超过 stale_hours（默认 6 小时）
    """
    st = st or read_status()
    if st.get("state") != "running":
        return False
    pid = st.get("pid")
    if not pid or int(pid) == os.getpid():
        return False
    if st.get("host") and st.get("host") != HOST:
        return False
    if not _pid_alive(pid):
        return False
    stale_hours = stale_hours or STALE_HOURS
    try:
        started = datetime.strptime(st.get("started", ""), "%Y-%m-%d %H:%M:%S")
        if (datetime.now() - started).total_seconds() > stale_hours * 3600:
            return False
    except Exception:
        pass
    return True


def reset_status(reason="手动重置"):
    """清掉状态（把僵尸的 running 状态解除）"""
    try:
        if os.path.exists(P.STATUS_PATH):
            os.remove(P.STATUS_PATH)
    except Exception:
        pass
    _write_status(state="idle", pid=None, progress=0, stage=None,
                  message=reason, result=None, error=None)
    _log(f"状态已重置: {reason}")


def run(stages=None, lookback=DEFAULT_LOOKBACK, workers=8, full=False, limit=0,
        force=False, raw_sleep=None):
    stages = [s for s in (stages or UPDATE_STAGES) if s in ALL_STAGES or s == "bootstrap"]
    st = read_status()
    if _status_is_live(st):
        if not force:
            _log(f"已有更新任务在跑(pid={st.get('pid')}), 跳过本次;  "
                 f"确认对方已死可加 --force 或运行 reset_status()")
            return {"skipped": True}
        _log(f"收到 --force, 忽略正在运行的任务 pid={st.get('pid')} 继续")
    elif st.get("state") == "running":
        _log("检测到上次更新未正常结束(进程已不存在/来自其他机器/超时), 自动重置状态后继续")

    P.ensure_dirs()
    _write_status(state="running", pid=os.getpid(), host=HOST, progress=0,
                  started=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                  stages=stages, message="开始更新", error=None, result=None)

    result = {}
    try:
        for s in stages:
            _write_status(stage=s, progress=0)
            _log(f"===== 阶段 {s} =====")
            if s == "bootstrap":
                result["bootstrap"] = stage_bootstrap(workers=workers, limit=limit,
                                                      raw_sleep=raw_sleep)
            else:
                result[s] = _stage_call(s, workers=workers, lookback=lookback,
                                        full=full, limit=limit, raw_sleep=raw_sleep)
            _write_status(progress=100)
        _write_status(state="done", progress=100,
                      finished=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                      message="更新完成", result=result)
        _log("全部阶段完成")
    except Exception as ex:
        import traceback as tb
        _write_status(state="error", message=f"失败: {ex}", error=tb.format_exc()[-2000:])
        _log(f"更新失败: {ex}")
        raise
    return result



