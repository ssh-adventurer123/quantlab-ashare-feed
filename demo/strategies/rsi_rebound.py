"""模板: RSI 超卖反弹 (均值回归)。

赌什么: 跌过头了会弹回来。RSI 跌破超卖线说明短期抛压极端,
等它重新站回超卖线上方 (抛压衰竭) 买入; RSI 冲到超买区卖出。
大熊市里超卖可以更超卖, 接飞刀的风险就是这个策略的学费。
RSI 只用当日及以前涨跌, 信号 shift(1) 次日生效。
"""
import pandas as pd

NAME = "RSI 超卖反弹"
DESCRIPTION = "赌跌过头会弹: RSI 超卖后重新站回买入, 冲到超买卖出。熊市里容易接飞刀。"
PARAMS = [
    {"key": "period", "label": "RSI周期", "default": 14, "min": 5, "max": 30, "step": 1},
    {"key": "oversold", "label": "超卖线", "default": 30, "min": 10, "max": 45, "step": 1},
    {"key": "overbought", "label": "超买线", "default": 70, "min": 55, "max": 90, "step": 1},
]


def generate_positions(df: pd.DataFrame, params: dict | None = None) -> pd.Series:
    p = {**{x["key"]: x["default"] for x in PARAMS}, **(params or {})}
    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / int(p["period"]), adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / int(p["period"]), adjust=False).mean()
    rsi = 100 - 100 / (1 + gain / loss.replace(0, pd.NA))
    pos = pd.Series(0.0, index=df.index)
    holding, was_oversold = False, False
    for i in range(len(df)):
        if pd.notna(rsi.iloc[i]):
            if not holding:
                if rsi.iloc[i] < p["oversold"]:
                    was_oversold = True
                elif was_oversold and rsi.iloc[i] >= p["oversold"]:
                    holding, was_oversold = True, False
            elif rsi.iloc[i] > p["overbought"]:
                holding = False
        if i + 1 < len(df):
            pos.iloc[i + 1] = 1.0 if holding else 0.0
    return pos
