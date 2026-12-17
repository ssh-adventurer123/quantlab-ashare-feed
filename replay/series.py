"""Market-local dates and OHLCV aggregation for offline experiments."""
import csv
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from io import StringIO
from itertools import groupby
from pathlib import Path

from .market import FXCM, ROOT, SYNTH, checked_csv, points
from .stocks import SEEDS, is_stock

CN = SEEDS  # Original fixtures remain in their shared directory.
CST = timezone(timedelta(hours=8))
MINUTES = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "20m": 20,
           "30m": 30, "45m": 45, "1h": 60, "2h": 120, "3h": 180, "4h": 240,
           "6h": 360, "8h": 480, "12h": 720}
CNPERIODS = ("1m", "3m", "5m", "10m", "15m", "20m", "30m", "1h", "2h",
             "1d", "1w", "1mo", "1q", "1y")
FXPERIODS = (*MINUTES, "1d", "1w")


def daily_window_start(latest):
    """Inclusive calendar boundary shared by all stocks in a daily snapshot."""
    end = date.fromisoformat(latest)
    year = end.year - 10
    if end.month == 2 and end.day == 29:
        return date(year, 2, 28).isoformat()
    return end.replace(year=year).isoformat()


def cn_folder(root, market):
    base = Path(root) / "market" / "cn"
    if not is_stock(market):
        raise ValueError("无效的 A 股代码")
    return base if market in CN and (base / "manifest.json").exists() else base / "imports" / market


def cn_metadata(root, market):
    from .bulk import daily
    path = cn_folder(root, market) / "manifest.json"
    data = json.loads(path.read_text("utf8")) if path.is_file() else {}
    feeds = {p: data[f"{market}-{p}.csv"] for p in ("1d", "5m", "1m")
             if f"{market}-{p}.csv" in data}
    packed = daily(root, market)
    if packed:
        feeds["1d"] = packed
    return feeds


def periods(market, root=ROOT):
    if not is_stock(market):
        return FXPERIODS
    available = cn_metadata(root, market)
    return tuple(p for p in CNPERIODS if native(p) in available)


def native(period):
    if period not in MINUTES:
        return "1d"
    return "1m" if MINUTES[period] < 5 else "5m"


def limits(market, period, root=ROOT):
    if is_stock(market):
        info = cn_metadata(root, market).get(native(period))
        if info:
            return info["start"], info["end"]
        if market not in CN:
            raise ValueError("该股票暂无所选周期的行情")
    return original_limits(market, period)


def original_limits(market, period):
    if market in CN:
        return {"1m": ("2026-12-07", "2026-12-15"), "5m": ("2026-10-21", "2026-12-15"),
                "1d": ("2018-11-02", "2026-12-15")}[native(period)]
    if market == FXCM:
        return "2026-11-01", "2026-12-11"
    return "2024-01-01", "2024-01-07"


@dataclass(frozen=True)
class Span:
    period: str = "1m"
    start: str = ""
    end: str = ""

    @classmethod
    def default(cls, market):
        return cls("1d" if is_stock(market) else "1m")

    def dates(self, market, root=ROOT):
        lo, hi = limits(market, self.period, root)
        return self.start or lo, self.end or hi

    def validate(self, market, root=ROOT):
        if self.period not in periods(market, root):
            raise ValueError("该市场不支持此周期")
        lo, hi = limits(market, self.period, root)
        a, b = self.dates(market, root)
        for s in (a, b):
            if date.fromisoformat(s).isoformat() != s:
                raise ValueError("请输入有效的日期")
        if not lo <= a <= b <= hi:
            raise ValueError(f"日期必须在 {lo} 至 {hi} 之间，起始日不能晚于结束日")
        return self

    def label(self, market, root=ROOT):
        a, b = self.dates(market, root)
        return f"{self.period}  {a} → {b}"


@dataclass(frozen=True, slots=True)
class Candle:
    time: datetime
    end: datetime
    open: int
    high: int
    low: int
    close: int
    volume: int | None = None
    ask_open: int | None = None
    ask_close: int | None = None


def cn_candles(root, market, period, tail=None):
    from .bulk import daily, read_rows
    folder = cn_folder(root, market)
    base = native(period)
    meta = daily(root, market) if base == "1d" else None
    if meta:
        start = max(0, meta["count"] - tail) if tail else 0
        for i, (ymd, o, h, l, c, v) in enumerate(read_rows(root, market, meta)):
            if i < start:
                continue
            stamp = datetime(ymd // 10000, ymd // 100 % 100, ymd % 100, 9, 30, tzinfo=CST)
            yield Candle(stamp, stamp.replace(hour=15, minute=0), o, h, l, c, v)
        return
    path = folder / f"{market}-{base}.csv"
    info = json.loads((folder / "manifest.json").read_text("utf8"))[path.name]
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != info["sha256"]:
        raise ValueError("A 股数据校验失败")
    rows = csv.reader(StringIO(raw.decode("ascii")))
    next(rows)
    for start, end, *prices in rows:
        yield Candle(datetime.fromisoformat(start), datetime.fromisoformat(end),
                     *map(int, prices))


def fx_candles(root):
    rows = csv.reader(StringIO(checked_csv(root).decode("ascii")))
    next(rows)
    for raw in rows:
        t = datetime.fromisoformat(raw[0])
        yield Candle(t, t + timedelta(minutes=1), *map(points, raw[1:5]),
                     None, points(raw[5]), points(raw[8]))


def synth_candles():
    import numpy as np
    from .tape import COUNT, SEED
    rng = np.random.default_rng(SEED)
    opens = 1.10 + np.cumsum(rng.normal(0, 0.0002, COUNT))
    spread = np.abs(rng.normal(0, 0.0003, COUNT))
    closes = opens + rng.normal(0, 0.00005, COUNT)
    t = datetime(2024, 1, 1, tzinfo=timezone.utc)
    for o, s, c in zip(opens, spread, closes):
        end = t + timedelta(minutes=1)
        yield Candle(t, end, *(round(float(v) * 100000) for v in (o, max(o+s, c), min(o-s, c), c)))
        t = end


def aggregate(rows, period, stock):
    def bucket(bar):
        t = bar.time
        if period == "1y":
            return t.year
        if period == "1q":
            return t.year, (t.month - 1) // 3
        if period == "1mo":
            return t.year, t.month
        if period == "1w":
            return t.isocalendar()[:2]
        if period == "1d":
            return t.date()
        minute = t.hour * 60 + t.minute
        anchor = (570 if minute < 720 else 780) if stock else 0
        return t.date(), anchor, (minute - anchor) // MINUTES[period]

    for _, group in groupby(rows, key=bucket):
        chunk = list(group)
        first, last = chunk[0], chunk[-1]
        if len(chunk) == 1:
            yield first
            continue
        yield Candle(first.time, last.end, first.open, max(b.high for b in chunk),
                     min(b.low for b in chunk), last.close,
                     sum(b.volume for b in chunk) if first.volume is not None else None,
                     first.ask_open, last.ask_close)


def candles(root, market, span):
    start, end = map(date.fromisoformat, span.validate(market, root).dates(market, root))
    if is_stock(market):
        source = cn_candles(root, market, span.period)
    elif market == FXCM:
        source = fx_candles(root)
    elif market == SYNTH:
        source = synth_candles()
    else:
        raise ValueError("未知市场")
    rows = (b for b in source if start <= b.time.date() <= end)
    return list(aggregate(rows, span.period, is_stock(market)))
