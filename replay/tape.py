"""EUR/USD prices use 5 decimals. Equity P&L scales cents by order size."""
from dataclasses import dataclass
from datetime import datetime
from .market import FXCM, ROOT, SYNTH
from .series import Span, Candle, candles
from .stocks import is_stock, quantity

START = 1_000_000
UNITS = 100_000
SEED = 42
COUNT = 10_000


@dataclass(frozen=True, slots=True)
class StrategySpec:
    name: str = "双均线基准"
    fast: int = 10
    slow: int = 20

    def __post_init__(self):
        if (not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 24
                or not self.name.isprintable()):
            raise ValueError("名称请使用 1 至 24 个可显示字符")
        if type(self.fast) is not int or type(self.slow) is not int:
            raise ValueError("周期必须是整数")
        if not 2 <= self.fast < self.slow <= 250:
            raise ValueError("周期应满足 2 ≤ 快线 < 慢线 ≤ 250")

    @property
    def label(self):
        return f"EMA {self.fast}/{self.slow}"


@dataclass(frozen=True, slots=True)
class Fill:
    side: int
    closing: bool
    price: int
    profit: int | None

    @property
    def action(self):
        if self.closing:
            return "平空" if self.side == 1 else "平多"
        return "开多" if self.side == 1 else "开空"


@dataclass(frozen=True, slots=True)
class Frame:
    time: datetime
    close: int
    fast: float
    slow: float
    ready: bool
    position: int
    entry: int
    realized: int
    pnl: int
    drawdown: int
    count: int
    fills: tuple[Fill, ...]
    ask_close: int | None = None


@dataclass(frozen=True)
class Tape:
    frames: tuple[Frame, ...]
    events: tuple[int, ...]
    engine_total: int
    version: str
    spec: StrategySpec = StrategySpec()
    market: str = SYNTH
    span: Span = Span()
    bars: tuple[Candle, ...] = ()
    dataset: str = ""


def build_tape(observations, trades, engine_total, version, spec=StrategySpec(), market=SYNTH, span=Span(), bars=(), dataset=""):
    """Reconstruct the end of each bar from recorded fills, including on_stop."""
    frames, events = [], []
    multiplier = quantity(market) // 100 if is_stock(market) else 1
    position = entry = realized = peak = count = 0
    for i, (stamp, close, fast, slow, ready, *extra) in enumerate(observations):
        ask_close = extra[0] if extra else None
        if market == FXCM and (ask_close is None or ask_close < close):
            raise ValueError("历史行情缺少有效的卖方报价")
        fills = []
        for side, price, closing in trades.get(stamp, ()):
            if closing:
                if position != -side:
                    raise ValueError("平仓方向与当前持仓不一致")
                profit = (price - entry) * position * multiplier
                realized += profit
                position = entry = 0
            else:
                if position:
                    raise ValueError("演示策略不支持叠加持仓")
                position, entry, profit = side, price, None
            fills.append(Fill(side, closing, price, profit))
        if fills:
            events.append(i)
        count += len(fills)
        mark = ask_close if position < 0 and ask_close is not None else close
        pnl = realized + (mark - entry) * position * multiplier
        peak = max(peak, pnl)
        frames.append(Frame(stamp, close, fast, slow, ready, position, entry,
                            realized, pnl, pnl - peak, count, tuple(fills), ask_close))
    if not frames or (position and not is_stock(market)) or count != sum(map(len, trades.values())):
        raise ValueError("成交时间或期末持仓异常，无法生成完整回放")
    expected_cash = START + realized - (position * entry * multiplier if is_stock(market) else 0)
    if expected_cash != engine_total:
        raise ValueError("逐笔重算与引擎期末余额不一致，已停止回放")
    return Tape(tuple(frames), tuple(events), engine_total, version, spec, market, span, tuple(bars), dataset)


