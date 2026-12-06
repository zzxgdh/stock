"""
统一路径定义 —— 全项目唯一的数据路径来源（逻辑与数据隔离的关键）

数据全部落在 serve/data/ 下（不进 Git）:
  data/raw/a_stock_daily_all/*.csv   最原始日线（代码自动下载）
  data/raw/market_cap.csv            股本/市值快照
  data/float_shares/<code>.parquet   历史流通股本
  data/enriched/<code>.parquet       日线+换手率+涨跌停+流通市值
  data/candidates/*.parquet          三个策略的候选池
  data/maps/*                        行业/板块/龙虎榜/共振日序列
  data/signals/*.parquet             最终信号表（供网页）
  data/exports/recent_week.xlsx      近一周数据导出
  data/status/update_status.json     更新进度
  data/logs/                         运行日志

任何模块都不要再自己拼路径，一律 from core.paths import ...
"""

import os

# serve/ 根目录
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_ROOT = os.environ.get("SERVE_DATA_DIR", os.path.join(ROOT, "data"))
STATIC_DIR = os.path.join(ROOT, "static")

# ---- 原始数据 ----
RAW_DIR = os.path.join(DATA_ROOT, "raw", "a_stock_daily_all")
MARKET_CAP_CSV = os.path.join(DATA_ROOT, "raw", "market_cap.csv")
STOCK_LIST_TXT = os.path.join(DATA_ROOT, "raw", "stock_list.txt")

# ---- 中间层 ----
FLOAT_DIR = os.path.join(DATA_ROOT, "float_shares")
ENRICHED_DIR = os.path.join(DATA_ROOT, "enriched")
ENRICHED_PARQUET = os.path.join(DATA_ROOT, "enriched.parquet")   # 可选合并表

# ---- 候选池 ----
CAND_DIR = os.path.join(DATA_ROOT, "candidates")
CAND_2BUY = os.path.join(CAND_DIR, "cand_2buy.parquet")
CAND_SIDEWAYS = os.path.join(CAND_DIR, "cand_sideways.parquet")
CAND_SUPPORT = os.path.join(CAND_DIR, "cand_support.parquet")
# 按年份分片的目录版(小内存增量用): data/candidates/cand_sideways/2026.parquet ...
CAND_2BUY_DIR = os.path.join(CAND_DIR, "cand_2buy")
CAND_SIDEWAYS_DIR = os.path.join(CAND_DIR, "cand_sideways")
CAND_SUPPORT_DIR = os.path.join(CAND_DIR, "cand_support")
CAND_TMP_DIR = os.path.join(CAND_DIR, "_tmp")

# ---- 映射 / 共振 ----
MAP_DIR = os.path.join(DATA_ROOT, "maps")
SECTOR_MAP = os.path.join(MAP_DIR, "sector_map.csv")
BOARD_MAP = os.path.join(MAP_DIR, "board_map.csv")
LHB_PARQUET = os.path.join(MAP_DIR, "lhb.parquet")
SECTOR_DAILY = os.path.join(MAP_DIR, "sector_daily.parquet")
BOARD_DAILY = os.path.join(MAP_DIR, "board_daily.parquet")

# ---- 输出层 ----
SIGNAL_DIR = os.path.join(DATA_ROOT, "signals")
EXPORT_DIR = os.path.join(DATA_ROOT, "exports")
STATUS_DIR = os.path.join(DATA_ROOT, "status")
LOG_DIR = os.path.join(DATA_ROOT, "logs")
STATUS_PATH = os.path.join(STATUS_DIR, "update_status.json")
XLSX_PATH = os.path.join(EXPORT_DIR, "recent_week.xlsx")


def signal_path(key: str) -> str:
    return os.path.join(SIGNAL_DIR, f"signals_{key}.parquet")


def ensure_dirs():
    for d in (RAW_DIR, FLOAT_DIR, ENRICHED_DIR, CAND_DIR, MAP_DIR,
              SIGNAL_DIR, EXPORT_DIR, STATUS_DIR, LOG_DIR):
        os.makedirs(d, exist_ok=True)


def _cand_ok():
    """候选池是否可用: 单文件或按年份分片的目录都算"""
    import glob
    pairs = ((CAND_2BUY, CAND_2BUY_DIR), (CAND_SIDEWAYS, CAND_SIDEWAYS_DIR),
             (CAND_SUPPORT, CAND_SUPPORT_DIR))
    return all(os.path.exists(p) or glob.glob(os.path.join(d, "*.parquet"))
               for p, d in pairs)


def data_ready() -> dict:
    """检查数据是否已初始化（bootstrap 是否跑过）"""
    import glob
    raw = glob.glob(os.path.join(RAW_DIR, "*.csv"))
    enr = glob.glob(os.path.join(ENRICHED_DIR, "*.parquet"))
    sigs = glob.glob(os.path.join(SIGNAL_DIR, "signals_*.parquet"))
    return {
        "raw": len(raw), "enriched": len(enr), "signals": len(sigs),
        "maps": all(os.path.exists(p) for p in (SECTOR_MAP, BOARD_MAP)),
        "candidates": _cand_ok(),
        "ready": len(raw) > 0 and len(sigs) > 0,
    }
