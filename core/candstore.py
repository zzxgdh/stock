"""
候选池存储层 —— 按年份分片, 读写都只碰需要的那一片

为什么:
  cand_sideways 有 220 万行 × 57 列, 单文件读进 pandas 约 1.0~1.5GB,
  在 1.8G 小内存机器上跑增量必然 OOM。
  按年分片后:
    - 增量只重写「当年」那一片(~7~10 万行, 几十 MB)
    - 读取时按 (年份范围 + 列裁剪) 精确取, 2000 年前的数据平时根本不加载

目录结构:
  data/candidates/cand_sideways/2001.parquet ... 2026.parquet
  data/candidates/_tmp/cand_sideways/2026_3.parquet   (构建时的临时片)

兼容:
  如果目录不存在但旧的单文件 cand_sideways.parquet 在, 会自动回退读单文件
  (迁移用 scripts/migrate_candidates.py)
"""

import glob
import os
import shutil

import numpy as np
import pandas as pd

from core import paths as P

# kind -> (目录, 旧单文件, 日期列)
KINDS = {
    "2buy": (P.CAND_2BUY_DIR, P.CAND_2BUY, "fri_date"),
    "sideways": (P.CAND_SIDEWAYS_DIR, P.CAND_SIDEWAYS, "date"),
    "support": (P.CAND_SUPPORT_DIR, P.CAND_SUPPORT, "date"),
}


def spec(kind):
    if kind not in KINDS:
        raise KeyError(f"未知候选池: {kind} (可选 {list(KINDS)})")
    return KINDS[kind]


def part_dir(kind):
    return spec(kind)[0]


def legacy_path(kind):
    return spec(kind)[1]


def date_col(kind):
    return spec(kind)[2]


def has_parts(kind):
    d = part_dir(kind)
    return os.path.isdir(d) and bool(glob.glob(os.path.join(d, "*.parquet")))


def years(kind):
    return sorted(int(os.path.basename(p)[:-8])
                  for p in glob.glob(os.path.join(part_dir(kind), "*.parquet")))


def columns(kind, path=None):
    """候选池有哪些列(读第一个分片的 schema, 不加载数据)"""
    import pyarrow.parquet as pq
    if has_parts(kind):
        p = sorted(glob.glob(os.path.join(part_dir(kind), "*.parquet")))[0]
    else:
        p = path or legacy_path(kind)
    if not os.path.exists(p):
        return []
    return [f.name for f in pq.ParquetFile(p).schema_arrow]


def read(kind, columns=None, start=None, end=None):
    """读取候选池

    Args:
        kind: 2buy / sideways / support
        columns: 只读这些列(强烈建议传, 省内存)
        start / end: 只读 [start, end] 区间的行(None 表示不限)
    """
    dcol = date_col(kind)
    if has_parts(kind):
        import pyarrow.dataset as ds
        dset = ds.dataset(part_dir(kind), format="parquet")
        expr = None
        f = ds.field(dcol)
        if start is not None:
            expr = f >= pd.Timestamp(start).to_pydatetime()
        if end is not None:
            e = f <= pd.Timestamp(end).to_pydatetime()
            expr = e if expr is None else (expr & e)
        tbl = dset.to_table(columns=columns, filter=expr)
        df = tbl.to_pandas()
    else:
        p = legacy_path(kind)
        if not os.path.exists(p):
            raise FileNotFoundError(f"{p} 不存在; 先跑 candidates 阶段或 migrate_candidates.py")
        df = pd.read_parquet(p, columns=columns)
        if len(df):
            dt = pd.to_datetime(df[dcol])
            if start is not None:
                df = df[dt >= pd.Timestamp(start)]
                dt = dt[dt >= pd.Timestamp(start)]
            if end is not None:
                df = df[dt <= pd.Timestamp(end)]

    if dcol in df.columns:
        df[dcol] = pd.to_datetime(df[dcol])
    return df.reset_index(drop=True)


# ---------------- 写入 ----------------
def tmp_dir(kind):
    d = os.path.join(P.CAND_TMP_DIR, kind)
    os.makedirs(d, exist_ok=True)
    return d


def write_tmp(kind, df, tag="x"):
    """把一批行写成临时分片, 返回文件路径"""
    p = os.path.join(tmp_dir(kind), f"{tag}_{os.getpid()}_{len(glob.glob(os.path.join(tmp_dir(kind), '*.parquet')))}.parquet")
    df.to_parquet(p, index=False)
    return p


def clear_tmp(kind):
    shutil.rmtree(tmp_dir(kind), ignore_errors=True)


def part_path(kind, year):
    return os.path.join(part_dir(kind), f"{int(year)}.parquet")


def write_part(kind, year, df):
    """原子写单个年份分片"""
    d = part_dir(kind)
    os.makedirs(d, exist_ok=True)
    p = part_path(kind, year)
    tmp = p + ".tmp"
    df.to_parquet(tmp, index=False)
    os.replace(tmp, p)
    return len(df)


def migrate(kind, batch_rows=100000):
    """把旧的单文件候选池切成按年份分片(原文件保留, 只是新增目录)

    用 iter_batches 逐批读 + ParquetWriter 逐批追加写入各年份分片,
    全程不做大 concat, 峰值内存只跟 batch_rows 有关(10 万行约 60~80MB)。
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    src = legacy_path(kind)
    if not os.path.exists(src) or has_parts(kind):
        return 0
    dcol = date_col(kind)
    pf = pq.ParquetFile(src)
    schema = pf.schema_arrow
    d = part_dir(kind)
    os.makedirs(d, exist_ok=True)

    writers = {}
    n = 0
    try:
        for batch in pf.iter_batches(batch_size=batch_rows):
            df = batch.to_pandas()
            if not len(df):
                continue
            n += len(df)
            yv = pd.to_datetime(df[dcol]).dt.year.to_numpy()
            for y in np.unique(yv):
                g = df[yv == y]
                tbl = pa.Table.from_pandas(g, schema=schema, preserve_index=False)
                w = writers.get(int(y))
                if w is None:
                    w = pq.ParquetWriter(part_path(kind, int(y)), schema)
                    writers[int(y)] = w
                w.write_table(tbl)
    finally:
        for w in writers.values():
            w.close()
    return n


