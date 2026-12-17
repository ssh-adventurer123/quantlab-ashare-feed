"""Terminal quant dashboard (herdr-style TUI) connected to NautilusTrader.

No Docker, no browser: a Textual TUI in your terminal. The NautilusTrader
backtest engine runs in a worker thread and replays bars at watchable speed;
the strategy pushes a state snapshot per bar into a queue, and the TUI polls
the queue and redraws. Same pattern works later for sandbox/live: swap the
engine, keep the dashboard.

Run (in D:\\quant\\nautilus-lab, Windows Terminal recommended):
    .venv\\Scripts\\python.exe tui_dashboard.py
Keys: q quit, space pause/resume replay, +/- replay speed.
"""
import queue
import sys
import threading
import time
from decimal import Decimal

import numpy as np
import pandas as pd

from nautilus_trader.backtest import BacktestEngine
from nautilus_trader.common import LogLevel
from nautilus_trader.config import BacktestEngineConfig, LoggerConfig, StrategyConfig
from nautilus_trader.execution import MakerTakerFeeModel
from nautilus_trader.indicators import ExponentialMovingAverage
from nautilus_trader.model import (
    AccountType, Bar, BarType, Currency, CurrencyPair, InstrumentId, Money,
    OmsType, OrderSide, Price, Quantity, Symbol, Venue,
)
from nautilus_trader.trading import Strategy

# Shared state between engine thread and TUI
SNAPSHOTS: "queue.Queue[dict]" = queue.Queue(maxsize=2000)
CONTROL = {"paused": False, "delay": 0.02, "done": False}  # delay s/bar


class EMACrossConfig(StrategyConfig):
    def __init__(self, *, instrument_id, bar_type, trade_size,
                 fast_ema_period=10, slow_ema_period=20, **_kw):
        super().__init__()
        self.instrument_id = instrument_id
        self.bar_type = bar_type
        self.trade_size = trade_size
        self.fast_ema_period = fast_ema_period
        self.slow_ema_period = slow_ema_period


class EMACross(Strategy):
    """Same EMA-cross as quickstart_ema.py, plus per-bar state snapshots."""

    def __init__(self, config):
        super().__init__(config)
        self.fast_ema = ExponentialMovingAverage(config.fast_ema_period)
        self.slow_ema = ExponentialMovingAverage(config.slow_ema_period)
        self.bar_count = 0
        self.trades = 0
        self.side = 0            # +1 long, -1 short, 0 flat
        self.entry = 0.0
        self.realized = 0.0      # approx USD, zero-fee sim

    def on_start(self):
        self.register_indicator_for_bars(self.config.bar_type, self.fast_ema)
        self.register_indicator_for_bars(self.config.bar_type, self.slow_ema)
        self.subscribe_bars(self.config.bar_type)

    def _open(self, side, price):
        self.side, self.entry = side, price
        self.trades += 1
        order = self.order_factory.market(
            self.config.instrument_id,
            OrderSide.BUY if side > 0 else OrderSide.SELL,
            self.cache.instrument(self.config.instrument_id).make_qty(
                self.config.trade_size),
        )
        self.submit_order(order)

    def _close(self, price):
        self.realized += (price - self.entry) * self.side * float(self.config.trade_size)
        self.side = 0
        self.close_all_positions(self.config.instrument_id)

    def on_bar(self, bar: Bar):
        while CONTROL["paused"]:
            time.sleep(0.05)
        if CONTROL["delay"]:
            time.sleep(CONTROL["delay"])
        self.bar_count += 1
        close = float(bar.close)
        event = ""
        if self.indicators_initialized():
            want = 1 if self.fast_ema.value >= self.slow_ema.value else -1
            if want != self.side:
                if self.side != 0:
                    self._close(close)
                self._open(want, close)
                event = f"{'BUY' if want > 0 else 'SELL'} 100000 @ {close:.5f}"
        unreal = (close - self.entry) * self.side * float(self.config.trade_size) if self.side else 0.0
        snap = {
            "time": pd.Timestamp(bar.ts_event, unit="ns", tz="UTC").strftime("%m-%d %H:%M"),
            "bar": self.bar_count, "close": close,
            "fast": self.fast_ema.value, "slow": self.slow_ema.value,
            "side": self.side, "entry": self.entry, "trades": self.trades,
            "equity": 1_000_000 + self.realized + unreal,
            "realized": self.realized, "unreal": unreal, "event": event,
        }
        try:
            SNAPSHOTS.put_nowait(snap)
        except queue.Full:  # drop oldest, dashboard only needs the latest
            try:
                SNAPSHOTS.get_nowait()
                SNAPSHOTS.put_nowait(snap)
            except queue.Empty:
                pass

    def on_stop(self):
        self.close_all_positions(self.config.instrument_id)


