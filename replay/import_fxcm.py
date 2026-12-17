"""Build a local-only FXCM snapshot from the six original UTC weekly archives."""
from dataclasses import asdict
from urllib.request import urlopen

from .market import CSV_NAME, DIGEST, FOLDER, FXCM, ROOT, SIZE, SOURCE, normalize
from .tape import record
from .workspace import Result, TEMPLATES, write_json


def main():
    folder = ROOT / FOLDER
    sources = folder / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    for week in range(44, 50):
        path = sources / f"{week}.csv.gz"
        if not path.exists():
            with urlopen(SOURCE.format(week), timeout=35) as response:
                payload = response.read()
            if not payload.startswith(b"\x1f\x8b"):
                raise ValueError(f"第 {week} 周未返回 gzip 数据")
            path.write_bytes(payload)
    data, meta = normalize(folder)
    if meta["sha256"] != DIGEST or meta["bars"] != SIZE:
        raise ValueError("原始文件与已核对的快照不一致，未覆盖行情")
    (folder / CSV_NAME).write_bytes(data)
    write_json(folder / "manifest.json", meta)
    examples = []
    for spec in TEMPLATES:
        result = Result.measure(record(spec, FXCM))
        print(spec.label, result.fills, result.pnl, result.drawdown)
        examples.append(asdict(result))
    write_json(folder / "examples.json", examples)
    print(f"FXCM EUR/USD 1m   {SIZE:,} bars   SHA-256 {DIGEST}")


if __name__ == "__main__":
    main()
