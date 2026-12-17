"""File-backed EMA configurations, run summaries and exact local replays."""
import gzip
import json
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from .market import CSV_NAME, FOLDER, FXCM, ROOT, SIZE, SYNTH, preview
from .player import SPEEDS
from .series import CN, Candle, Span, cn_candles, cn_metadata, native
from .bulk import installed, PACK
from .stocks import Stock, is_stock, read_directory
from .tape import COUNT, StrategySpec, Tape, build_tape

EXAMPLES = Path(__file__).with_name("examples.json")
TEMPLATES = (StrategySpec(), StrategySpec("短周期交叉", 5, 15), StrategySpec("长周期交叉", 20, 60))


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(f".{uuid4().hex}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def read_spec(path):
    path = Path(path)
    if path.suffix.lower() != ".json" or not path.is_file():
        raise ValueError("请选择本机的 .json 配置文件")
    if path.stat().st_size > 16384:
        raise ValueError("配置文件不能超过 16 KB")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("请检查 JSON 格式和 UTF-8 编码") from None
    if not isinstance(data, dict) or set(data) != {"name", "fast", "slow"}:
        raise ValueError("配置中应包含且只包含 name、fast、slow")
    return StrategySpec(**data)


@dataclass(frozen=True)
class Result:
    spec: StrategySpec
    pnl: int
    drawdown: int
    fills: int
    curve: list[int]
    engine: str
    created: str = ""
    key: str = ""
    market: str = SYNTH
    span: Span = Span()
    count: int = 0
    dataset: str = ""

    @classmethod
    def measure(cls, tape: Tape, created="", key=""):
        frames = tape.frames
        # Display samples only. The metrics above always use every bar.
        curve = [frames[round(i * (len(frames) - 1) / 239)].pnl for i in range(240)]
        return cls(tape.spec, frames[-1].pnl, min(f.drawdown for f in frames),
                   frames[-1].count, curve, tape.version, created, key, tape.market, tape.span,
                   0 if not is_stock(tape.market) and tape.span == Span() else len(frames), tape.dataset)

    @classmethod
    def decode(cls, raw, root=ROOT):
        result = cls(**{**raw, "spec": StrategySpec(**raw["spec"]), "span": Span(**raw.get("span", {}))})
        result.span.validate(result.market, root)
        if ((result.market not in (SYNTH, FXCM) and not is_stock(result.market)) or type(result.count) is not int
                or not isinstance(result.curve, list) or len(result.curve) != 240
                or any(type(v) is not int for v in [*result.curve, result.pnl,
                                                    result.drawdown, result.fills])
                or any(not isinstance(s, str) for s in [result.engine, result.created, result.key])):
            raise ValueError("实验摘要损坏")
        return result


def save_frames(path, tape):
    rows = [[f.time.isoformat(), f.close, f.fast, f.slow, f.ready,
             [[fill.side, fill.price, fill.closing] for fill in f.fills], f.ask_close]
            for f in tape.frames]
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=2) as stream:
        prices = [[b.end.isoformat(), b.open, b.high, b.low, b.volume, b.ask_open] for b in tape.bars]
        json.dump([int(tape.engine_total), rows, prices, asdict(tape.span), tape.market], stream,
                  separators=(",", ":"))


def load_frames(root, result):
    path = root / "runs" / (result.key + ".json.gz")
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        balance, rows, *more = json.load(stream)
    bars, trades = [], {}
    for stamp, close, fast, slow, ready, fills, *ask in rows:
        when = datetime.fromisoformat(stamp)
        bars.append((when, close, fast, slow, ready, *ask))
        if fills:
            trades[when] = fills
    prices = []
    if more:
        values, span, market = more
        if market != result.market or Span(**span) != result.span or len(values) != len(bars):
            raise ValueError("行情快照与摘要不一致")
        prices = [Candle(b[0], datetime.fromisoformat(end), o, h, l, b[1], v, ao, b[5])
                  for b, (end, o, h, l, v, ao) in zip(bars, values)]
    tape = build_tape(bars, trades, balance, result.engine, result.spec, result.market, result.span, prices, result.dataset)
    count = result.count or (SIZE if result.market == FXCM else COUNT)
    if len(bars) != count or Result.measure(tape, result.created, result.key) != result:
        raise ValueError("回放与实验摘要不一致")
    return tape


