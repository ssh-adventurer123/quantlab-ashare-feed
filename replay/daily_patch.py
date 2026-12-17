"""Developer-published A-share daily incremental patches & zero-key client sync.

Developer workflow (runs after 16:00 CST with HiThink API key):
  1. Fetch latest full A-share daily pack via HiThink (or compare two .qlpack files).
  2. Emit tiny per-day incremental .qlpatch files (~150 KB each) + latest.json feed index.
  3. Upload the feed folder to any static host (OSS / COS / R2 / GitHub Releases).

Beginner client workflow (zero API key):
  1. Fetch latest.json from the configured feed URL (HTTPS or local folder).
  2. Download only missing .qlpatch files after the local pack's latest date.
  3. Verify SHA-256, merge rows into local ashares.qlpack atomically, trim to 10-year window.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
import zipfile

import numpy as np

from . import bulk
from .series import CST, daily_window_start
from .stocks import parse_directory

PATCH_FORMAT = "quantlab-cn-patch-v1"
FEED_FORMAT = "quantlab-cn-feed-v1"
ENV_FEED_URL = "QUANTLAB_FEED_URL"
DEFAULT_FEED_URL = "https://github.com/ssh-adventurer123/quantlab-ashare-feed/releases/download/ashare-daily-feed/"
MAX_FEED_BYTES = 1_000_000
MAX_PATCH_BYTES = 20_000_000
ROW_STRUCT = bulk.THS_ROW  # <6Q: day, open_c, high_c, low_c, close_c, volume


def _load_pack_rows(archive: zipfile.ZipFile, code: str, source: str) -> np.ndarray:
    row, dtype = bulk.layout(source)
    raw = bulk.get_member(archive, code + ".bin", bulk.MAX_ROWS * row.size)
    arr = np.frombuffer(raw, dtype=dtype).reshape(-1, 6)
    return arr.astype("<u8", copy=False)


def create_patch(new_pack: Path, after_date: str, target_patch: Path,
                 *, progress=bulk.silent, stop=None) -> dict:
    """Build a compact .qlpatch containing all rows strictly newer than after_date."""
    new_pack = Path(new_pack)
    target_patch = Path(target_patch)
    after_int = int(after_date.replace("-", ""))
    with zipfile.ZipFile(new_pack) as archive:
        stocks, index = bulk.header(archive)
        latest = index["latest"]
        if latest <= after_date:
            raise ValueError(f"新行情日期 {latest} 不晚于基线日期 {after_date}，无需生成补丁。")
        source = "THS" if index["format"] == bulk.THS_FORMAT else "TDX"
        directory = bulk.get_member(archive, "directory.json", 4_000_000)
        buf = bytearray()
        stock_count = 0
        row_count = 0
        feeds = index["feeds"]
        n = len(feeds)
        for i, (code, meta) in enumerate(feeds.items(), 1):
            bulk.check_cancel(stop)
            if meta["end"] <= after_date:
                continue
            arr = _load_pack_rows(archive, code, source)
            delta = arr[arr[:, 0] > after_int]
            if not len(delta):
                continue
            code_bytes = code.encode("ascii")
            buf.append(len(code_bytes))
            buf.extend(code_bytes)
            buf.extend(struct.pack("<I", len(delta)))
            buf.extend(delta.astype("<u8", copy=False).tobytes())
            stock_count += 1
            row_count += len(delta)
            if i % 200 == 0 or i == n:
                progress("提取每日增量日线", i, n)
        if not row_count:
            raise ValueError("未找到新增交易日数据。")
        rows_bytes = bytes(buf)
        meta_doc = {
            "format": PATCH_FORMAT,
            "date": latest,
            "from_date": after_date,
            "source": source,
            "directory_date": index["date"],
            "directory_sha256": sha256(directory).hexdigest(),
            "stock_count": stock_count,
            "row_count": row_count,
            "rows_sha256": sha256(rows_bytes).hexdigest(),
        }
        target_patch.parent.mkdir(parents=True, exist_ok=True)
        temp = target_patch.with_suffix(".tmp")
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as out:
            out.writestr("patch.json", json.dumps(meta_doc, ensure_ascii=False).encode("utf8"))
            out.writestr("directory.json", directory)
            out.writestr("rows.bin", rows_bytes)
        temp.replace(target_patch)
        digest = sha256(target_patch.read_bytes()).hexdigest()
        return {
            "date": latest,
            "from_date": after_date,
            "file": target_patch.name,
            "size": target_patch.stat().st_size,
            "sha256": digest,
            "stock_count": stock_count,
            "row_count": row_count,
        }


def read_patch(patch_path: Path) -> tuple[dict, bytes, dict[str, np.ndarray]]:
    """Verify and parse a .qlpatch file into (meta, directory_bytes, {code: rows_u8})."""
    with zipfile.ZipFile(patch_path) as zf:
        meta = json.loads(bulk.get_member(zf, "patch.json", 256_000))
        if meta.get("format") != PATCH_FORMAT:
            raise ValueError("补丁格式不受支持。")
        directory = bulk.get_member(zf, "directory.json", 4_000_000)
        if sha256(directory).hexdigest() != meta.get("directory_sha256"):
            raise ValueError("补丁名录校验失败。")
        parse_directory(directory)
        raw = bulk.get_member(zf, "rows.bin", MAX_PATCH_BYTES)
        if sha256(raw).hexdigest() != meta.get("rows_sha256"):
            raise ValueError("补丁行情校验失败。")
    pos = 0
    total = len(raw)
    rows_by_code: dict[str, np.ndarray] = {}
    parsed_rows = 0
    while pos < total:
        code_len = raw[pos]
        pos += 1
        if code_len <= 0 or pos + code_len + 4 > total:
            raise ValueError("补丁二进制结构损坏。")
        code = raw[pos:pos + code_len].decode("ascii")
        pos += code_len
        count, = struct.unpack_from("<I", raw, pos)
        pos += 4
        byte_len = count * ROW_STRUCT.size
        if count <= 0 or pos + byte_len > total:
            raise ValueError(f"补丁中 {code} 行数异常。")
        arr = np.frombuffer(raw, dtype="<u8", count=count * 6, offset=pos).reshape(count, 6).copy()
        rows_by_code[code] = arr
        parsed_rows += count
        pos += byte_len
    if parsed_rows != meta.get("row_count") or len(rows_by_code) != meta.get("stock_count"):
        raise ValueError("补丁条数与清单不一致。")
    return meta, directory, rows_by_code


def apply_patches(root: Path, patch_paths: list[Path],
                  *, progress=bulk.silent, stop=None) -> tuple[dict, dict]:
    """Merge one or more .qlpatch files into local ashares.qlpack atomically."""
    root = Path(root)
    target = root / bulk.PACK
    if not target.is_file():
        raise ValueError("本地还没有 A 股基线日线包，请先导入基线包或同步一次全市场日线。")
    if not patch_paths:
        return bulk.installed(root)

    # Parse all patches in chronological order
    merged_delta: dict[str, list[np.ndarray]] = {}
    latest_dir = None
    latest_dir_date = None
    max_patch_date = ""
    for p in patch_paths:
        bulk.check_cancel(stop)
        meta, directory, rows_by_code = read_patch(Path(p))
        if meta["date"] >= max_patch_date:
            max_patch_date = meta["date"]
            latest_dir = directory
            latest_dir_date = meta["directory_date"]
        for code, arr in rows_by_code.items():
            merged_delta.setdefault(code, []).append(arr)

    with TemporaryDirectory(dir=target.parent, prefix=".patch-") as scratch:
        staged = Path(scratch) / "merged.qlpack"
        with zipfile.ZipFile(target) as base_arc:
            base_stocks, base_index = bulk.header(base_arc)
            base_source = "THS" if base_index["format"] == bulk.THS_FORMAT else "TDX"
            if max_patch_date <= base_index["latest"]:
                return base_stocks, base_index
            directory = latest_dir or bulk.get_member(base_arc, "directory.json", 4_000_000)
            dir_date = latest_dir_date or base_index["date"]
            stocks = parse_directory(directory)
            # Upgrade merged pack to THS v2 (<6Q) so volumes never overflow uint32
            out_source = "THS"
            cutoff = int(max(max_patch_date, datetime.now(CST).date().isoformat()).replace("-", ""))
            window_start = daily_window_start(max_patch_date)
            lower = int(window_start.replace("-", ""))

            all_codes = sorted((set(base_index["feeds"]) | set(merged_delta)) & set(stocks))
            entries = {}
            with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as out:
                for i, code in enumerate(all_codes, 1):
                    bulk.check_cancel(stop)
                    parts = []
                    if code in base_index["feeds"]:
                        parts.append(_load_pack_rows(base_arc, code, base_source))
                    if code in merged_delta:
                        parts.extend(merged_delta[code])
                    combined = np.concatenate(parts, axis=0) if len(parts) > 1 else parts[0]
                    # Deduplicate by day keeping the latest patch's value, sort ascending, trim 10y
                    order = np.argsort(combined[:, 0], kind="mergesort")
                    combined = combined[order]
                    _, last_idx = np.unique(combined[:, 0][::-1], return_index=True)
                    keep = len(combined) - 1 - last_idx
                    keep.sort()
                    combined = combined[keep]
                    combined = combined[combined[:, 0] >= lower]
                    if not len(combined):
                        continue
                    raw = combined.astype("<u8", copy=False).tobytes()
                    data, meta = bulk.normalize(raw, code, cutoff, False, out_source)
                    out.writestr(code + ".bin", data)
                    entries[code] = meta
                    if i % 200 == 0 or i == len(all_codes):
                        progress("合并每日增量行情", i, len(all_codes))
                bulk.write_index(out, directory, dir_date, stocks, entries, out_source)

        stocks, recent = bulk.verify(staged, progress, stop)
        staged.replace(target)
        bulk.cached_header.cache_clear()
        bulk.report(target.parent, stocks, recent)
        bulk.update_examples(root, progress)
        return stocks, recent


def publish_from_parquet(out_dir: Path, parquet_path: Path, directory: bytes, dir_date: str,
                         *, baseline_pack: Path | None = None, baseline_date: str = "",
                         flat: bool = False, progress=bulk.silent, stop=None) -> dict:
    """Fast path: query ONLY rows with day > prev_latest directly from Parquet via DuckDB."""
    import duckdb
    from datetime import timedelta

    out_dir = Path(out_dir)
    patches_dir = out_dir if flat else (out_dir / "patches")
    patches_dir.mkdir(parents=True, exist_ok=True)
    feed_file = out_dir / "latest.json"

    if feed_file.is_file():
        feed = json.loads(feed_file.read_text(encoding="utf8"))
        prev_latest = feed["latest"]
        patches = list(feed.get("patches", []))
        baseline_info = feed.get("baseline")
    elif baseline_pack is not None:
        with zipfile.ZipFile(baseline_pack) as zf:
            _, base_index = bulk.header(zf)
        prev_latest = base_index["latest"]
        patches = []
        baseline_info = {
            "date": prev_latest,
            "file": Path(baseline_pack).name,
            "sha256": sha256(Path(baseline_pack).read_bytes()).hexdigest(),
        }
    elif baseline_date:
        prev_latest = baseline_date.strip()
        patches = []
        baseline_info = {"date": prev_latest}
    else:
        raise ValueError("首次发布请提供基线包（--baseline）或基线日期（--baseline-date）。")

    stocks = parse_directory(directory)
    symbols = {c[2:] + "." + c[:2].upper(): c for c in stocks}
    after_int = int(prev_latest.replace("-", ""))
    now = datetime.now(CST)
    cutoff_date = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    cutoff_int = int(cutoff_date.strftime("%Y%m%d"))

    progress("从 Parquet 直接筛选新增交易日", 0, 0)
    query = """
        SELECT thscode, currency, "interval", adjusted,
               strftime(make_timestamp_ms(CAST(date_ms AS BIGINT) + 28800000), '%Y%m%d')::INTEGER AS day,
               open_price, high_price, low_price, close_price, volume
        FROM read_parquet(?)
        WHERE strftime(make_timestamp_ms(CAST(date_ms AS BIGINT) + 28800000), '%Y%m%d')::INTEGER > ?
          AND strftime(make_timestamp_ms(CAST(date_ms AS BIGINT) + 28800000), '%Y%m%d')::INTEGER <= ?
        ORDER BY thscode, date_ms
    """
    with duckdb.connect(config={"threads": "2", "memory_limit": "768MB"}) as db:
        db.execute("SET enable_progress_bar_print = false")
        df = db.execute(query, [str(parquet_path), after_int, cutoff_int]).fetchdf()

    if not df.empty:
        df = df[df["thscode"].isin(symbols)]
    if df.empty:
        return {
            "format": FEED_FORMAT,
            "market": "ashare",
            "latest": prev_latest,
            "updated_at": datetime.now(CST).isoformat(timespec="seconds"),
            "baseline": baseline_info,
            "patches": patches,
            "status": "up_to_date",
        }

    if (df.isna().any().any() or (df["currency"] != "CNY").any()
            or (df["interval"] != "1d").any() or (df["adjusted"] != "none").any()):
        raise ValueError("同花顺新增日线字段校验失败。")

    prices = df[["open_price", "high_price", "low_price", "close_price"]].to_numpy(dtype="float64") * 100
    cents = np.rint(prices)
    vol = df["volume"].to_numpy(dtype="float64")
    if (not np.isfinite(prices).all() or (np.abs(prices - cents) > 0.0001).any()
            or (cents <= 0).any() or (cents > 4294967295).any()
            or not np.isfinite(vol).all() or (vol != np.floor(vol)).any()
            or (vol < 0).any() or (vol >= 2**53).any()):
        raise ValueError("同花顺新增日线价格或成交量异常。")

    rows_all = np.empty((len(df), 6), dtype="<u8")
    rows_all[:, 0] = df["day"].to_numpy(dtype="<u8")
    rows_all[:, 1:5] = cents.astype("<u8")
    rows_all[:, 5] = vol.astype("<u8")
    codes = df["thscode"].to_numpy()
    ends = [*(np.flatnonzero(codes[1:] != codes[:-1]) + 1), len(codes)]

    new_latest_int = int(rows_all[:, 0].max())
    new_latest = bulk.day_string(new_latest_int)

    buf = bytearray()
    stock_count = 0
    latest_day_stocks = 0
    row_count = 0
    begin = 0
    for end in ends:
        bulk.check_cancel(stop)
        code = symbols[codes[begin]]
        sub = rows_all[begin:end]
        # Validate row-level OHLC & ordering via bulk.normalize
        bulk.normalize(sub.tobytes(), code, cutoff_int, False, "THS")
        code_bytes = code.encode("ascii")
        buf.append(len(code_bytes))
        buf.extend(code_bytes)
        buf.extend(struct.pack("<I", len(sub)))
        buf.extend(sub.tobytes())
        stock_count += 1
        row_count += len(sub)
        if int(sub[-1, 0]) == new_latest_int:
            latest_day_stocks += 1
        begin = end

    if latest_day_stocks < len(stocks) * 0.90:
        raise ValueError(f"当日日线覆盖过低（{latest_day_stocks}/{len(stocks)}），可能尚未生成完毕，已中止发布。")

    rows_bytes = bytes(buf)
    patch_name = f"ashare-{new_latest}.qlpatch"
    target_patch = patches_dir / patch_name
    meta_doc = {
        "format": PATCH_FORMAT,
        "date": new_latest,
        "from_date": prev_latest,
        "source": "THS",
        "directory_date": dir_date,
        "directory_sha256": sha256(directory).hexdigest(),
        "stock_count": stock_count,
        "row_count": row_count,
        "rows_sha256": sha256(rows_bytes).hexdigest(),
    }
    temp = target_patch.with_suffix(".tmp")
    with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as out:
        out.writestr("patch.json", json.dumps(meta_doc, ensure_ascii=False).encode("utf8"))
        out.writestr("directory.json", directory)
        out.writestr("rows.bin", rows_bytes)
    temp.replace(target_patch)

    info = {
        "date": new_latest,
        "from_date": prev_latest,
        "file": patch_name if flat else f"patches/{patch_name}",
        "size": target_patch.stat().st_size,
        "sha256": sha256(target_patch.read_bytes()).hexdigest(),
        "stock_count": stock_count,
        "row_count": row_count,
    }
    patches = [p for p in patches if p.get("date") != new_latest]
    patches.append(info)
    patches.sort(key=lambda x: x["date"])

    doc = {
        "format": FEED_FORMAT,
        "market": "ashare",
        "latest": new_latest,
        "updated_at": datetime.now(CST).isoformat(timespec="seconds"),
        "baseline": baseline_info,
        "patches": patches,
    }
    tmp_feed = feed_file.with_suffix(".tmp")
    tmp_feed.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf8")
    tmp_feed.replace(feed_file)
    return doc


def publish_feed(out_dir: Path, new_pack: Path, *, baseline_pack: Path | None = None,
                 baseline_date: str = "", flat: bool = False,
                 progress=bulk.silent, stop=None) -> dict:
    """Update a static feed directory with latest.json and a new daily .qlpatch."""
    out_dir = Path(out_dir)
    patches_dir = out_dir if flat else (out_dir / "patches")
    patches_dir.mkdir(parents=True, exist_ok=True)
    feed_file = out_dir / "latest.json"

    with zipfile.ZipFile(new_pack) as zf:
        _, new_index = bulk.header(zf)
    new_latest = new_index["latest"]

    if feed_file.is_file():
        feed = json.loads(feed_file.read_text(encoding="utf8"))
        prev_latest = feed["latest"]
        patches = list(feed.get("patches", []))
        baseline_info = feed.get("baseline")
    elif baseline_pack is not None:
        with zipfile.ZipFile(baseline_pack) as zf:
            _, base_index = bulk.header(zf)
        prev_latest = base_index["latest"]
        patches = []
        baseline_info = {
            "date": prev_latest,
            "file": Path(baseline_pack).name,
            "sha256": sha256(Path(baseline_pack).read_bytes()).hexdigest(),
        }
    elif baseline_date:
        prev_latest = baseline_date.strip()
        patches = []
        baseline_info = {"date": prev_latest}
    else:
        raise ValueError("首次发布请提供基线包（--baseline）或基线日期（--baseline-date）。")

    if new_latest <= prev_latest:
        return {
            "format": FEED_FORMAT,
            "market": "ashare",
            "latest": prev_latest,
            "updated_at": datetime.now(CST).isoformat(timespec="seconds"),
            "baseline": baseline_info,
            "patches": patches,
            "status": "up_to_date",
        }

    patch_name = f"ashare-{new_latest}.qlpatch"
    info = create_patch(new_pack, prev_latest, patches_dir / patch_name, progress=progress, stop=stop)
    info["file"] = patch_name if flat else f"patches/{patch_name}"
    patches = [p for p in patches if p.get("date") != new_latest]
    patches.append(info)
    patches.sort(key=lambda x: x["date"])

    doc = {
        "format": FEED_FORMAT,
        "market": "ashare",
        "latest": new_latest,
        "updated_at": datetime.now(CST).isoformat(timespec="seconds"),
        "baseline": baseline_info,
        "patches": patches,
    }
    temp = feed_file.with_suffix(".tmp")
    temp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf8")
    temp.replace(feed_file)
    return doc


def _read_resource(location: str, rel: str, limit: int) -> bytes:
    loc = location.strip()
    if not loc:
        raise ValueError("尚未配置每日行情更新源（feed_url）。")
    parts = urlsplit(loc)
    if parts.scheme in ("http", "https"):
        base = loc if loc.endswith("/") else loc + "/"
        url = urljoin(base, rel)
        req = Request(url, headers={"User-Agent": "QuantLab/1.0"})
        try:
            with urlopen(req, timeout=30) as resp:
                data = resp.read(limit + 1)
        except (HTTPError, URLError, OSError) as exc:
            raise ValueError(f"无法连接行情更新源：{exc}") from None
        if len(data) > limit:
            raise ValueError("下载的更新文件过大。")
        return data
    base_dir = Path(loc)
    target = (base_dir / rel).resolve()
    if not str(target).startswith(str(base_dir.resolve())):
        raise ValueError("更新文件路径越界。")
    if not target.is_file():
        raise ValueError(f"找不到更新文件：{rel}")
    data = target.read_bytes()
    if len(data) > limit:
        raise ValueError("更新文件过大。")
    return data


def configured_feed_url(root: Path) -> str:
    env = os.environ.get(ENV_FEED_URL, "").strip()
    if env:
        return env
    settings = Path(root) / "settings.json"
    if settings.is_file():
        try:
            data = json.loads(settings.read_text(encoding="utf8"))
            url = data.get("feed_url", "")
            if isinstance(url, str) and url.strip():
                return url.strip()
        except (OSError, ValueError, TypeError):
            pass
    default_local = Path(root).parent / "dist" / "feed"
    if (default_local / "latest.json").is_file():
        return str(default_local)
    return DEFAULT_FEED_URL


def sync_from_feed(root: Path, feed_url: str | None = None,
                   *, progress=bulk.silent, stop=None) -> tuple[bool, str]:
    """Client one-click sync: fetch latest.json and apply only missing daily patches."""
    root = Path(root)
    loc = (feed_url or configured_feed_url(root)).strip()
    if not loc:
        raise ValueError("未配置每日行情分发源。请在设置或 QUANTLAB_FEED_URL 中指定 latest.json 所在目录/网址。")
    _, current = bulk.installed(root)
    if not current:
        raise ValueError("本地尚未安装 A 股基线日线包，请先导入基线包。")
    local_latest = current["latest"]

    progress("检查每日行情更新", 0, 0)
    raw_feed = _read_resource(loc, "latest.json", MAX_FEED_BYTES)
    try:
        feed = json.loads(raw_feed.decode("utf8"))
    except (UnicodeDecodeError, ValueError):
        raise ValueError("latest.json 格式异常。") from None
    if feed.get("format") != FEED_FORMAT:
        raise ValueError("行情更新清单格式不受支持。")
    remote_latest = feed.get("latest", "")
    if remote_latest <= local_latest:
        return False, f"已是最新行情（截至 {local_latest}）"

    needed = [p for p in feed.get("patches", []) if p.get("date", "") > local_latest]
    needed.sort(key=lambda x: x["date"])
    if not needed:
        raise ValueError(f"更新源最新日期为 {remote_latest}，但缺少对应增量补丁。")
    # Ensure patch chain covers local_latest without gaps
    if needed[0].get("from_date", "") > local_latest:
        raise ValueError(f"本地数据（{local_latest}）过旧，增量链起点为 {needed[0]['from_date']}，请重新导入最新基线包。")

    with TemporaryDirectory(prefix="ql-sync-") as tmp:
        downloaded = []
        total_kb = sum(int(p.get("size", 0)) for p in needed) / 1024
        for idx, item in enumerate(needed, 1):
            bulk.check_cancel(stop)
            progress(f"下载增量补丁 ({idx}/{len(needed)}, {total_kb:.0f} KB)", idx, len(needed))
            blob = _read_resource(loc, item["file"], MAX_PATCH_BYTES)
            if sha256(blob).hexdigest() != item.get("sha256"):
                raise ValueError(f"补丁 {item['date']} SHA-256 校验失败，已中止更新。")
            dest = Path(tmp) / Path(item["file"]).name
            dest.write_bytes(blob)
            downloaded.append(dest)
        _, updated = apply_patches(root, downloaded, progress=progress, stop=stop)
        return True, f"已增量更新至 {updated['latest']}（共拉取 {len(needed)} 个补丁，约 {total_kb:.0f} KB）"
