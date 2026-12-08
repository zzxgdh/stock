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
    # 每天一个日志文件: data/logs/update_YYYYMMDD.log
    try:
        os.makedirs(P.LOG_DIR, exist_ok=True)
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass
    st = read_status()
    logs = st.get("log", [])
    logs.append(line)
    _write_status(log=logs[-500:], message=msg)


def _log_path():
    return os.path.join(P.LOG_DIR, f"update_{datetime.now().strftime('%Y%m%d')}.log")


def _clean_old_logs(keep_days=60):
    """只保留最近 N 天的 update_*.log"""
    try:
        files = sorted(glob.glob(os.path.join(P.LOG_DIR, "update_*.log")))
        for f in files[:-keep_days]:
            os.remove(f)
    except Exception:
        pass


def _save_failed(name, codes):
    """把失败清单写到 data/logs/<name>_failed_YYYYMMDD.txt 便于事后补"""
    try:
        os.makedirs(P.LOG_DIR, exist_ok=True)
        p = os.path.join(P.LOG_DIR, f"{name}_failed_{datetime.now().strftime('%Y%m%d')}.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(codes)))
        _log(f"[{name}] 失败清单已存: {p} ({len(codes)} 只)")
    except Exception:
        pass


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
            last_line = lines[-1].split(",")
            last = last_line[0].strip()
            # 必须是 YYYY-MM-DD 且字段数够(半截行会被判为脏 → 上层会删掉重写)
            if len(last) == 10 and last[4] == "-" and last[7] == "-" and len(last_line) >= 8:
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


def _csv_line(code, bar, ncols):
    """拼一行目标格式 CSV (列序与 to_target_format 一致)"""
    from core.board import market_prefix
    vals = [bar["date"], f"{market_prefix(code)}.{code}",
            f"{bar['open']:.2f}", f"{bar['high']:.2f}", f"{bar['low']:.2f}",
            f"{bar['close']:.2f}", f"{bar['preclose']:.2f}",
            int(bar["volume"]), f"{bar['amount']:.2f}"]
    if ncols == 10:
        vals.append("3")
    return ",".join(str(v) for v in vals) + "\n"


def _spot_ready():
    """收盘后(15:05 起)才用批量实时通道, 避免把盘中未完成的 bar 写进历史"""
    now = datetime.now()
    if now.weekday() >= 5:
        return False
    return (now.hour, now.minute) >= (15, 5)


def _prev_weekday(d):
    """上一个工作日(不含 d 当天)"""
    d = d - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _cut_tail(path):
    """删掉文件的最后一行(用于清理「盘中写入的不完整当日K线」), 返回是否成功"""
    try:
        with open(path, "r+b") as fh:
            size = fh.seek(0, os.SEEK_END)
            if size <= 0:
                return False
            start = max(0, size - 8192)
            fh.seek(start)
            tail = fh.read()
            body = tail.rstrip(b"\n")
            idx = body.rfind(b"\n")
            if idx < 0:                       # 整个文件只有一行(表头) → 不动
                return False
            fh.seek(start + idx + 1)
            fh.truncate()
        return True
    except Exception:
        return False


def _append_line(path, line):
    """往文件追加一行(末尾若缺换行会先补, 避免和半截行粘在一起)"""
    try:
        need_nl = False
        if os.path.exists(path) and os.path.getsize(path) > 0:
            with open(path, "rb") as fh:          # 先只读探测最后一个字节
                fh.seek(-1, os.SEEK_END)
                need_nl = fh.read(1) != b"\n"
        with open(path, "a", encoding="utf-8") as fh:
            if need_nl:
                fh.write("\n")
            fh.write(line)
        return True
    except Exception:
        return False


def _has_rows(path):
    """文件除表头外是否还有数据行"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            f.readline()
            for line in f:
                if line.strip():
                    return True
    except Exception:
        return False
    return False


def _last_line(path):
    """读文件最后一行(用于判断是否需要重写)"""
    try:
        with open(path, "rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - 4096))
            tail = fh.read().decode("utf-8", "ignore")
        lines = [x for x in tail.rstrip().split("\n") if x]
        return lines[-1] if lines else ""
    except Exception:
        return ""


def _replace_tail(path, line):
    """用 line 替换文件的最后一行(用于修正「盘中写进去的不完整 K 线」)"""
    if _cut_tail(path):
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line)
            return True
        except Exception:
            return False
    return False



def stage_raw(workers=8, limit=0, sleep=None, rounds=3):
    """补原始日线: 批量实时通道(秒级) + 逐只兜底通道(带多轮重试)

    通道1 批量: 收盘后一次请求取 300 只当日 bar → 5584 只只需 19 个请求(3~5 秒)
               只能补「今天这一根」, 所以只处理已有历史(末行 < 目标日)的文件
    通道2 逐只: 批量没拿到的 + 空文件(要拉全历史) 才走这里, 失败自动重试 rounds 轮
    失败清单写 data/logs/raw_failed_YYYYMMDD.txt
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from core.fetchers.multi_fetcher import StockDataFetcher
    from core.fetchers.stock_converter import to_target_format, convert_code

    if sleep is None:
        sleep = RAW_SLEEP

    files = sorted(glob.glob(os.path.join(P.RAW_DIR, "*.csv")))
    if limit:
        files = files[:limit]
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    last_td = _last_weekday()                       # 最近工作日(含今天)
    closed = _spot_ready()                          # 是否已收盘(15:05 之后)
    if closed:
        target = last_td.strftime("%Y-%m-%d")
    else:
        # 没收盘 → 只更新到「上一个交易日」, 不写今天的不完整K线
        target = _prev_weekday(last_td).strftime("%Y-%m-%d")
        if last_td.strftime("%Y-%m-%d") == today:
            _log(f"[raw] 尚未收盘({now:%H:%M}) → 只更新到 {target}, 不写入今天的不完整K线")

    need_full, need_inc, need_fix, need_trim, repaired = [], [], [], [], 0
    for f in files:
        code = os.path.basename(f).split("_")[0]
        ld = _last_date(f)
        if ld is None and _has_rows(f):
            # 末行损坏(上次更新被 Ctrl-C 打断写了半截) → 删掉半截行再判断,
            # 否则会被当成"空文件"全量重拉, 造成历史重复
            if _cut_tail(f):
                repaired += 1
                ld = _last_date(f)
        if ld is None:
            need_full.append((f, code))             # 真空文件 → 拉全历史
        elif ld < target:
            need_inc.append((f, code, ld))          # 缺当日(或更多) → 追加
        elif ld == target:
            need_fix.append((f, code))              # 已有当日 → 收盘后用最终值覆盖核对
        else:
            need_trim.append((f, code, ld))         # 有晚于目标日的行(盘中写脏了) → 先删
    if repaired:
        _log(f"[raw] 修复 {repaired} 个「末行写坏」的文件（上次更新被中断）")
    _log(f"[raw] 原始日线 {len(files)} 只 | 目标 {target} | 空文件 {len(need_full)} / "
         f"缺当日 {len(need_inc)} / 待校正 {len(need_fix)} / 需清理脏行 {len(need_trim)}")

    t0 = time.time()
    updated = fixed = trimmed = 0

    # ============ 通道 0: 清理「盘中写入的不完整K线」============
    if need_trim:
        ok = 0
        sample = need_trim[0][2]
        for f, c, ld in need_trim:
            if _cut_tail(f):
                ok += 1
                ld2 = _last_date(f)          # 删完重新判断该文件还缺不缺
                if ld2 is None:
                    need_full.append((f, c))
                elif ld2 < target:
                    need_inc.append((f, c, ld2))
                elif ld2 == target:
                    need_fix.append((f, c))
        trimmed = ok
        _log(f"[raw] 清理盘中脏行: {ok} 只（原本末行 {sample} > 目标 {target}）")

    # ============ 通道 1: 批量实时(秒级) ============
    if closed and (need_inc or need_fix):
        from core.fetchers.batch_spot import fetch_spot
        try:
            _write_status(progress=2, message="批量抓取当日行情…")
            codes = [c for _, c, _ in need_inc] + [c for _, c in need_fix]
            bars = fetch_spot(codes)
            got, rest = 0, []
            for f, c, ld in need_inc:
                b = bars.get(c)
                if b and b["date"] == target:
                    _append_line(f, _csv_line(c, b, _ncols(f)))
                    got += 1
                else:
                    rest.append((f, c, ld))
            updated += got
            # 已有当日的: 用收盘最终值覆盖最后一行(修正盘中写入的不完整K线)
            fix_ok, fix_same = 0, 0
            for f, c in need_fix:
                b = bars.get(c)
                if b and b["date"] == target:
                    line = _csv_line(c, b, _ncols(f))
                    if _last_line(f) == line.rstrip("\n"):
                        fix_same += 1                 # 已经是收盘最终值 → 不动文件
                    elif _replace_tail(f, line):
                        fix_ok += 1
            fixed = fix_ok
            _log(f"[raw] 批量通道: 追加 {got} 只 / 校正 {fix_ok} 只"
                 f"(无需改动 {fix_same}) ({time.time() - t0:.1f}s), 剩 {len(rest)} 只转逐只")
            need_inc = rest
            need_fix = []
        except Exception as ex:
            _log(f"[raw] 批量通道异常, 转逐只通道: {ex}")
    elif need_inc or need_fix:
        _log("[raw] 未到收盘后, 跳过批量通道 → 逐只补（且只补到目标日）")

    todo2 = need_full + [(f, c) for f, c, _ in need_inc] + [(f, c) for f, c in need_fix]
    failed_codes = []
    for rnd in range(1, rounds + 1):
        if not todo2:
            break
        if rnd > 1:
            wait = 5 * (rnd - 1)
            _log(f"[raw] 第 {rnd} 轮重试 {len(todo2)} 只（等 {wait}s 让限流缓解）")
            time.sleep(wait)
        errs, fails = {}, []
        done = 0
        lock = threading.Lock()

        def one(item):
            nonlocal done
            path, code = item
            try:
                ld = _last_date(path)
                if ld and ld > target:          # 有晚于目标日的脏行(盘中写的) → 先删
                    _cut_tail(path)
                    ld = _last_date(path)
                fix_mode = bool(ld and ld >= target)     # 已含目标日 → 覆盖末行
                start = (datetime.strptime(ld, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d") \
                    if ld else "2001-01-01"
                if fix_mode:
                    start = target
                if sleep:
                    time.sleep(sleep)
                bars = StockDataFetcher().fetch(convert_code(code), start, target)
                if not bars:
                    errs["空数据(限流/无数据)"] = errs.get("空数据(限流/无数据)", 0) + 1
                    return "failed"
                # 关键: 不写入晚于目标日的行(盘中不完整的当日K线)
                bars = [b for b in bars if b["date"] <= target]
                if not bars:
                    errs["只在目标日之后有数据"] = errs.get("只在目标日之后有数据", 0) + 1
                    return "failed"
                df = to_target_format(bars)
                if _ncols(path) == 9:
                    df = df.iloc[:, :-1]
                if fix_mode:
                    s = df.tail(1).to_csv(index=False, header=False)
                    return "updated" if _replace_tail(path, s) else "failed"
                s = df.to_csv(index=False, header=False)
                _append_line(path, s)
                return "updated"
            except Exception as ex:
                k = f"{type(ex).__name__}: {str(ex)[:50]}"
                errs[k] = errs.get(k, 0) + 1
                return "failed"
            finally:
                with lock:
                    done += 1
                    if done % 100 == 0:
                        pct = round(done / max(len(todo2), 1) * 100, 1)
                        _write_status(progress=pct, message=f"逐只补 {done}/{len(todo2)}")
                        _log(f"[raw] 第{rnd}轮 {done}/{len(todo2)} ({pct}%)")

        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(one, it): it for it in todo2}
            for fu in as_completed(futs):
                try:
                    r = fu.result()
                except Exception:
                    r = "failed"
                if r == "updated":
                    updated += 1
                elif r == "failed":
                    fails.append(futs[fu][1])
        if errs:
            top = sorted(errs.items(), key=lambda x: -x[1])[:3]
            _log(f"[raw] 第{rnd}轮失败原因: " + " | ".join(f"{k}×{v}" for k, v in top))
        _log(f"[raw] 第{rnd}轮: 成功 {len(todo2) - len(fails)} / 失败 {len(fails)}")
        failed_codes = fails
        want = set(fails)
        todo2 = [it for it in todo2 if it[1] in want]

    if failed_codes:
        _save_failed("raw", failed_codes)
    _log(f"[raw] 完成: 追加 {updated} / 校正 {fixed} / 清理 {trimmed} / "
         f"失败 {len(failed_codes)} | 耗时 {time.time() - t0:.1f}s")
    if updated == 0 and failed_codes:
        raise RuntimeError(
            "[raw] 一只都没成功。请检查: ① 能否访问行情源(新浪/腾讯/东财) "
            "② data/raw/stock_list.txt 是否存在 ③ 看上面的失败原因")
    return {"updated": updated, "failed": len(failed_codes)}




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
    nw = max(4, min(32, (os.cpu_count() or 4) * 4))     # I/O 密集, 线程可以多开
    with ThreadPoolExecutor(max_workers=nw) as ex:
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
def _scan_one(path, floor_iso="1990-01-01"):
    """扫描一只股票, 返回三个候选池的 DataFrame(已在子进程内按 floor 过滤)

    关键: 过滤放在子进程里做, 只把「需要的那几十天」回传给父进程。
    之前是回传全历史行(每只约 400 行 × 57 列的 tuple), 父进程转换速度跟不上,
    数据堆在进程间管道里, 峰值内存随股票数线性暴涨(5584 只时 3GB+)。
    """
    try:
        import pandas as pd

        from core import candidates as bc
        from core import support as bs
    except Exception:
        return None, None, None

    def _prep(rows, cols, dcol):
        if not rows:
            return None
        df = pd.DataFrame(rows, columns=cols)
        if dcol in df.columns:
            df[dcol] = pd.to_datetime(df[dcol])
            df = df[df[dcol] >= pd.Timestamp(floor_iso)]
        return df if len(df) else None

    try:
        r2, rs = bc.scan_stock(path)
        su = None
        try:
            su = bs.scan(path)
        except Exception:
            su = None
        return (_prep(r2, bc.COL2, "fri_date"), _prep(rs, bc.COLS, "date"),
                _prep(su, bs.COLS, "date"))
    except Exception:
        return None, None, None


def stage_candidates(lookback=DEFAULT_LOOKBACK, workers=16, full=False, limit=0):
    """构建候选池 —— 分批落盘 + 按年份分片, 峰值内存与股票数无关

    旧实现把全市场候选行(约 220 万行 × 57 列)全堆在内存 list 里, 峰值 4~9GB,
    1.8G 的服务器会直接被 OOM。现在:
      1) 扫描结果每满 CAND_CHUNK 行就按年份写临时分片(默认 15 万行, 约 70MB)
      2) 扫完后逐年份合并旧分片 + 新分片, 原子写 data/candidates/<kind>/<年>.parquet
      3) 增量时只重写「当年」那一片, 2000 年前的历史片完全不碰
    """
    from multiprocessing import Pool
    from core import candidates as bc
    from core import support as bs
    from core import candstore
    from core.context import add_context

    CHUNK = int(os.environ.get("CAND_CHUNK", "150000"))
    KINDS = ("2buy", "sideways", "support")

    # 0) 旧单文件 → 按年份分片(只做一次, 原文件保留)
    for kind in KINDS:
        if not candstore.has_parts(kind) and os.path.exists(candstore.legacy_path(kind)):
            n = candstore.migrate(kind)
            _log(f"[candidates] {kind}: 旧单文件迁移为按年分片 {n:,} 行")

    files = sorted(glob.glob(os.path.join(P.ENRICHED_DIR, "*.parquet")))
    if not files:
        raise RuntimeError("[candidates] data/enriched 为空, 请先成功跑完 raw + enrich")
    if limit:
        files = files[:limit]
    _log(f"[candidates] {'全量' if full else f'最近约 {lookback} 个交易日'} / 股票 {len(files)} 只"
         f" / 每 {CHUNK:,} 行落一次盘")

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

    buf = {k: [] for k in KINDS}          # kind -> [DataFrame]
    tmp = {k: {} for k in KINDS}          # kind -> {year: [路径]}
    added = {k: 0 for k in KINDS}         # 本次新增行数
    buf_n = 0

    def flush():
        nonlocal buf_n
        for kind in KINDS:
            if not buf[kind]:
                continue
            df = pd.concat(buf[kind], ignore_index=True)
            buf[kind] = []
            if not len(df):
                continue
            dcol = candstore.date_col(kind)
            df[dcol] = pd.to_datetime(df[dcol])
            df = df[df[dcol] >= floor]
            if not len(df):
                continue
            added[kind] += len(df)
            for y, g in df.groupby(df[dcol].dt.year, sort=True):
                p = candstore.write_tmp(kind, g, tag=str(int(y)))
                tmp[kind].setdefault(int(y), []).append(p)
        buf_n = 0

    done = 0
    from functools import partial
    scan = partial(_scan_one, floor_iso=str(floor.date()))
    with Pool(min(workers, os.cpu_count())) as pool:
        for r2, rs, su in pool.imap_unordered(scan, files, chunksize=10):
            done += 1
            if r2 is not None:
                buf["2buy"].append(r2)
                buf_n += len(r2)
            if rs is not None:
                buf["sideways"].append(rs)
                buf_n += len(rs)
            if su is not None:
                buf["support"].append(su)
                buf_n += len(su)
            if buf_n >= CHUNK:
                flush()
            if done % 500 == 0:
                _write_status(progress=round(done / len(files) * 100, 1))
                _log(f"[candidates] 扫描 {done}/{len(files)}")
    flush()

    # ---- 逐年份合并写盘 ----
    for kind in KINDS:
        dcol = candstore.date_col(kind)
        for y in sorted(tmp[kind]):
            dfs = [pd.read_parquet(p) for p in tmp[kind][y]]
            new = pd.concat(dfs, ignore_index=True) if len(dfs) > 1 else dfs[0]
            new[dcol] = pd.to_datetime(new[dcol])
            old_path = candstore.part_path(kind, y)
            if not full and os.path.exists(old_path):
                old = pd.read_parquet(old_path)
                old[dcol] = pd.to_datetime(old[dcol])
                old = old[old[dcol] < floor]
                if len(old):
                    for c in new.columns:
                        if c not in old.columns:
                            old[c] = None
                    for c in old.columns:
                        if c not in new.columns:
                            new[c] = None
                    new = pd.concat([old, new[old.columns]], ignore_index=True)
            new = new.sort_values([dcol, "code"]).reset_index(drop=True)
            if kind == "support" and len(new):
                # 上下文特征整年重算一次(比逐块算更准, 且保证历史行也带全列)
                drop = [c for c in new.columns
                        if c.startswith(("sec_", "con_", "lhb_")) or c == "industry"]
                new = new.drop(columns=drop, errors="ignore")
                try:
                    new = add_context(new, dcol)
                except Exception as ex:
                    _log(f"[candidates] 上下文特征失败(可忽略): {ex}")
            candstore.write_part(kind, y, new)
        candstore.clear_tmp(kind)

    _log(f"[candidates] 完成: 2buy +{added['2buy']} / 横盘 +{added['sideways']} / "
         f"支撑 +{added['support']} (>= {floor.date()})")
    return {k: added[k] for k in KINDS}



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
    _clean_old_logs()
    _log(f"===== 开始更新: {', '.join(stages)} =====")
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



