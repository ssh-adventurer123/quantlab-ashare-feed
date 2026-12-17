"""35 TA-Lib indicator strategy rules. Provider text is never executed as Python."""
from dataclasses import dataclass
from datetime import datetime
from functools import partial
import json
from math import isfinite
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd

from .indicators import STUDIES
from .workspace import write_json

GROUPS = ("动量", "趋势", "波动", "量能")
INDICATORS = {s.name: s for s in STUDIES}
BY_GROUP = {g: tuple(s.name for s in STUDIES if s.group == g) for g in GROUPS}

OPS = {
    "gt": "大于",
    "lt": "小于",
    "cross_up": "上穿",
    "cross_down": "下穿",
}
SELF_MA_TARGETS = {"ma5": 5, "ma10": 10, "ma20": 20, "ma60": 60}
PRICE_LINES = ("close", "open", "high", "low", "volume")
LINE_LABELS = {
    "close": "收盘价", "open": "开盘价", "high": "最高价", "low": "最低价", "volume": "成交量",
    "ma5": "自身5日均线", "ma10": "自身10日均线", "ma20": "自身20日均线", "ma60": "自身60日均线",
}


def indicator_lines(name: str) -> tuple[str, ...]:
    """Return the named output lines of one of the 35 TA-Lib studies."""
    return tuple(INDICATORS[name].labels.split())


def _is_num_target(target: str) -> bool:
    try:
        val = float(target)
    except (TypeError, ValueError):
        return False
    return isfinite(val) and -1e9 <= val <= 1e9


def _validate_params(name: str, params) -> tuple:
    study = INDICATORS[name]
    if params is None or params == () or params == []:
        return study.params
    if not isinstance(params, (list, tuple)) or len(params) != len(study.params):
        raise ValueError(f"{name} 需要 {len(study.params)} 个参数。")
    cleaned = []
    for default, val in zip(study.params, params):
        if isinstance(val, bool):
            raise ValueError("参数不能是布尔值。")
        if isinstance(default, int):
            if not isinstance(val, int) or isinstance(val, bool):
                raise ValueError(f"{name} 周期参数必须是整数。")
            if name in ("STOCH", "STOCHRSI", "BOLL") and default == 0:
                if not (0 <= val <= 8):
                    raise ValueError(f"{name} 平滑类型参数需在 0–8 之间。")
            elif not (1 <= val <= 250):
                raise ValueError(f"{name} 周期参数需在 1–250 之间。")
            cleaned.append(val)
        else:
            if not isinstance(val, (int, float)) or not isfinite(val):
                raise ValueError(f"{name} 浮点参数无效。")
            val = float(val)
            if not (0.0001 <= val <= 100.0):
                raise ValueError(f"{name} 参数超出合理范围。")
            cleaned.append(val)
    if name in ("MA", "EMA") and len(cleaned) >= 2 and not (cleaned[0] < cleaned[-1]):
        raise ValueError(f"{name} 首尾周期需要满足递增。")
    if name == "MACD" and cleaned[0] >= cleaned[1]:
        raise ValueError("MACD 快线周期必须小于慢线周期。")
    if name == "ADOSC" and cleaned[0] >= cleaned[1]:
        raise ValueError("ADOSC 快线周期必须小于慢线周期。")
    if name == "PPO" and cleaned[0] >= cleaned[1]:
        raise ValueError("PPO 快线周期必须小于慢线周期。")
    return tuple(cleaned)


