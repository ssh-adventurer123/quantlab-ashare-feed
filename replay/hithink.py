"""HiThink Financial API. Keep authentication and signed download URLs out of packs."""
import json
import os
import zipfile
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import bulk, ths_vault
from .series import CST
from .stocks import DIRECTORY_URL, fetch, is_stock, parse_directory

ADMIN_URL = "https://fuyao.aicubes.cn/admin/"
SNAPSHOT_URL = "https://fuyao.aicubes.cn/api/a-share/prices/snapshot?thscodes="
ENV_KEY = "HITHINK_FINANCE_API_KEY"
ERRORS = {
    2001: "请检查 API Key 是否完整",
    2002: "密钥认证失败，请检查 API Key",
    2003: "密钥无效或没有该接口权限",
    2004: "当前密钥未获此接口授权",
    3001: "未找到该证券，请检查股票代码",
    3002: "行情尚未就绪，请稍后重试",
    4001: "请求频率过高，请稍后重试",
    4040: "日线整包尚未就绪，请稍后重试",
}


class ServiceError(ValueError):
    """Only messages authored locally are safe to display."""


def validate_key(key):
    key = key.strip()
    if not key:
        raise ServiceError("请先输入 API Key，或配置 HITHINK_FINANCE_API_KEY。")
    if len(key) > 1280 or not key.isascii() or not key.isprintable() or " " in key:
        raise ServiceError("API Key 格式异常，请只粘贴密钥本身。")
    return key


def credentials():
    try:
        saved = ths_vault.read()
    except (ValueError, OSError):
        saved = None
    if saved:
        return saved, "Windows 凭据", True
    env = os.environ.get(ENV_KEY, "").strip()
    if env:
        return env, "环境变量", False
    return "", "未配置" if saved is not None else "凭据不可用，可临时输入", False


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open(request):
    return build_opener(NoRedirect()).open(request, timeout=35)


def _api(endpoint, key):
    key = validate_key(key)
    if endpoint != bulk.THS_URL and not endpoint.startswith(SNAPSHOT_URL):
        raise ServiceError("未知的同花顺接口")
    req = Request(endpoint, headers={"X-api-key": key, "Accept": "application/json",
                                     "User-Agent": "QuantLab/1.0"})
    try:
        with _open(req) as response:
            if response.status != 200:
                raise ServiceError("同花顺服务暂时不可用")
            data = response.read(1_000_001)
        if len(data) > 1_000_000:
            raise ServiceError("同花顺响应过大")
        result = json.loads(data, parse_float=Decimal)
    except HTTPError as exc:
        status = exc.code
        exc.close()
        if status in (401, 403):
            raise ServiceError("认证失败，请核对密钥和接口权限") from None
        if status == 429:
            raise ServiceError(ERRORS[4001]) from None
        raise ServiceError(f"同花顺请求失败（HTTP {status}）") from None
    except ServiceError:
        raise
    except (ValueError, OSError, HTTPException, RecursionError):
        raise ServiceError("同花顺连接失败，请检查网络和服务状态。") from None
    if not isinstance(result, dict) or type(result.get("code")) is not int:
        raise ServiceError("同花顺响应格式异常")
    code = result["code"]
    if code:
        raise ServiceError(ERRORS.get(code, "同花顺服务返回错误，请稍后重试") + f"（{code}）")
    if not isinstance(result.get("data"), dict):
        raise ServiceError("同花顺未返回有效数据")
    return result["data"]


def snapshot(key, market):
    code = market if is_stock(market) else "sh600519"
    symbol = code[2:] + "." + code[:2].upper()
    data = _api(SNAPSHOT_URL + symbol, key)
    try:
        item, = data["item"]
        stamp = data["timestamp"]
        if item["thscode"] != symbol or type(stamp) is not int or not 0 < stamp < 4133980800000:
            raise ValueError
        price = item["last_price"]
        if type(price) not in (int, Decimal) or not 0 < price < 10000000:
            raise ValueError
        time = datetime.fromtimestamp(stamp / 1000, CST)
    except (TypeError, KeyError, ValueError, OSError, OverflowError, ArithmeticError):
        raise ServiceError("未取得该股有效快照，请检查标的或稍后重试。") from None
    return f"快照正常   {symbol}   ¥{price:.2f}   {time:%Y-%m-%d %H:%M} 北京时间"


def _download(path, key, progress, stop, *, retries=2, retry_network=False):
    import time as _time
    for attempt in range(retries):
        bulk.check_cancel(stop)
        progress("请求同花顺近 10 年全市场日线", 0, 0)
        signed = _api(bulk.THS_URL, key).get("presigned_url")
        try:
            if not isinstance(signed, str) or len(signed) > 16384:
                raise ValueError
            parts = urlsplit(signed)
            if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                    or parts.port not in (None, 443) or parts.fragment):
                raise ValueError
            # The storage service authenticates with its own signature, never our API key.
            bulk.check_cancel(stop)
            with _open(Request(signed)) as response:
                if response.status != 200:
                    raise ServiceError("同花顺文件下载失败")
                expected = int(response.headers.get("Content-Length", 0))
                with path.open("wb") as dest:
                    bulk.stream(response, dest, expected, progress, stop)
            return
        except HTTPError as exc:
            exc.close()
            if exc.code == 403 and attempt < retries - 1:
                continue
            raise ServiceError("同花顺整包下载失败，请稍后重试。") from None
        except ServiceError:
            raise
        except (OSError, HTTPException):
            bulk.check_cancel(stop)
            if retry_network and attempt < retries - 1:
                _time.sleep(3 * (attempt + 1))
                continue
            raise ServiceError("同花顺下载异常，请检查网络、磁盘空间及整包权限。") from None
        except (ValueError, OverflowError):
            bulk.check_cancel(stop)
            raise ServiceError("同花顺下载异常，请检查网络、磁盘空间及整包权限。") from None