def run_engine():
    EUR, USD = Currency.from_str("EUR"), Currency.from_str("USD")
    eurusd = CurrencyPair(
        instrument_id=InstrumentId.from_str("EUR/USD.SIM"),
        raw_symbol=Symbol("EUR/USD"), base_currency=EUR, quote_currency=USD,
        price_precision=5, size_precision=0,
        price_increment=Price.from_str("0.00001"),
        size_increment=Quantity.from_int(1), ts_event=0, ts_init=0,
        lot_size=Quantity.from_int(1_000),
        margin_init=Decimal("0.03"), margin_maint=Decimal("0.03"),
    )
    rng = np.random.default_rng(42)
    n = 10_000
    price = 1.10 + np.cumsum(rng.normal(0, 0.0002, n))
    spread = np.abs(rng.normal(0, 0.0003, n))
    df = pd.DataFrame(
        {"open": price, "high": price + spread, "low": price - spread,
         "close": price + rng.normal(0, 0.00005, n)},
        index=pd.date_range("2024-01-01", periods=n, freq="1min", tz="UTC"),
    )
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    bar_type = BarType.from_str("EUR/USD.SIM-1-MINUTE-LAST-EXTERNAL")
    bars = [
        Bar(bar_type=bar_type,
            open=Price(r.open, precision=5), high=Price(r.high, precision=5),
            low=Price(r.low, precision=5), close=Price(r.close, precision=5),
            volume=Quantity.from_int(1_000_000),
            ts_event=int(ts.value), ts_init=int(ts.value))
        for ts, r in df.iterrows()
    ]
    engine = BacktestEngine(config=BacktestEngineConfig(
        logging=LoggerConfig(stdout_level=LogLevel.ERROR)))
    engine.add_venue(venue=Venue("SIM"), oms_type=OmsType.NETTING,
                     account_type=AccountType.MARGIN,
                     starting_balances=[Money(1_000_000, USD)],
                     base_currency=USD, default_leverage=Decimal(1),
                     fee_model=MakerTakerFeeModel(maker_rate=Decimal(0),
                                                  taker_rate=Decimal(0)))
    engine.add_instrument(eurusd)
    engine.add_data(bars)
    engine.add_strategy(EMACross(EMACrossConfig(
        instrument_id=eurusd.id, bar_type=bar_type, trade_size=Decimal(100000))))
    engine.run()
    engine.dispose()
    CONTROL["done"] = True


# ---------------------------------------------------------------- TUI ----
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Header, RichLog, Sparkline, Static


class QuantTUI(App):
    CSS = """
    Screen { layout: vertical; }
    #main { height: 1fr; }
    #sidebar { width: 34; border: solid $accent; padding: 1; }
    #center { width: 1fr; }
    #price-panel { height: 11; border: solid $accent; padding: 1; }
    #equity-panel { height: 9; border: solid $success; padding: 1; }
    #price-spark { height: 6; }
    #equity-spark { height: 4; }
    #log { height: 1fr; border: solid $warning; }
    .title { text-style: bold; color: $accent; }
    """
    BINDINGS = [("q", "quit", "Quit"), ("space", "pause", "Pause/Resume"),
                ("plus", "faster", "Faster"), ("minus", "slower", "Slower")]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="main"):
            with Vertical(id="sidebar"):
                yield Static("STRATEGY", classes="title")
                yield Static("EMA Cross 10/20\nEUR/USD.SIM  1m bars", id="strat")
                yield Static("\nACCOUNT", classes="title")
                yield Static("waiting for bars...", id="account")
                yield Static("\nPOSITION", classes="title")
                yield Static("FLAT", id="position")
            with Vertical(id="center"):
                with Vertical(id="price-panel"):
                    yield Static("PRICE  (close)", classes="title")
                    yield Sparkline([], id="price-spark")
                    yield Static("", id="price-line")
                with Vertical(id="equity-panel"):
                    yield Static("EQUITY  (USD)", classes="title")
                    yield Sparkline([], id="equity-spark")
                    yield Static("", id="equity-line")
                yield RichLog(id="log", max_lines=200)
        yield Footer()

    def on_mount(self):
        self.title = "NautilusTrader Quant TUI"
        self.prices, self.equities = [], []
        threading.Thread(target=run_engine, daemon=True).start()
        self.set_interval(0.1, self.poll)

    def poll(self):
        latest = None
        while True:
            try:
                snap = SNAPSHOTS.get_nowait()
            except queue.Empty:
                break
            latest = snap
            self.prices.append(snap["close"])
            self.equities.append(snap["equity"])
            if snap["event"]:
                self.query_one("#log", RichLog).write(
                    f"[{snap['time']}] {snap['event']}   equity {snap['equity']:,.0f}")
        if latest is None:
            if CONTROL["done"]:
                self.query_one("#account", Static).update("replay finished - press q")
            return
        s = latest
        self.query_one("#price-spark", Sparkline).data = self.prices[-160:]
        self.query_one("#equity-spark", Sparkline).data = self.equities[-160:]
        self.query_one("#price-line", Static).update(
            f"{s['time']}  bar {s['bar']}/10000  close {s['close']:.5f}  "
            f"EMA10 {s['fast']:.5f}  EMA20 {s['slow']:.5f}")
        pnl = s["equity"] - 1_000_000
        self.query_one("#equity-line", Static).update(
            f"equity {s['equity']:,.2f}   PnL {pnl:+,.2f}   trades {s['trades']}")
        self.query_one("#account", Static).update(
            f"balance  1,000,000 USD\nrealized {s['realized']:+,.2f}\n"
            f"unreal.  {s['unreal']:+,.2f}")
        side = {1: "LONG 100000", -1: "SHORT 100000", 0: "FLAT"}[s["side"]]
        self.query_one("#position", Static).update(
            f"{side}\nentry {s['entry']:.5f}" if s["side"] else "FLAT")

    def action_pause(self):
        CONTROL["paused"] = not CONTROL["paused"]
        self.query_one("#log", RichLog).write(
            "paused" if CONTROL["paused"] else "resumed")

    def action_faster(self):
        CONTROL["delay"] = max(0.0, CONTROL["delay"] / 2)

    def action_slower(self):
        CONTROL["delay"] = min(0.5, CONTROL["delay"] * 2 or 0.01)


if __name__ == "__main__":
    if "--selftest" in sys.argv:  # headless check: engine + snapshots only
        CONTROL["delay"] = 0
        run_engine()
        snaps = []
        while not SNAPSHOTS.empty():
            snaps.append(SNAPSHOTS.get())
        last = snaps[-1]
        print(f"SELFTEST OK snapshots={len(snaps)} trades={last['trades']} "
              f"final_equity={last['equity']:.2f}")
    else:
        QuantTUI().run()
