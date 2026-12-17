"""模板: 上升趋势回踩买入。

赌什么: 上升趋势里的回调是上车机会, 不是趋势结束。大趋势向上
(快均线>慢均线) 时不追高, 等价格回落到短期均线下方再重新站上才买;
跌破中期均线离场。所有均线只用当日及以前收盘价, 信号次日生效。
"""
import pandas as pd

NAME = "趋势回踩"
DESCRIPTION = "赌回调是机会: 上升趋势里回踩短期均线后重新站上买入, 跌破中期均线离场。"
PARAMS = [
    {"key": "dip_n", "label": "回踩均线", "default": 10, "min": 3, "max": 30, "step": 1},
    {"key": "trend_fast", "label": "趋势快线", "default": 20, "min": 5, "max": 60, "step": 1},
    {"key": "trend_slow", "label": "趋势慢线", "default": 50, "min": 10, "max": 150, "step": 1},
]


def generate_positions(df: pd.DataFrame, params: dict | None = None) -> pd.Series:
    p = {**{x["key"]: x["default"] for x in PARAMS}, **(params or {})}
    close = df["close"]
    ma_dip = close.rolling(int(p["dip_n"])).mean()
    ma_fast = close.rolling(int(p["trend_fast"])).mean()
    ma_slow = close.rolling(int(p["trend_slow"])).mean()
    pos = pd.Series(0.0, index=df.index)
    holding, dipped = False, False
    for i in range(len(df)):
        if pd.notna(ma_slow.iloc[i]):
            uptrend = ma_fast.iloc[i] > ma_slow.iloc[i]
            if not holding:
                if uptrend and close.iloc[i] < ma_dip.iloc[i]:
                    dipped = True
                elif uptrend and dipped and close.iloc[i] > ma_dip.iloc[i]:
                    holding, dipped = True, False
                elif not uptrend:
                    dipped = False
            elif close.iloc[i] < ma_fast.iloc[i]:
                holding = False
        if i + 1 < len(df):
            pos.iloc[i + 1] = 1.0 if holding else 0.0
    return pos
