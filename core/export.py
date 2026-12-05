"""
导出「最近一周」数据到 xlsx —— 原始日线 + 加工数据 + 信号

三个 sheet 对应三份数据:
  原始日线  : data/raw/a_stock_daily_all 里最近几天的原始行（未加工，最快的字节级读取）
  加工数据  : data/enriched 里最近几天的换手率/涨跌停/流通市值
  信号      : data/signals 里最近几天的三大策略命中
"""

import os
import glob
from datetime import datetime

import pandas as pd

from core import paths as P


def _tail_rows(path, want=14):
    """按字节读文件尾部, 快速取最近 want 行原始数据"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            back = min(max(want * 140, 4096), size)
            f.seek(size - back)
            txt = f.read(back).decode("utf-8-sig", errors="ignore")
        lines = [x for x in txt.strip().split("\n") if x and not x.startswith("date,")]
        return [x.split(",") for x in lines[-want:]]
    except Exception:
        return []


def load_recent_raw(days=7):
    cutoff = (pd.Timestamp.today() - pd.Timedelta(days=days * 1.6)).normalize()
    rows = []
    for f in sorted(glob.glob(os.path.join(P.RAW_DIR, "*.csv"))):
        base = os.path.basename(f)[:-4]
        code, _, name = base.partition("_")
        for r in _tail_rows(f):
            if r and r[0] >= cutoff.strftime("%Y-%m-%d"):
                rows.append([code, name] + r[:9])
    df = pd.DataFrame(rows)
    if len(df):
        df.columns = ["code", "name", "date", "raw_code", "open", "high", "low",
                      "close", "preclose", "volume", "amount"][:len(df.columns)]
    return df, cutoff


def load_recent_enriched(days=7):
    cutoff = (pd.Timestamp.today() - pd.Timedelta(days=days * 1.6)).normalize()
    parts = []
    cols = ["date", "name", "open", "high", "low", "close", "pct", "turnover",
            "float_cap_yi", "close_up", "touch_down", "zhaban_up"]
    for f in sorted(glob.glob(os.path.join(P.ENRICHED_DIR, "*.parquet"))):
        code = os.path.basename(f)[:-8]
        try:
            d = pd.read_parquet(f, columns=cols)
        except Exception:
            continue
        d = d[pd.to_datetime(d["date"]) >= cutoff]
        if len(d):
            d = d.copy()
            d["code"] = code
            parts.append(d)
    return (pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()), cutoff


def load_recent_signals(days=7):
    cutoff = (pd.Timestamp.today() - pd.Timedelta(days=days * 1.6)).normalize()
    parts = []
    for key in ("2buy", "sideways", "support"):
        p = P.signal_path(key)
        if not os.path.exists(p):
            continue
        s = pd.read_parquet(p)
        s["date"] = pd.to_datetime(s["date"])
        s = s[s["date"] >= cutoff]
        if len(s):
            parts.append(s.assign(strategy=key))
    return (pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()), cutoff


def export_recent_week(days=7, out_path=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    out_path = out_path or P.XLSX_PATH
    raw_df, cutoff = load_recent_raw(days)
    enr_df, _ = load_recent_enriched(days)
    sig_df, _ = load_recent_signals(days)

    wb = Workbook()
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="33507D")

    def dump(ws, df, title):
        ws.title = title
        if df is None or len(df) == 0:
            ws.append(["(无数据)"])
            return
        ws.append(list(df.columns))
        for c in range(1, len(df.columns) + 1):
            cell = ws.cell(row=1, column=c)
            cell.font = head_font
            cell.fill = head_fill
            cell.alignment = Alignment(horizontal="center")
        for row in df.itertuples(index=False):
            ws.append(["" if (isinstance(v, float) and pd.isna(v)) else
                       (str(v)[:19] if hasattr(v, "strftime") else v) for v in row])
        ws.freeze_panes = "A2"
        for i, col in enumerate(df.columns, 1):
            sample = [str(x) for x in df[col].head(300)]
            width = max(8, min(24, max([len(str(col))] + [len(x) for x in sample]) + 2))
            ws.column_dimensions[get_column_letter(i)].width = width

    info = wb.active
    info.title = "说明"
    for k, v in [("导出时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                 ("统计起始", str(cutoff.date())),
                 ("原始日线行数", len(raw_df)), ("加工数据行数", len(enr_df)),
                 ("信号行数", len(sig_df)),
                 ("说明", "原始日线=未加工行情; 加工数据=含换手率/涨跌停/流通市值; 信号=三大策略命中")]:
        info.append([k, v])
    info.column_dimensions["A"].width = 14
    info.column_dimensions["B"].width = 76

    dump(wb.create_sheet(), raw_df, "原始日线")
    dump(wb.create_sheet(), enr_df, "加工数据")
    dump(wb.create_sheet(), sig_df, "信号")

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    wb.save(out_path)
    return {"raw": len(raw_df), "enriched": len(enr_df), "signals": len(sig_df),
            "path": out_path}
