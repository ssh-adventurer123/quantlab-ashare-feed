"""模板: 动量 (过去 N 天涨幅为正就持有)。

赌什么: 涨过的还会继续涨, 跌过的还会继续跌 (动量效应)。
过去 N 天总涨幅 > 阈值就持有, 否则空仓。参数越长越迟钝、交易越少;
行情急转弯时动量策略会挨最狠的一刀。
涨幅只用当日及以前收盘价, 信号 shift(1) 次日生效。
"""
import pandas as pd

NAME = "动量"
DESCRIPTION = "赌强者恒强: 过去一段时间涨幅为正就持有。行情急转弯时挨刀最狠。"
PARAMS = [
    {"key": "lookback", "label": "回看天数", "default": 60, "min": 10, "max": 250, "step": 5},
    {"key": "threshold", "label": "涨幅门槛%", "default": 0, "min": -20, "max": 30, "step": 1},
]


def generate_positions(df: pd.DataFrame, params: dict | None = None) -> pd.Series:
    p = {**{x["key"]: x["default"] for x in PARAMS}, **(params or {})}
    ret = df["close"].pct_change(int(p["lookback"]))
    return (ret > float(p["threshold"]) / 100).astype(float).shift(1).fillna(0)
