"""模板: EMA 均线交叉 (趋势跟随)。

赌什么: 趋势会延续。快线在慢线上方 = 近期涨势强于长期, 就持有;
跌破就空仓。震荡市里两条线反复交叉, 会被反复打脸还交手续费。
信号 shift(1): 今天收盘的信号, 明天才生效, 不偷看未来。
"""
import pandas as pd

NAME = "EMA 均线交叉"
DESCRIPTION = "赌趋势延续: 快线在慢线上方持有, 跌破空仓。震荡市会被反复打脸。"
PARAMS = [
    {"key": "fast", "label": "快线周期", "default": 10, "min": 3, "max": 60, "step": 1},
    {"key": "slow", "label": "慢线周期", "default": 20, "min": 5, "max": 120, "step": 1},
]


def generate_positions(df: pd.DataFrame, params: dict | None = None) -> pd.Series:
    p = {**{x["key"]: x["default"] for x in PARAMS}, **(params or {})}
    fast = df["close"].ewm(span=int(p["fast"]), adjust=False).mean()
    slow = df["close"].ewm(span=int(p["slow"]), adjust=False).mean()
    return (fast > slow).astype(float).shift(1).fillna(0)

# smoke touch
