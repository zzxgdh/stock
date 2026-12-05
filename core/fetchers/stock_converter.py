"""
数据格式转换器 - 将各数据源的统一格式转换为原 baostock CSV 格式
"""

import pandas as pd


TARGET_COLUMNS = ["date", "code", "open", "high", "low", "close",
                  "preclose", "volume", "amount", "adjustflag"]


def to_target_format(bars: list[dict]) -> pd.DataFrame:
    """
    将统一格式的日线数据转换为目标 CSV 格式

    输入格式:
    [
        {
            "date": "2026-05-19",
            "code": "sh.600000",
            "open": 9.08,
            "high": 9.17,
            "low": 8.94,
            "close": 8.95,
            "volume": 127456859,
            "amount": 1234567890.0,
        },
    ]

    输出格式 (匹配原 baostock CSV):
    date, code, open, high, low, close, preclose, volume, amount, adjustflag
    """
    if not bars:
        return pd.DataFrame(columns=TARGET_COLUMNS)

    df = pd.DataFrame(bars)

    # 计算 preclose: 前一交易日的 close
    df = df.sort_values("date").reset_index(drop=True)
    df["preclose"] = df["close"].shift(1)
    # 第一条数据没有 preclose，用 open 代替（和 baostock 行为一致）
    df["preclose"] = df["preclose"].fillna(df["open"])

    # 补充 adjustflag
    df["adjustflag"] = 3

    # 确保列顺序一致
    for col in TARGET_COLUMNS:
        if col not in df.columns:
            df[col] = None

    return df[TARGET_COLUMNS]


def convert_code(code: str) -> str:
    """
    将纯数字股票代码转换为带交易所前缀的格式

    >>> convert_code("600000")
    'sh.600000'
    >>> convert_code("000001")
    'sz.000001'
    >>> convert_code("300750")
    'sz.300750'
    >>> convert_code("688001")
    'sh.688001'
    """
    pure_code = code.split(".")[-1].strip()

    if pure_code.startswith(("6", "9")):
        return f"sh.{pure_code}"
    elif pure_code.startswith(("0", "3")):
        return f"sz.{pure_code}"
    elif pure_code.startswith(("4", "8")):
        return f"bj.{pure_code}"
    else:
        return f"sz.{pure_code}"