def compute_indicator(df: pd.DataFrame, name: str, params: tuple | None = None) -> dict[str, pd.Series]:
    """Compute one of the 35 TA-Lib studies causally on daily OHLCV DataFrame."""
    import talib as ta

    study = INDICATORS[name]
    p = _validate_params(name, params)
    inputs = {
        "o": df["open"].to_numpy(dtype=float),
        "h": df["high"].to_numpy(dtype=float),
        "l": df["low"].to_numpy(dtype=float),
        "c": df["close"].to_numpy(dtype=float),
        "v": df["volume"].to_numpy(dtype=float),
    }
    x = [inputs[k] for k in study.args]
    if name in ("MA", "EMA"):
        fn = ta.SMA if name == "MA" else ta.EMA
        arrays = tuple(fn(x[0], n) for n in p)
    elif name == "VOL":
        arrays = (x[0], ta.SMA(x[0], p[0]), ta.SMA(x[0], p[1]))
    elif name == "DMI":
        arrays = tuple(fn(*x, *p) for fn in (ta.PLUS_DI, ta.MINUS_DI, ta.ADX))
    elif name == "DONCHIAN":
        hi, lo = ta.MAX(x[0], *p), ta.MIN(x[1], *p)
        arrays = (hi, (hi + lo) / 2, lo)
    elif name == "KDJ":
        raw, _ = ta.STOCHF(*x, p[0], 1, 0)
        k, d = np.full_like(raw, np.nan), np.full_like(raw, np.nan)
        prev_k = prev_d = 50.0
        for i, v in enumerate(raw):
            if isfinite(v):
                prev_k += (v - prev_k) / p[1]
                prev_d += (prev_k - prev_d) / p[2]
                k[i], d[i] = prev_k, prev_d
        arrays = (k, d, 3 * k - 2 * d)
    else:
        res = getattr(ta, "BBANDS" if name == "BOLL" else name)(*x, *p)
        arrays = res if isinstance(res, tuple) else (res,)
    labels = indicator_lines(name)
    return {label: pd.Series(arr, index=df.index, dtype=float)
            for label, arr in zip(labels, arrays)}


