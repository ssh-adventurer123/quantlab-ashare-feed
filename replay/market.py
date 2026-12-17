"""Pinned FXCM weekly bid/ask candles for local EUR/USD playback."""
import csv
import gzip
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "workspace"
FOLDER = Path("market/fxcm/eurusd-2026-11")
CSV_NAME = "EURUSD-m1-20261101-20261211.csv"
SOURCE = "https://candledata.fxcorporate.com/m1/EURUSD/2026/{}.csv.gz"
COLUMNS = ["DateTime", "BidOpen", "BidHigh", "BidLow", "BidClose",
           "AskOpen", "AskHigh", "AskLow", "AskClose"]
SYNTH = "synthetic-v1"
DIGEST = "0989a9b0d799c90f31a25175b976158564e26b435dac50cf2ba0e6d788715ba9"
FXCM = "fxcm-eurusd-m1-" + DIGEST
SIZE = 43_031


def points(value):
    scaled = Decimal(value) * 100_000
    if not scaled.is_finite() or scaled <= 0 or scaled != int(scaled):
        raise ValueError("报价必须是正数，最多五位小数")
    return int(scaled)


def normalize(folder):
    """Validate each quote, keep gaps, and normalize timestamps to UTC ISO 8601."""
    files, gaps = [], []
    buffer = StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["time_utc", *COLUMNS[1:]])
    first = previous = None
    count = 0
    for week in range(44, 50):
        payload = (folder / "sources" / f"{week}.csv.gz").read_bytes()
        raw = csv.reader(StringIO(gzip.decompress(payload).decode("utf-8-sig")))
        if next(raw) != COLUMNS:
            raise ValueError(f"第 {week} 周字段不匹配")
        start = count
        for row in raw:
            stamp = datetime.strptime(row[0], "%m/%d/%Y %H:%M:%S.%f").replace(tzinfo=timezone.utc)
            if stamp.second or stamp.microsecond or (previous and stamp <= previous):
                raise ValueError(f"行情时间戳重复或顺序错误 {stamp}")
            if previous and (stamp - previous).total_seconds() > 60:
                gaps.append([previous.isoformat(), stamp.isoformat(),
                             int((stamp - previous).total_seconds() / 60) - 1])
            first = first or stamp
            previous = stamp
            prices = list(map(points, row[1:]))
            if len(prices) != 8 or any(a < b for a, b in zip(prices[4:], prices[:4])):
                raise ValueError(f"买卖报价异常 {stamp}")
            for o, h, l, c in [prices[:4], prices[4:]]:
                if not l <= min(o, c) <= max(o, c) <= h:
                    raise ValueError(f"OHLC 异常 {stamp}")
            writer.writerow([stamp.isoformat(), *row[1:]])
            count += 1
        files.append({"url": SOURCE.format(week), "sha256": sha256(payload).hexdigest(),
                      "bars": count - start})
    data = buffer.getvalue().encode("ascii")
    meta = {"source": "FXCM", "instrument": "EUR/USD", "period": "1m",
            "from_utc": first.isoformat(), "to_utc": previous.isoformat(),
            "bars": count, "sha256": sha256(data).hexdigest(), "files": files,
            "gaps_after_before_missing_minutes": gaps}
    return data, meta


def checked_csv(root):
    data = (Path(root) / FOLDER / CSV_NAME).read_bytes()
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("FXCM 行情文件校验失败，请检查本地数据")
    return data


def preview(root):
    rows = checked_csv(root).splitlines()[1:]
    return [points(rows[round(i * (SIZE - 1) / 479)].split(b",")[4].decode("ascii"))
            for i in range(480)]


def read_quotes(root):
    reader = csv.reader(StringIO(checked_csv(root).decode("ascii")))
    next(reader)
    rows = [(datetime.fromisoformat(r[0]), points(r[1]), points(r[5]),
             points(r[4]), points(r[8])) for r in reader]
    if len(rows) != SIZE:
        raise ValueError("FXCM 行情数量异常")
    return rows
