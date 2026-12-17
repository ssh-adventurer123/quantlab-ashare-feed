"""Normalize Sina history, keep complete days, and publish verified local snapshots."""
import csv
import json
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import StringIO
from tempfile import TemporaryDirectory

from .market import ROOT
from .series import CN, CST, Candle, aggregate, cn_folder, daily_window_start, original_limits
from .stocks import fetch
from .workspace import Result, TEMPLATES, write_json
from .tape import record

SCALES = {"1d": 240, "5m": 5, "1m": 1}


def url(code, period):
    return ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
            f"?symbol={code}&scale={SCALES[period]}&ma=no&datalen=1970")


def source_name(code, period):
    return code + ("" if period == "1m" else f"-{SCALES[period]}") + ".json"


def parse(rows, period, lo, hi):
    if not isinstance(rows, list) or not rows:
        raise ValueError("未取得可用行情")
    result = []
    for row in rows:
        if not lo <= row["day"][:10] <= hi:
            continue
        end = datetime.fromisoformat(row["day"]).replace(tzinfo=CST)
        if period == "1d":
            start = end.replace(hour=9, minute=30)
            end = end.replace(hour=15, minute=0)
        else:
            scale = SCALES[period]
            start = end - timedelta(minutes=scale)
            minute = start.hour * 60 + start.minute
            if not (570 <= minute <= 690-scale or 780 <= minute <= 900-scale):
                raise ValueError("分时数据超出交易时段")
        prices = [Decimal(row[k]) * 100 for k in ("open", "high", "low", "close")]
        o, h, l, c = prices
        volume = int(row["volume"])
        if (not 0 < l <= min(o, c) <= max(o, c) <= h or volume < 0
                or any(x != int(x) for x in prices) or (result and result[-1].end > start)):
            raise ValueError("行情价格、成交量或时间顺序异常")
        result.append(Candle(start, end, *map(int, prices), volume))
    if not result:
        raise ValueError("未取得已收盘交易日")
    return result


def reconcile(bars, daily):
    valid, differences, skipped = set(), {}, []
    for bar in aggregate(bars, "1d", True):
        day = bar.time.date()
        ref = daily.get(day)
        if (not ref or bar.time != ref.time or bar.end != ref.end or
                (bar.open, bar.high, bar.low, bar.close) != (ref.open, ref.high, ref.low, ref.close)):
            skipped.append(day.isoformat())
            continue
        valid.add(day)
        if bar.volume != ref.volume:
            differences[day.isoformat()] = bar.volume - ref.volume
    return [b for b in bars if b.time.date() in valid], differences, skipped


def save_feed(folder, code, name, period, raw, bars, manifest):
    dest = StringIO()
    out = csv.writer(dest, lineterminator="\n")
    out.writerow(["open_time", "end_time", "open_fen", "high_fen", "low_fen", "close_fen", "shares"])
    for b in bars:
        out.writerow([b.time.isoformat(), b.end.isoformat(), b.open, b.high, b.low, b.close, b.volume])
    payload = dest.getvalue().encode("ascii")
    filename = f"{code}-{period}.csv"
    (folder / filename).write_bytes(payload)
    days = {b.time.date().isoformat() for b in bars}
    manifest[filename] = dict(name=name, code=code, period=period, url=url(code, period),
                              raw="raw/" + source_name(code, period), source_sha256=sha256(raw).hexdigest(),
                              sha256=sha256(payload).hexdigest(), count=len(bars), days=len(days),
                              start=min(days), end=max(days))
    return manifest[filename]


def build(folder, code, name, manifest, *, pinned=False, download=fetch):
    cutoff = (datetime.now(CST).date() - timedelta(days=1)).isoformat()
    for period in SCALES:
        path = folder / "raw" / source_name(code, period)
        lo, hi = original_limits(code, period) if pinned else (daily_window_start(cutoff), cutoff)
        try:
            raw = path.read_bytes() if pinned else download(url(code, period))
            rows = json.loads(raw)
            bars = parse(rows, period, lo, hi)
            if not pinned:
                recent = [row for row in rows if row["day"][:10] >= lo]
                if len(recent) != len(rows):
                    raw = json.dumps(recent, ensure_ascii=False).encode("utf8")
            if period == "1d":
                daily = {b.time.date(): b for b in bars}
            else:
                bars, differences, skipped = reconcile(bars, daily)
                if not bars or (pinned and skipped):
                    raise ValueError("日内行情与日线不符")
        except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError, AttributeError) as exc:
            if pinned or period == "1d":
                raise ValueError(f"{name} {period} 行情不可用，{exc}") from exc
            manifest[f"{code}-1d.csv"].setdefault("missing", []).append(period)
            continue
        if not pinned:
            path.write_bytes(raw)
        meta = save_feed(folder, code, name, period, raw, bars, manifest)
        if pinned and (meta["start"], meta["end"]) != (lo, hi):
            raise ValueError("数据日期范围不一致")
        if period != "1d":
            meta.update(daily_ohlc_match=True, intraday_minus_daily_shares=differences)
            if skipped:
                meta["excluded_days"] = skipped


def import_stock(root, stock, download=fetch):
    """Never overwrite a cached security, even if a second process finished first."""
    target = cn_folder(root, stock.code)
    if target.exists():
        raise ValueError("本地已有该股票的快照，请检查数据校验状态")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".fetch-") as temp:
        from pathlib import Path
        stage = Path(temp) / stock.code
        (stage / "raw").mkdir(parents=True)
        manifest = {}
        build(stage, stock.code, stock.name, manifest, download=download)
        write_json(stage / "manifest.json", manifest)
        stage.rename(target)


def main():
    folder = ROOT / "market" / "cn"
    manifest = {}
    for code, name in CN.items():
        build(folder, code, name, manifest, pinned=True)
    write_json(folder / "manifest.json", manifest)
    for code in CN:
        examples = [asdict(Result.measure(record(spec, code))) for spec in TEMPLATES]
        write_json(folder / f"{code}-examples.json", examples)


if __name__ == "__main__":
    main()
