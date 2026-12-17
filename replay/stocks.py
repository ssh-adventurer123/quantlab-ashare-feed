"""Local directory of mainland stocks and keyboard selection state."""
import json
import re
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DIRECTORY_URL = "https://www.cninfo.com.cn/new/data/szse_stock.json"
SEEDS = {"sh600519": "贵州茅台", "sz000001": "平安银行"}
FILTERS = ("全部", "自选", "本地", "沪市", "深市", "北交所")
EXCHANGES = {"sh": "沪市", "sz": "深市", "bj": "北交所"}


def is_stock(code):
    return isinstance(code, str) and bool(re.fullmatch(r"(?:sh6[0-9]{5}|sz[03][0-9]{5}|bj92[0-9]{4})", code))


def quantity(code):
    return 200 if code.startswith("sh688") else 100


@dataclass(frozen=True, slots=True)
class Stock:
    code: str
    name: str
    initials: str = ""

    @property
    def board(self):
        if self.code.startswith("sh688"):
            return "科创板"
        if self.code.startswith("sz3"):
            return "创业板"
        return {"sh": "沪主板", "sz": "深主板", "bj": "北交所"}[self.code[:2]]


def fetch(url):
    request = Request(url, headers={"User-Agent": "QuantLab/1.0"})
    try:
        with urlopen(request, timeout=10) as response:
            payload = response.read(4_000_001)
    except HTTPError as exc:
        raise ValueError(f"数据源返回 HTTP {exc.code}，请稍后重试") from exc
    except (OSError, URLError) as exc:
        raise ValueError("无法连接数据源，请检查网络或使用本地行情") from exc
    if not payload or len(payload) > 4_000_000:
        raise ValueError("数据源响应为空或超出大小限制")
    return payload


def parse_directory(raw):
    # CNINFO puts legacy codes and delistings after the B-share and CDR sections.
    rows = json.loads(raw)["stockList"]
    result = {}
    orgs = set()
    for row in rows:
        if row["category"] != "A股":
            break
        digits = row["code"]
        exchange = {"0": "sz", "3": "sz", "6": "sh", "9": "bj"}.get(digits[:1], "")
        symbol = exchange + digits
        name, initials = row["zwjc"].strip(), row["pinyin"].strip().lower()
        if (not is_stock(symbol) or symbol in result or row["orgId"] in orgs
                or not name or not name.isprintable() or not initials.isascii()
                or not initials.isprintable() or "退" in name):
            raise ValueError("股票名录含异常或重复记录")
        orgs.add(row["orgId"])
        result[symbol] = Stock(symbol, name, initials)
    if (len(result) < 4000 or not set(SEEDS) <= result.keys()
            or {k[:2] for k in result} != EXCHANGES.keys()):
        raise ValueError("股票名录不完整，保留原有名录")
    return result


def refresh_directory(root):
    from .workspace import write_json
    from .series import CST
    raw = fetch(DIRECTORY_URL)
    try:
        entries = parse_directory(raw)
    except (TypeError, KeyError, AttributeError, ValueError) as exc:
        raise ValueError("巨潮名录校验失败，保留原有名录") from exc
    payload = dict(source=DIRECTORY_URL, date=datetime.now(CST).date().isoformat(),
                   sha256=sha256(raw).hexdigest(), data=raw.decode("utf-8"))
    write_json(root / "market/cn/directory.json", payload)
    return entries, payload["date"]


def read_directory(root):
    path = root / "market/cn/directory.json"
    if not path.exists():
        return {code: Stock(code, name, short) for (code, name), short in
                zip(SEEDS.items(), ("gzmt", "payh"))}, ""
    info = json.loads(path.read_text("utf8"))
    raw = info["data"].encode("utf-8")
    if sha256(raw).hexdigest() != info["sha256"]:
        raise ValueError("名录校验失败")
    return parse_directory(raw), info["date"]


class Picker:
    def __init__(self, store):
        self.store = store
        self.query = ""
        self.tab = 0
        self.page_size = 8
        self.update()

    def update(self):
        store = self.store
        self.cursor = 0
        q = self.query.lower().replace(" ", "").replace(".", "")
        if len(q) == 8 and q[-2:] in EXCHANGES:
            q = q[-2:] + q[:6]
        rows = []
        for code, stock in store.stocks.items():
            if self.tab == 1 and code not in store.favorites:
                continue
            if self.tab == 2 and code not in store.catalog:
                continue
            if self.tab >= 3 and EXCHANGES[code[:2]] != FILTERS[self.tab]:
                continue
            keys = (code[2:], code, stock.name.lower(), stock.initials)
            if q and not any(q in key for key in keys):
                continue
            rank = 0 if q in keys else 1 if any(key.startswith(q) for key in keys) else 2
            rows.append((rank, code not in store.favorites, code not in store.catalog,
                         code != store.market, code[2:], code))
        self.matches = [row[-1] for row in sorted(rows)]

    @property
    def selected(self):
        return self.matches[self.cursor] if self.matches else None

    def type_text(self, value):
        self.query = (self.query + "".join(c for c in value if c.isprintable())).strip()[:24]
        self.update()

    def command(self, key, value):
        if key in ("tab", "shift+tab", "filter"):
            self.tab = value if key == "filter" else (self.tab + (1 if key == "tab" else -1)) % len(FILTERS)
            self.update()
        elif key in ("backspace", "ctrl+u", "delete"):
            self.query = self.query[:-1] if key == "backspace" else ""
            self.update()
        elif key in ("up", "down", "pageup", "pagedown", "home", "end"):
            step = {"up": -1, "down": 1, "pageup": -self.page_size, "pagedown": self.page_size,
                    "home": -len(self.matches), "end": len(self.matches)}[key]
            self.cursor = max(0, min(len(self.matches)-1, self.cursor + step))
        elif key in (" ", "space", "favorite"):
            code = value if key == "favorite" else self.selected
            if code:
                previous = self.cursor
                self.store.toggle_favorite(code)
                self.update()
                self.cursor = (self.matches.index(code) if code in self.matches
                               else max(0, min(previous, len(self.matches)-1)))
        elif key in ("enter", "pick"):
            if key == "pick":
                self.cursor = self.matches.index(value)
            if self.selected:
                return self.store.stocks[self.selected]
        elif key == "ctrl+r":
            return "directory"
        elif value and isinstance(value, str):
            self.type_text(value)
