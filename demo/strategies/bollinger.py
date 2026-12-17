"""模板: 布林带均值回归。

赌什么: 价格偏离均值太远会回来。跌破布林带下轨 (均线 - K倍标准差)
说明跌得异常, 买入等回归; 回到中轨 (均线) 卖出。
单边下跌里下轨会跟着往下走, 越跌越买是这个策略最危险的地方。
布林带只用当日及以前数据, 信号 shift(1) 次日生效。
"""
import pandas as pd

NAME = "布林带均值回归"
DESCRIPTION = "赌偏离会回归: 跌破下轨买入, 回到中轨卖出。单边下跌里越跌越买很危险。"
PARAMS = [
    {"key": "period", "label": "均线周期", "default": 20, "min": 5, "max": 60, "step": 1},
    {"key": "k", "label": "带宽倍数", "default": 2.0, "min": 1.0, "max": 3.5, "step": 0.25},
]


def generate_positions(df: pd.DataFrame, params: dict | None = None) -> pd.Series:
    p = {**{x["key"]: x["default"] for x in PARAMS}, **(params or {})}
    mid = df["close"].rolling(int(p["period"])).mean()
    sd = df["close"].rolling(int(p["period"])).std()
    lower = mid - float(p["k"]) * sd
    pos = pd.Series(0.0, index=df.index)
    holding = False
    for i in range(len(df)):
        if pd.notna(lower.iloc[i]):
            if not holding and df["close"].iloc[i] < lower.iloc[i]:
                holding = True
            elif holding and df["close"].iloc[i] >= mid.iloc[i]:
                holding = False
        if i + 1 < len(df):
            pos.iloc[i + 1] = 1.0 if holding else 0.0
    return pos
