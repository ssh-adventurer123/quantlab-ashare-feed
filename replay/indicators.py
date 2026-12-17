"""Causal technical studies. Inputs always use the replay's own OHLCV."""
from dataclasses import dataclass
from math import isfinite
from .stocks import is_stock


@dataclass(frozen=True)
class Study:
    group: str
    name: str
    args: str
    params: tuple
    labels: str
    hint: str
    digits: int = 2


def study(group, name, args, params, labels, hint, digits=2):
    return Study(group, name, args, params, labels, hint, digits)


STUDIES = (
    study("动量", "RSI", "c", (14,), "RSI", "比较近期涨跌幅度，取值 0 到 100。"),
    study("动量", "MACD", "c", (12,26,9), "DIF DEA 柱", "快慢均线差、信号线及两者之差。", 5),
    study("动量", "KDJ", "hlc", (9,3,3), "K D J", "K、D 为平滑随机值，J = 3K − 2D。"),
    study("动量", "STOCH", "hlc", (14,3,0,3,0), "K D", "收盘价在近期高低区间中的相对位置。"),
    study("动量", "STOCHRSI", "c", (14,5,3,0), "K D", "用 RSI 计算随机指标。"),
    study("动量", "CCI", "hlc", (20,), "CCI", "典型价格相对于近期均值的偏离。"),
    study("动量", "WILLR", "hlc", (14,), "W%R", "收盘距离近期高点的相对幅度。"),
    study("动量", "ROC", "c", (12,), "ROC%", "相对 12 根之前的价格变化百分比。", 4),
    study("动量", "MOM", "c", (10,), "MOM", "当前与 10 根前收盘价之差。", 5),
    study("动量", "CMO", "c", (14,), "CMO", "比较上涨与下跌的累计幅度。"),
    study("动量", "PPO", "c", (12,26,1), "PPO%", "快慢指数均线的相对差值。", 4),
    study("动量", "TRIX", "c", (15,), "TRIX%", "三重指数平滑后的变化率。", 5),
    study("动量", "ULTOSC", "hlc", (7,14,28), "UO", "三个时间窗口的买入压力对比。"),
    study("趋势", "MA", "c", (5,10,20), "MA5 MA10 MA20", "三条简单移动平均线。", 5),
    study("趋势", "EMA", "c", (5,10,20), "E5 E10 E20", "三条指数移动平均线，近期权重更大。", 5),
    study("趋势", "WMA", "c", (20,), "WMA", "近期收盘价按线性递增权重加权。", 5),
    study("趋势", "DEMA", "c", (20,), "DEMA", "双重指数均线，减少平滑带来的滞后。", 5),
    study("趋势", "TEMA", "c", (14,), "TEMA", "组合一至三重指数均线。", 5),
    study("趋势", "KAMA", "c", (10,), "KAMA", "随价格方向效率调整平滑系数。", 5),
    study("趋势", "SAR", "hl", (0.02,0.2), "SAR", "抛物线转向指标。", 5),
    study("趋势", "DMI", "hlc", (14,), "+DI −DI ADX", "前两项表示方向，ADX 衡量趋势强度。"),
    study("趋势", "ADX", "hlc", (14,), "ADX", "反映趋势强度，不区分方向。"),
    study("趋势", "AROON", "hl", (25,), "下行 上行", "观察最近高点和低点出现的时间。"),
    study("趋势", "LINEARREG", "c", (14,), "回归", "滚动线性回归在当前时刻的拟合值。", 5),
    study("波动", "BOLL", "c", (20,2.,2.,0), "上轨 中轨 下轨", "中轨为均线，两侧相距两倍标准差。", 5),
    study("波动", "ATR", "hlc", (14,), "ATR", "包含跳空影响的平均真实波幅。", 5),
    study("波动", "NATR", "hlc", (14,), "NATR%", "平均真实波幅占收盘价的百分比。", 4),
    study("波动", "TRANGE", "hlc", (), "TR", "本根高低价及前收共同确定的波幅。", 5),
    study("波动", "STDDEV", "c", (20,), "标准差", "最近 20 根收盘价的离散程度。", 5),
    study("波动", "DONCHIAN", "hl", (20,), "上轨 中轨 下轨", "近 20 根最高、区间中点、最低。", 5),
    study("量能", "VOL", "v", (5,10), "股 MA5 MA10", "本根成交股数与两条均量线。", 0),
    study("量能", "OBV", "cv", (), "OBV", "按收盘涨跌方向累计成交量。", 0),
    study("量能", "MFI", "hlcv", (14,), "MFI", "结合典型价格和成交量的动量指标。"),
    study("量能", "AD", "hlcv", (), "AD", "结合收盘在价格区间的位置累计成交量。", 0),
    study("量能", "ADOSC", "hlcv", (3,10), "ADOSC", "累积派发线的快慢均线差。", 0),
)


class Studies:
    def __init__(self, tape):
        import numpy as np
        self.scale = 100 if is_stock(tape.market) else 100_000
        self.inputs = {"c": np.array([f.close for f in tape.frames], dtype=float) / self.scale}
        if tape.bars:
            for key, field in (("h", "high"), ("l", "low"), ("v", "volume")):
                if getattr(tape.bars[0], field) is not None:
                    values = np.array([getattr(b, field) for b in tape.bars], dtype=float)
                    self.inputs[key] = values if key == "v" else values / self.scale
        self.menu = [s for s in STUDIES if set(s.args) <= self.inputs.keys()]
        self.cache = {}

    def get(self, item):
        if item not in self.cache:
            self.cache[item] = self.compute(item)
        return self.cache[item]

    def compute(self, item):
        import talib as ta
        import numpy as np
        x = [self.inputs[k] for k in item.args]
        p = item.params
        name = item.name
        if name in ("MA", "EMA"):
            fn = ta.SMA if name == "MA" else ta.EMA
            return tuple(fn(x[0], n) for n in p)
        if name == "VOL":
            return x[0], ta.SMA(x[0], p[0]), ta.SMA(x[0], p[1])
        if name == "DMI":
            return tuple(fn(*x, *p) for fn in (ta.PLUS_DI, ta.MINUS_DI, ta.ADX))
        if name == "DONCHIAN":
            hi, lo = ta.MAX(x[0], *p), ta.MIN(x[1], *p)
            return hi, (hi + lo) / 2, lo
        if name == "KDJ":
            raw, _ = ta.STOCHF(*x, p[0], 1, 0)
            k, d = np.full_like(raw, np.nan), np.full_like(raw, np.nan)
            prev_k = prev_d = 50.0
            for i, v in enumerate(raw):
                if isfinite(v):
                    prev_k += (v - prev_k) / p[1]
                    prev_d += (prev_k - prev_d) / p[2]
                    k[i], d[i] = prev_k, prev_d
            return k, d, 3 * k - 2 * d
        result = getattr(ta, "BBANDS" if name == "BOLL" else name)(*x, *p)
        return result if isinstance(result, tuple) else (result,)