def record(spec=StrategySpec(), market=SYNTH, root=ROOT, span=None):
    """Run the selected market and interval through the local backtest engine."""
    from collections import defaultdict
    from decimal import Decimal

    import nautilus_trader as nt
    from nautilus_trader.backtest import BacktestEngine
    from nautilus_trader.common import LogLevel
    from nautilus_trader.config import BacktestEngineConfig, LoggerConfig, StrategyConfig
    from nautilus_trader.execution import MakerTakerFeeModel
    from nautilus_trader.indicators import ExponentialMovingAverage
    from nautilus_trader.model import (
        AccountType, Currency, CurrencyPair, Equity, InstrumentId, Money,
        OmsType, OrderSide, Price, Quantity, QuoteTick, Symbol, Venue,
    )
    from nautilus_trader.trading import Strategy

    span = span or Span.default(market)
    bars = candles(root, market, span)
    if not bars:
        raise ValueError("所选时段没有行情，请改选交易日")
    stock = is_stock(market)
    currency = Currency.from_str("CNY" if stock else "USD")
    venue = Venue("SIM")
    units, decimals = (100, 2) if stock else (UNITS, 5)
    size = quantity(market) if stock else UNITS
    if stock:
        instrument = Equity(
            instrument_id=InstrumentId.from_str(f"{market[2:]}.SIM"), raw_symbol=Symbol(market[2:]),
            currency=currency, price_precision=2, price_increment=Price.from_str("0.01"),
            ts_event=0, ts_init=0, lot_size=Quantity.from_int(size),
        )
    else:
        instrument = CurrencyPair(
            instrument_id=InstrumentId.from_str("EUR/USD.SIM"), raw_symbol=Symbol("EUR/USD"),
            base_currency=Currency.from_str("EUR"), quote_currency=currency, price_precision=5,
            size_precision=0, price_increment=Price.from_str("0.00001"),
            size_increment=Quantity.from_int(1), lot_size=Quantity.from_int(1000),
            margin_init=Decimal("0.03"), margin_maint=Decimal("0.03"), ts_event=0, ts_init=0,
        )
    pair = instrument.id
    data, expected, observations = [], {}, []
    depth = Quantity.from_int(1_000_000)
    for bar in bars:
        start = int(bar.time.timestamp()) * 1_000_000_000
        end = int(bar.end.timestamp()) * 1_000_000_000 - 1
        for ts, bid, ask, closing in ((start, bar.open, bar.ask_open or bar.open, False),
                                      (end, bar.close, bar.ask_close or bar.close, True)):
            data.append(QuoteTick(pair, Price(bid / units, precision=decimals),
                                  Price(ask / units, precision=decimals), depth, depth, ts, ts))
            expected[ts] = bar.time, bid, ask, closing

    class ReplayEMA(Strategy):
        def __init__(self):
            super().__init__(StrategyConfig())
            self.fast = ExponentialMovingAverage(spec.fast)
            self.slow = ExponentialMovingAverage(spec.slow)
            self.pending = None

            self.buy_day = None

        def on_start(self):
            self.subscribe_quotes(pair)

        def on_quote(self, tick):
            stamp, bid, ask, closing = expected[tick.ts_event]
            if not closing:
                if market != SYNTH and self.pending is not None and (stock or len(observations) < len(bars) - 1):
                    self.set_target(self.pending, stamp)
                return
            self.fast.update_raw(bid / units)
            self.slow.update_raw(bid / units)
            ready = self.fast.initialized and self.slow.initialized
            observations.append((stamp, bid, self.fast.value, self.slow.value, ready, ask if market == FXCM else None))
            if ready:
                self.pending = self.fast.value >= self.slow.value

                if market == SYNTH and len(observations) < len(bars):
                    self.set_target(self.pending, stamp)

        def set_target(self, buy, stamp):
            if stock:
                if not buy:
                    if self.portfolio.is_net_long(pair) and self.buy_day < stamp.date():
                        self.close_all_positions(pair)
                    return
                if not self.portfolio.is_net_flat(pair):
                    return
                self.buy_day = stamp.date()
            same_side = self.portfolio.is_net_long(pair) if buy else self.portfolio.is_net_short(pair)
            if same_side:
                return
            if not self.portfolio.is_net_flat(pair):
                self.close_all_positions(pair)
            self.submit_order(self.order_factory.market(
                pair, OrderSide.BUY if buy else OrderSide.SELL,
                instrument.make_qty(Decimal(size)),
            ))

        def on_stop(self):
            if not stock:
                self.close_all_positions(pair)

    engine = BacktestEngine(config=BacktestEngineConfig(
        logging=LoggerConfig(stdout_level=LogLevel.ERROR)))
    try:
        engine.add_venue(
            venue=venue, oms_type=OmsType.NETTING, account_type=AccountType.CASH if stock else AccountType.MARGIN,
            starting_balances=[Money(START, currency)], base_currency=currency,
            default_leverage=Decimal(1),
            fee_model=MakerTakerFeeModel(maker_rate=Decimal(0), taker_rate=Decimal(0)),
        )
        engine.add_instrument(instrument)
        engine.add_data(data)
        engine.add_strategy(ReplayEMA())
        engine.run()
        report = engine.generate_order_fills_report()
        account = engine.generate_account_report(venue=venue)
        trades = defaultdict(list)
        for row in report.itertuples():
            if int(row.filled_qty) != size or row.side not in ("BUY", "SELL"):
                raise ValueError("演示只支持完整成交")
            side = 1 if row.side == "BUY" else -1
            price = round(float(row.avg_px) * units)
            stamp, bid, ask, _ = expected[row.ts_last.value]
            if price != (ask if side == 1 else bid):
                raise ValueError("成交与对应时刻的买卖报价不一致")
            trades[stamp].append((side, price, bool(row.is_reduce_only)))
        if len(observations) != len(bars):
            raise ValueError("引擎未收到全部历史报价")
        from .series import native
        from .bulk import daily
        meta = daily(root, market) if stock and native(span.period) == "1d" else None
        return build_tape(observations, trades, Decimal(str(account.iloc[-1].total)),
                          nt.__version__, spec, market, span, bars, meta["sha256"] if meta else "")
    finally:
        engine.dispose()