def _directory(root):
    """Prefer today's list. When CNINFO is unavailable use a verified local copy."""
    try:
        directory = fetch(DIRECTORY_URL)
        parse_directory(directory)
        return directory, datetime.now(CST).date().isoformat()
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        pass
    if (root / bulk.PACK).exists():
        with zipfile.ZipFile(root / bulk.PACK) as archive:
            _, index = bulk.header(archive)
            return bulk.get_member(archive, "directory.json", 4_000_000), index["date"]
    path = root / "market/cn/directory.json"
    if path.exists():
        local = json.loads(path.read_bytes())
        data = local["data"].encode("utf8")
        if sha256(data).hexdigest() == local["sha256"]:
            return data, local["date"]
    raise ServiceError("巨潮名录暂时不可用，请先在股票池按 Ctrl+R 更新名录。")


_QUERY = """
    SELECT thscode, currency, "interval", adjusted, date_ms,
           strftime(make_timestamp_ms(CAST(date_ms AS BIGINT) + 28800000), '%Y%m%d')::INTEGER AS day,
           open_price, high_price, low_price, close_price, volume
    FROM read_parquet(?)
    ORDER BY thscode, date_ms
"""


def _feeds(db, path, symbols, cutoff, stop):
    """Stream sorted groups across chunk boundaries without loading the entire market."""
    import numpy as np
    cursor = db.execute(_QUERY, [str(path)])
    current, buf = None, bytearray()
    while True:
        bulk.check_cancel(stop)
        chunk = cursor.fetch_df_chunk(32)
        if chunk.empty:
            break
        chunk = chunk[chunk["thscode"].isin(symbols)]
        if chunk.empty:
            continue
        if (chunk.isna().any().any() or (chunk["currency"] != "CNY").any()
                or (chunk["interval"] != "1d").any() or (chunk["adjusted"] != "none").any()
                or ((chunk["date_ms"] + 28800000) % 86400000 != 0).any()):
            raise ServiceError("同花顺日线的币种、周期、复权方式、日期或字段不符合约定")
        chunk = chunk[chunk["day"] <= cutoff]
        if chunk.empty:
            continue
        prices = chunk[["open_price", "high_price", "low_price", "close_price"]].to_numpy(dtype="float64") * 100
        cents = np.rint(prices)
        volume = chunk["volume"].to_numpy(dtype="float64")
        if (not np.isfinite(prices).all() or (np.abs(prices - cents) > 0.0001).any()
                or (cents <= 0).any() or (cents > 4294967295).any()
                or not np.isfinite(volume).all() or (volume != np.floor(volume)).any()
                or (volume < 0).any() or (volume >= 2**53).any()):
            raise ServiceError("同花顺价格或成交量异常，已停止导入")
        rows = np.empty((len(chunk), 6), dtype="<u8")
        rows[:, 0], rows[:, 1:5], rows[:, 5] = chunk["day"], cents, volume
        codes = chunk["thscode"].to_numpy()
        ends = [*(np.flatnonzero(codes[1:] != codes[:-1]) + 1), len(codes)]
        begin = 0
        for end in ends:
            code = symbols[codes[begin]]
            if current is not None and code != current:
                yield current, bytes(buf)
                buf.clear()
            current = code
            buf.extend(rows[begin:end].tobytes())
            if len(buf) > bulk.MAX_ROWS * bulk.THS_ROW.size:
                raise ServiceError("单股日线条数异常")
            begin = end
    if current:
        yield current, bytes(buf)


def convert(path, target, directory, stamp, progress=bulk.silent, stop=None):
    try:
        import duckdb
    except ImportError:
        raise ServiceError("缺少 DuckDB，请安装项目依赖。") from None
    stocks = parse_directory(directory)
    symbols = {c[2:] + "." + c[:2].upper(): c for c in stocks}
    now = datetime.now(CST)
    end = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    cutoff = int(end.strftime("%Y%m%d"))
    entries = {}
    progress("整理同花顺全市场日线", 0, len(stocks))
    config = {"threads": "2", "memory_limit": "768MB", "temp_directory": str(path.parent / "sort")}
    try:
        with duckdb.connect(config=config) as db, zipfile.ZipFile(
                target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as out:
            # Textual owns the terminal. Only its progress callback should draw here.
            db.execute("SET enable_progress_bar_print = false")
            for code, raw in _feeds(db, path, symbols, cutoff, stop):
                bulk.check_cancel(stop)
                _, meta = bulk.normalize(raw, code, cutoff, False, "THS")
                out.writestr(code + ".bin", raw)
                entries[code] = meta
                if len(entries) % 50 == 0:
                    progress("转换同花顺日线", len(entries), len(stocks))
            bulk.write_index(out, directory, stamp, stocks, entries, "THS")
    except duckdb.Error:
        raise ServiceError("同花顺 Parquet 文件解析失败，请检查整包格式和磁盘空间。") from None


def stage_market(root, target, key, progress, stop):
    parquet = target.with_name("daily.parquet")
    _download(parquet, key, progress, stop)
    bulk.check_cancel(stop)
    progress("核对巨潮 A 股名录", 0, 0)
    directory, stamp = _directory(root)
    bulk.check_cancel(stop)
    convert(parquet, target, directory, stamp, progress, stop)