class Workspace:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.specs = []
        self.all_runs = []
        self.catalog = {}
        self.errors = []
        self.spans = {}
        self.favorites = set()
        self.feeds = {}
        self._preview = {}
        try:
            self.stocks, self.directory_date = read_directory(self.root)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.stocks = {k: Stock(k, v) for k, v in CN.items()}
            self.directory_date = ""
            self.errors.append("股票名录，按 S 后 Ctrl+R 重试")
        try:
            packed_stocks, self.pack = installed(self.root)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, zipfile.BadZipFile):
            packed_stocks, self.pack = {}, {}
            self.errors.append("全市场日线包，请按 U 重新导入")
        if self.pack and self.pack["date"] >= self.directory_date:
            self.stocks, self.directory_date = packed_stocks.copy(), self.pack["date"]
        saved = self.root / "favorites.json"
        if saved.exists():
            try:
                codes = json.loads(saved.read_text("utf8"))
                if not isinstance(codes, list) or not all(is_stock(k) for k in codes):
                    raise ValueError
                self.favorites = set(codes)
            except (OSError, ValueError):
                self.errors.append("favorites.json")
        for code in CN:
            directory = self.root / "market" / "cn"
            if not (directory / f"{code}-examples.json").exists():
                continue
            try:
                rows = json.loads((directory / f"{code}-examples.json").read_text("utf8"))
                sample = [Result.decode(r) for r in rows]
                if len(sample) != 3 or any(r.market != code or r.span != Span("1d") for r in sample):
                    raise ValueError("样例不匹配")
                for period in ("1m", "5m", "1d"):
                    next(cn_candles(self.root, code, period))
                self.feeds[code] = cn_metadata(self.root, code)
                self.catalog[code] = sample
            except (OSError, ValueError, TypeError, KeyError, StopIteration):
                self.errors.append(code + " 行情校验失败")
        for path in sorted((self.root / "market/cn/imports").glob("*/manifest.json")):
            code = path.parent.name
            if is_stock(code) and code not in self.feeds:
                try:
                    self.register_stock(code)
                except (OSError, ValueError, TypeError, KeyError, StopIteration, AttributeError):
                    self.errors.append(code + " 行情校验失败")
        if self.pack:
            stocks = self.pack["feeds"]
            for code in dict.fromkeys([*CN, *sorted(stocks, key=lambda k: k[2:])]):
                if code in stocks:
                    self.stocks.setdefault(code, packed_stocks[code])
                    self.feeds.setdefault(code, {})["1d"] = stocks[code]
                    self.catalog.setdefault(code, [])
            examples = (self.root / PACK).with_name("examples.json")
            if examples.exists():
                try:
                    for code, items in json.loads(examples.read_text("utf8")).items():
                        if code in stocks:
                            self.catalog[code] = [Result.decode(r, self.root) for r in items if r["market"] == code]
                except (OSError, ValueError, KeyError, TypeError):
                    self.errors.append("全市场示例")
        if not self.feeds:
            folder = self.root / FOLDER
            if (folder / CSV_NAME).is_file() or (folder / "examples.json").exists():
                try:
                    self.fx_prices = preview(self.root)
                    entries = json.loads((folder / "examples.json").read_text("utf-8"))
                    examples = [Result.decode(row) for row in entries]
                    if ([item.spec for item in examples] != list(TEMPLATES)
                            or any(item.market != FXCM or item.key for item in examples)):
                        raise ValueError("FXCM 示例与行情不匹配")
                    self.catalog[FXCM] = examples
                except (OSError, ValueError, TypeError, KeyError):
                    self.errors.append("FXCM 行情或样例校验失败")
            self.catalog[SYNTH] = [Result.decode(row) for row in json.loads(EXAMPLES.read_text("utf-8"))]
        self.market = next(iter(self.catalog))
        self.speed = SPEEDS.index(4)
        self.warmup = False
        for path in sorted((self.root / "strategies").glob("*.json"), reverse=True):
            try:
                self.specs.append(read_spec(path))
            except (OSError, ValueError):
                self.errors.append(path.name)
        self.specs.extend(TEMPLATES)
        for path in sorted((self.root / "runs").glob("*.json"), reverse=True):
            try:
                row = Result.decode(json.loads(path.read_text("utf-8")), self.root)
                if not row.key or path.stem != row.key:
                    raise ValueError("无效的实验编号")
                self.all_runs.append(row)
            except (OSError, ValueError, KeyError, TypeError):
                self.errors.append(path.name)
        settings = self.root / "settings.json"
        if settings.exists():
            try:
                config = json.loads(settings.read_text("utf-8"))
                self.speed = SPEEDS.index(config["speed"])
                self.warmup = config["warmup"] is True
                for market, values in config.get("spans", {}).items():
                    if market in self.catalog:
                        self.spans[market] = Span(**values).validate(market, self.root)
                choice = config.get("market", self.market)
                if choice in self.catalog:
                    self.market = choice
                elif choice not in (FXCM, SYNTH):
                    self.errors.append("行情来源不可用")
            except (OSError, ValueError, TypeError, KeyError):
                self.errors.append(settings.name)

    def register_stock(self, code):
        feeds = cn_metadata(self.root, code)
        daily = feeds["1d"]
        for period, meta in feeds.items():
            if meta["code"] != code or meta["period"] != period or not meta["count"]:
                raise ValueError("行情清单与股票不一致")
            next(cn_candles(self.root, code, period))
        self.stocks.setdefault(code, Stock(code, daily.get("name", code.upper())))
        self.feeds[code] = feeds
        self.catalog.setdefault(code, [])

    def toggle_favorite(self, code):
        if code not in self.stocks:
            raise ValueError("该股票不在当前名录")
        codes = self.favorites ^ {code}
        write_json(self.root / "favorites.json", sorted(codes))
        self.favorites = codes

    def recent_bars(self, code):
        if code not in self._preview:
            self._preview[code] = list(cn_candles(self.root, code, "1d", tail=60))[-60:]
        return self._preview[code]

    def name(self, market):
        if is_stock(market):
            return self.stocks[market].name if market in self.stocks else market.upper()
        return "FXCM 历史" if market == FXCM else "合成行情"

    @property
    def historical(self):
        return self.market == FXCM

    @property
    def stock(self):
        return is_stock(self.market)

    @property
    def span(self):
        return self.spans.get(self.market, Span.default(self.market))

    @property
    def history(self):
        return [r for r in self.all_runs if r.market == self.market]

    @property
    def dataset(self):
        if native(self.span.period) == "1d":
            return self.pack.get("feeds", {}).get(self.market, {}).get("sha256", "")
        return ""

    @property
    def runs(self):
        return [r for r in self.history if r.span == self.span and r.dataset == self.dataset]

    @property
    def examples(self):
        return [r for r in self.catalog[self.market] if r.span == self.span and r.dataset == self.dataset]

    @property
    def results(self):
        return self.runs + self.examples

    def settings(self, speed, warmup, market=None, span=None):
        selected = market or self.market
        if selected not in self.catalog:
            raise ValueError("当前行情不可用")
        spans = self.spans.copy()
        if span is not None:
            spans[selected] = span.validate(selected, self.root)
        write_json(self.root / "settings.json",
                   {"speed": SPEEDS[speed], "warmup": warmup, "market": selected,
                    "spans": {k: asdict(v) for k, v in spans.items()}})
        self.spans = spans
        self.market = selected
        self.speed, self.warmup = speed, warmup

    def remember(self, spec):
        if spec not in self.specs:
            stem = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            write_json(self.root / "strategies" / f"{stem}.json", asdict(spec))
            self.specs.insert(0, spec)
        return self.specs.index(spec)

    def save_run(self, tape):
        now = datetime.now()
        key = now.strftime("%Y%m%d-%H%M%S-%f-") + uuid4().hex[:6]
        result = Result.measure(tape, now.strftime("%Y-%m-%d %H:%M:%S"), key)
        folder = self.root / "runs"
        folder.mkdir(parents=True, exist_ok=True)
        save_frames(folder / f"{key}.json.gz", tape)
        write_json(folder / f"{key}.json", asdict(result))
        self.all_runs.insert(0, result)
        return result
