"""模板: 新高突破 (唐奇安通道式趋势突破)。

赌什么: 创出新高说明买方力量强, 后面还有一波。突破此前 N 天最高价持有,
跌破此前 M 天最低价离场。假突破时小亏, 吃到大趋势时大赚。
rolling 窗口全部 shift(1): 参照系只能是「之前」的价格。
"""
import pandas as pd

NAME = "新高突破"
DESCRIPTION = "赌强者恒强: 突破此前高点持有, 跌破此前低点离场。假突破小亏, 大趋势大赚。"
PARAMS = [
    {"key": "entry_n", "label": "突破窗口(天)", "default": 20, "min": 5, "max": 120, "step": 1},
    {"key": "exit_n", "label": "离场窗口(天)", "default": 10, "min": 3, "max": 60, "step": 1},
]


def generate_positions(df: pd.DataFrame, params: dict | None = None) -> pd.Series:
    p = {**{x["key"]: x["default"] for x in PARAMS}, **(params or {})}
    entry_high = df["high"].rolling(int(p["entry_n"])).max().shift(1)
    exit_low = df["low"].rolling(int(p["exit_n"])).min().shift(1)
    pos = pd.Series(0.0, index=df.index)
    holding = False
    for i in range(len(df)):
        if not holding and pd.notna(entry_high.iloc[i]) \
                and df["close"].iloc[i] > entry_high.iloc[i]:
            holding = True
        elif holding and pd.notna(exit_low.iloc[i]) \
                and df["close"].iloc[i] < exit_low.iloc[i]:
            holding = False
        if i + 1 < len(df):
            pos.iloc[i + 1] = 1.0 if holding else 0.0
    return pos