@dataclass(frozen=True)
class Condition:
    indicator: str
    line: str
    op: str
    target: str
    params: tuple = ()

    def __post_init__(self):
        if type(self.indicator) is not str or self.indicator not in INDICATORS:
            raise ValueError(f"不支持的指标：{self.indicator}。请从 35 项内置指标中选择。")
        lines = indicator_lines(self.indicator)
        if type(self.line) is not str or (self.line not in lines and self.line not in PRICE_LINES):
            raise ValueError(f"{self.indicator} 不包含数据线：{self.line}。")
        if type(self.op) is not str or self.op not in OPS:
            raise ValueError(f"不支持的比较关系：{self.op}。")
        if type(self.target) is not str or not self.target.strip():
            raise ValueError("对比目标不能为空。")
        valid_prev = {f"prev_{lb}" for lb in lines}
        ok_target = (
            self.target in lines
            or self.target in PRICE_LINES
            or self.target in SELF_MA_TARGETS
            or self.target in valid_prev
            or _is_num_target(self.target)
        )
        if not ok_target:
            raise ValueError(f"{self.indicator} 不支持的对比目标：{self.target}。")
        cleaned = _validate_params(self.indicator, self.params)
        object.__setattr__(self, "params", cleaned)

    def _display_name(self, token: str) -> str:
        if token in LINE_LABELS:
            return LINE_LABELS[token]
        if token.startswith("prev_"):
            return "昨日" + token[5:]
        if self.indicator in ("MA", "EMA") and token in indicator_lines(self.indicator):
            idx = indicator_lines(self.indicator).index(token)
            prefix = "MA" if self.indicator == "MA" else "EMA"
            return f"{prefix}{self.params[idx]}"
        return token

    def describe(self) -> str:
        left = self._display_name(self.line)
        right = self._display_name(self.target)
        if self.line not in PRICE_LINES and self.indicator not in ("MA", "EMA") and left != self.indicator:
            left = f"{self.indicator}.{left}"
        return f"{left} {OPS[self.op]} {right}"

    def min_bars(self) -> int:
        int_params = [x for x in self.params if isinstance(x, int)]
        base = max(int_params, default=14)
        if self.target in SELF_MA_TARGETS:
            base += SELF_MA_TARGETS[self.target]
        if self.indicator in ("MACD", "PPO", "TRIX"):
            base += 15
        return max(base + 2, 5)

    def evaluate(self, df: pd.DataFrame) -> pd.Series:
        series_map = compute_indicator(df, self.indicator, self.params)
        left = df[self.line].astype(float) if self.line in PRICE_LINES else series_map[self.line]
        if self.target in PRICE_LINES:
            right = df[self.target].astype(float)
        elif self.target in series_map:
            right = series_map[self.target]
        elif self.target.startswith("prev_"):
            right = series_map[self.target[5:]].shift(1)
        elif self.target in SELF_MA_TARGETS:
            right = left.rolling(SELF_MA_TARGETS[self.target]).mean()
        else:
            right = pd.Series(float(self.target), index=df.index, dtype=float)
        valid = left.notna() & right.notna()
        if self.op == "gt":
            return (left > right) & valid
        if self.op == "lt":
            return (left < right) & valid
        prev_valid = left.shift(1).notna() & right.shift(1).notna()
        if self.op == "cross_up":
            return (left.shift(1) <= right.shift(1)) & (left > right) & valid & prev_valid
        return (left.shift(1) >= right.shift(1)) & (left < right) & valid & prev_valid

    def to_dict(self) -> dict:
        return {
            "indicator": self.indicator,
            "line": self.line,
            "op": self.op,
            "target": self.target,
            "params": list(self.params),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Condition":
        if not isinstance(data, dict):
            raise ValueError("条件必须是对象。")
        allowed = {"indicator", "line", "op", "target", "params"}
        if set(data) - allowed:
            raise ValueError("条件包含不支持的字段。")
        return cls(
            indicator=data.get("indicator"),
            line=data.get("line"),
            op=data.get("op"),
            target=str(data.get("target")) if isinstance(data.get("target"), (int, float)) and not isinstance(data.get("target"), bool) else data.get("target"),
            params=tuple(data.get("params") or ()),
        )


def _hold(buy: pd.Series, sell: pd.Series) -> pd.Series:
    state = pd.Series(float("nan"), index=buy.index)
    state[buy] = 1.0
    state[sell] = 0.0
    return state.ffill().fillna(0.0)


def _run_plan(df: pd.DataFrame, buy: Condition, sell: Condition, exposure: int) -> pd.Series:
    signal = _hold(buy.evaluate(df), sell.evaluate(df))
    return signal.shift(1).fillna(0.0) * (exposure / 100.0)


@dataclass(frozen=True)
class Plan:
    indicator: str
    buy: Condition
    sell: Condition
    exposure: int = 100

    def __post_init__(self):
        if type(self.indicator) is not str or self.indicator not in INDICATORS:
            raise ValueError(f"不支持的主指标：{self.indicator}。")
        if not isinstance(self.buy, Condition) or not isinstance(self.sell, Condition):
            raise ValueError("买入和卖出条件格式不正确。")
        if type(self.exposure) is not int or not (1 <= self.exposure <= 100):
            raise ValueError("仓位必须是 1–100 之间的整数百分比。")

    @property
    def group(self) -> str:
        return INDICATORS[self.indicator].group

    @property
    def min_bars(self) -> int:
        return max(self.buy.min_bars(), self.sell.min_bars())

    @property
    def ema_periods(self) -> tuple[int, int] | None:
        """If this plan is a pure 100% EMA crossover, return (fast, slow) for workbench transfer."""
        if (self.indicator == "EMA" and self.exposure == 100
                and self.buy.indicator == "EMA" and self.sell.indicator == "EMA"
                and self.buy.params == self.sell.params):
            lines = indicator_lines("EMA")
            if self.buy.line in lines and self.buy.target in lines:
                f = self.buy.params[lines.index(self.buy.line)]
                s = self.buy.params[lines.index(self.buy.target)]
                if f < s:
                    return (f, s)
        return None

    @property
    def name(self) -> str:
        p = self.buy.params
        p_txt = ",".join(str(x) for x in p) if p else ""
        head = f"{self.indicator}({p_txt})" if p_txt else self.indicator
        return f"{head} · {self.exposure}%"

    @property
    def description(self) -> str:
        return f"买入：{self.buy.describe()}；卖出：{self.sell.describe()}。"

    @property
    def function(self):
        return partial(_run_plan, buy=self.buy, sell=self.sell, exposure=self.exposure)

    def to_dict(self) -> dict:
        return {
            "indicator": self.indicator,
            "buy": self.buy.to_dict(),
            "sell": self.sell.to_dict(),
            "exposure": self.exposure,
        }

    def source(self) -> str:
        cfg = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        return f'''# Quant Lab · 35 项 TA-Lib 指标策略（收盘信号于下一交易日开盘生效）
from math import isfinite
import numpy as np
import pandas as pd
import talib as ta

NAME = {self.name!r}
DESCRIPTION = {self.description!r}
CONFIG = {cfg}

_SPECS = {{
    "RSI": ("c", ("RSI",)), "MACD": ("c", ("DIF", "DEA", "柱")),
    "KDJ": ("hlc", ("K", "D", "J")), "STOCH": ("hlc", ("K", "D")),
    "STOCHRSI": ("c", ("K", "D")), "CCI": ("hlc", ("CCI",)),
    "WILLR": ("hlc", ("W%R",)), "ROC": ("c", ("ROC%",)),
    "MOM": ("c", ("MOM",)), "CMO": ("c", ("CMO",)),
    "PPO": ("c", ("PPO%",)), "TRIX": ("c", ("TRIX%",)),
    "ULTOSC": ("hlc", ("UO",)), "MA": ("c", ("MA5", "MA10", "MA20")),
    "EMA": ("c", ("E5", "E10", "E20")), "WMA": ("c", ("WMA",)),
    "DEMA": ("c", ("DEMA",)), "TEMA": ("c", ("TEMA",)),
    "KAMA": ("c", ("KAMA",)), "SAR": ("hl", ("SAR",)),
    "DMI": ("hlc", ("+DI", "−DI", "ADX")), "ADX": ("hlc", ("ADX",)),
    "AROON": ("hl", ("下行", "上行")), "LINEARREG": ("c", ("回归",)),
    "BOLL": ("c", ("上轨", "中轨", "下轨")), "ATR": ("hlc", ("ATR",)),
    "NATR": ("hlc", ("NATR%",)), "TRANGE": ("hlc", ("TR",)),
    "STDDEV": ("c", ("标准差",)), "DONCHIAN": ("hl", ("上轨", "中轨", "下轨")),
    "VOL": ("v", ("股", "MA5", "MA10")), "OBV": ("cv", ("OBV",)),
    "MFI": ("hlcv", ("MFI",)), "AD": ("hlcv", ("AD",)),
    "ADOSC": ("hlcv", ("ADOSC",)),
}}
_SELF_MA = {{"ma5": 5, "ma10": 10, "ma20": 20, "ma60": 60}}
_PRICES = ("close", "open", "high", "low", "volume")


def _compute(df, name, params):
    args, labels = _SPECS[name]
    cols = {{"o": df["open"], "h": df["high"], "l": df["low"], "c": df["close"], "v": df["volume"]}}
    x = [cols[k].to_numpy(dtype=float) for k in args]
    p = tuple(params)
    if name in ("MA", "EMA"):
        fn = ta.SMA if name == "MA" else ta.EMA
        arrays = tuple(fn(x[0], n) for n in p)
    elif name == "VOL":
        arrays = (x[0], ta.SMA(x[0], p[0]), ta.SMA(x[0], p[1]))
    elif name == "DMI":
        arrays = tuple(fn(*x, *p) for fn in (ta.PLUS_DI, ta.MINUS_DI, ta.ADX))
    elif name == "DONCHIAN":
        hi, lo = ta.MAX(x[0], *p), ta.MIN(x[1], *p)
        arrays = (hi, (hi + lo) / 2, lo)
    elif name == "KDJ":
        raw, _ = ta.STOCHF(*x, p[0], 1, 0)
        k, d = np.full_like(raw, np.nan), np.full_like(raw, np.nan)
        pk = pd_ = 50.0
        for i, v in enumerate(raw):
            if isfinite(v):
                pk += (v - pk) / p[1]
                pd_ += (pk - pd_) / p[2]
                k[i], d[i] = pk, pd_
        arrays = (k, d, 3 * k - 2 * d)
    else:
        res = getattr(ta, "BBANDS" if name == "BOLL" else name)(*x, *p)
        arrays = res if isinstance(res, tuple) else (res,)
    return {{lb: pd.Series(arr, index=df.index, dtype=float) for lb, arr in zip(labels, arrays)}}


def _eval_cond(df, cond):
    smap = _compute(df, cond["indicator"], cond["params"])
    line, target, op = cond["line"], cond["target"], cond["op"]
    left = df[line].astype(float) if line in _PRICES else smap[line]
    if target in _PRICES:
        right = df[target].astype(float)
    elif target in smap:
        right = smap[target]
    elif target.startswith("prev_"):
        right = smap[target[5:]].shift(1)
    elif target in _SELF_MA:
        right = left.rolling(_SELF_MA[target]).mean()
    else:
        right = pd.Series(float(target), index=df.index, dtype=float)
    valid = left.notna() & right.notna()
    if op == "gt":
        return (left > right) & valid
    if op == "lt":
        return (left < right) & valid
    pvalid = left.shift(1).notna() & right.shift(1).notna()
    if op == "cross_up":
        return (left.shift(1) <= right.shift(1)) & (left > right) & valid & pvalid
    return (left.shift(1) >= right.shift(1)) & (left < right) & valid & pvalid


def generate_positions(df: pd.DataFrame) -> pd.Series:
    buy = _eval_cond(df, CONFIG["buy"])
    sell = _eval_cond(df, CONFIG["sell"])
    state = pd.Series(float("nan"), index=df.index)
    state[buy] = 1.0
    state[sell] = 0.0
    return state.ffill().fillna(0.0).shift(1).fillna(0.0) * (CONFIG["exposure"] / 100.0)
'''

    def save(self, root) -> Path:
        folder = Path(root) / "agent_strategies"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        slug = self.indicator.lower()
        stem = f"{stamp}-{slug}-{self.exposure}p-{uuid4().hex[:6]}"
        path = folder / f"{stem}.py"
        text = self.source()
        temp = path.with_suffix(".tmp")
        temp.write_text(text, encoding="utf8")
        temp.replace(path)
        write_json(path.with_suffix(".json"), self.to_dict())
        return path


def _p(ind: str, b_line: str, b_op: str, b_tgt: str,
       s_line: str, s_op: str, s_tgt: str,
       params: tuple = (), exposure: int = 50) -> Plan:
    return Plan(
        indicator=ind,
        buy=Condition(ind, b_line, b_op, b_tgt, params),
        sell=Condition(ind, s_line, s_op, s_tgt, params),
        exposure=exposure,
    )


# Default runnable strategy for every one of the 35 TA-Lib studies
PRESETS: dict[str, Plan] = {
    # 动量 (13)
    "RSI": _p("RSI", "RSI", "cross_up", "30", "RSI", "cross_up", "70"),
    "MACD": _p("MACD", "DIF", "cross_up", "DEA", "DIF", "cross_down", "DEA"),
    "KDJ": _p("KDJ", "K", "cross_up", "D", "K", "cross_down", "D"),
    "STOCH": _p("STOCH", "K", "cross_up", "D", "K", "cross_down", "D"),
    "STOCHRSI": _p("STOCHRSI", "K", "cross_up", "D", "K", "cross_down", "D"),
    "CCI": _p("CCI", "CCI", "cross_up", "-100", "CCI", "cross_down", "100"),
    "WILLR": _p("WILLR", "W%R", "cross_up", "-80", "W%R", "cross_down", "-20"),
    "ROC": _p("ROC", "ROC%", "cross_up", "0", "ROC%", "cross_down", "0"),
    "MOM": _p("MOM", "MOM", "cross_up", "0", "MOM", "cross_down", "0"),
    "CMO": _p("CMO", "CMO", "cross_up", "-50", "CMO", "cross_down", "50"),
    "PPO": _p("PPO", "PPO%", "cross_up", "0", "PPO%", "cross_down", "0"),
    "TRIX": _p("TRIX", "TRIX%", "cross_up", "0", "TRIX%", "cross_down", "0"),
    "ULTOSC": _p("ULTOSC", "UO", "cross_up", "30", "UO", "cross_up", "70"),
    # 趋势 (11)
    "MA": _p("MA", "MA5", "gt", "MA20", "MA5", "lt", "MA20", (5, 10, 20), 80),
    "EMA": _p("EMA", "E5", "gt", "E20", "E5", "lt", "E20", (8, 15, 30), 100),
    "WMA": _p("WMA", "close", "cross_up", "WMA", "close", "cross_down", "WMA"),
    "DEMA": _p("DEMA", "close", "cross_up", "DEMA", "close", "cross_down", "DEMA"),
    "TEMA": _p("TEMA", "close", "cross_up", "TEMA", "close", "cross_down", "TEMA"),
    "KAMA": _p("KAMA", "close", "cross_up", "KAMA", "close", "cross_down", "KAMA"),
    "SAR": _p("SAR", "close", "gt", "SAR", "close", "lt", "SAR"),
    "DMI": _p("DMI", "+DI", "cross_up", "−DI", "+DI", "cross_down", "−DI"),
    "ADX": _p("ADX", "ADX", "cross_up", "25", "ADX", "cross_down", "20"),
    "AROON": _p("AROON", "上行", "cross_up", "下行", "上行", "cross_down", "下行"),
    "LINEARREG": _p("LINEARREG", "close", "gt", "回归", "close", "lt", "回归"),
    # 波动 (6)
    "BOLL": _p("BOLL", "close", "lt", "下轨", "close", "gt", "中轨"),
    "ATR": _p("ATR", "ATR", "cross_up", "ma20", "ATR", "cross_down", "ma20"),
    "NATR": _p("NATR", "NATR%", "cross_up", "ma20", "NATR%", "cross_down", "ma20"),
    "TRANGE": _p("TRANGE", "TR", "cross_up", "ma20", "TR", "cross_down", "ma20"),
    "STDDEV": _p("STDDEV", "标准差", "cross_up", "ma20", "标准差", "cross_down", "ma20"),
    "DONCHIAN": _p("DONCHIAN", "close", "gt", "prev_上轨", "close", "lt", "prev_下轨"),
    # 量能 (5)
    "VOL": _p("VOL", "MA5", "cross_up", "MA10", "MA5", "cross_down", "MA10"),
    "OBV": _p("OBV", "OBV", "cross_up", "ma20", "OBV", "cross_down", "ma20"),
    "MFI": _p("MFI", "MFI", "cross_up", "20", "MFI", "cross_down", "80"),
    "AD": _p("AD", "AD", "cross_up", "ma20", "AD", "cross_down", "ma20"),
    "ADOSC": _p("ADOSC", "ADOSC", "cross_up", "0", "ADOSC", "cross_down", "0"),
}


def parse_plan(content: str) -> Plan:
    if not isinstance(content, str) or len(content) > 8192:
        raise ValueError("策略配置为空或过长。")
    try:
        data = json.loads(content)
    except ValueError:
        raise ValueError("策略配置不是有效的 JSON 对象。") from None
    if not isinstance(data, dict):
        raise ValueError("策略配置必须是 JSON 对象。")
    if data.get("indicator") == "unsupported":
        raise ValueError("当前 35 项指标规则还不能表达这个需求，请改用更具体的指标条件。")
    allowed = {"indicator", "buy", "sell", "exposure"}
    if set(data) - allowed:
        raise ValueError("策略配置包含不支持的字段。")
    return Plan(
        indicator=data.get("indicator"),
        buy=Condition.from_dict(data.get("buy")),
        sell=Condition.from_dict(data.get("sell")),
        exposure=data.get("exposure"),
    )


def saved_plans(root):
    folder = Path(root) / "agent_strategies"
    if not folder.is_dir():
        return
    for path in sorted(folder.glob("*.json"), reverse=True):
        if path.stat().st_size <= 8192:
            try:
                yield parse_plan(path.read_text(encoding="utf8"))
            except (OSError, ValueError):
                continue
