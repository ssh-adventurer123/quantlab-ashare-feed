"""Unified NautilusTrader 2.0 A-share daily target-position backtest engine.

Replaces the separate pure-Python simulation loop so that all 35-indicator
strategies run through the exact same NautilusTrader BacktestEngine with:
  - Custom AShareFeeModel (0.025% commission min 5 CNY + 0.05% sell stamp tax)
  - Realistic open-price slippage via QuoteTick bid/ask spread (±0.1%)
  - A-share T+1 lot tracking, board price limits (±10%/±20%/±30%), lot rounding
  - Final cash cross-verification against NautilusTrader's own account ledger
"""
from __future__ import annotations

from decimal import Decimal
import numpy as np
import pandas as pd

START_CASH = 1_000_000.0
COMMISSION = 0.00025
MIN_COMMISSION = 5.0
STAMP_TAX = 0.0005
SLIPPAGE = 0.001
REBALANCE_BAND = 0.02


def limit_pct(code: str) -> float:
    raw = code[2:] if len(code) == 8 and code[:2].lower() in ("sh", "sz", "bj") else code
    if raw.startswith(("300", "301", "688", "689")):
        return 0.20
    if raw.startswith(("8", "4", "92")):
        return 0.30
    return 0.10


def lot_size_for(code: str) -> int:
    raw = code[2:] if len(code) == 8 and code[:2].lower() in ("sh", "sz", "bj") else code
    return 200 if raw.startswith("688") else 100


def run_backtest(
    code: str,
    target_positions: pd.Series,
    df: pd.DataFrame,
    *,
    starting_cash: float = START_CASH,
    curve: list[float] | None = None,
    snapshots: list[dict] | None = None,
) -> dict:
    """Execute a target-position series (0..1) through NautilusTrader BacktestEngine."""
    import nautilus_trader as nt
    from nautilus_trader.backtest import BacktestEngine
    from nautilus_trader.common import LogLevel
    from nautilus_trader.config import BacktestEngineConfig, LoggerConfig, StrategyConfig
    from nautilus_trader.execution import FeeModel
    from nautilus_trader.model import (
        AccountType,
        Currency,
        Equity,
        InstrumentId,
        Money,
        OmsType,
        OrderSide,
        Price,
        Quantity,
        QuoteTick,
        Symbol,
        Venue,
    )
    from nautilus_trader.trading import Strategy

    raw_code = code[2:] if len(code) == 8 and code[:2].lower() in ("sh", "sz", "bj") else code
    target = pd.Series(np.asarray(target_positions, dtype=float), index=df.index).fillna(0.0).clip(0.0, 1.0)
    lim = limit_pct(raw_code)
    lot = lot_size_for(raw_code)
    cny = Currency.from_str("CNY")
    venue = Venue("SIM")
    instrument = Equity(
        instrument_id=InstrumentId.from_str(f"{raw_code}.SIM"),
        raw_symbol=Symbol(raw_code),
        currency=cny,
        price_precision=4,
        price_increment=Price.from_str("0.0001"),
        ts_event=0,
        ts_init=0,
        lot_size=Quantity.from_int(lot),
    )
    inst_id = instrument.id

    class AShareFeeModel(FeeModel):
        def get_commission(self, order, fill_qty, fill_px, inst):
            notional = float(fill_qty) * float(fill_px)
            fee = max(MIN_COMMISSION, notional * COMMISSION)
            if order.side == OrderSide.SELL:
                fee += notional * STAMP_TAX
            return Money(round(fee, 2), inst.quote_currency)

    # Build QuoteTicks: each day has an open tick (with ±SLIPPAGE bid/ask) and a close valuation tick
    depth = Quantity.from_int(100_000_000)
    ticks = []
    meta_by_ts: dict[int, tuple[int, bool]] = {}
    base_dates = pd.to_datetime(df["date"])
    opens = df["open"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    volumes = df["volume"].to_numpy(dtype=float)
    targets = target.to_numpy(dtype=float)
    n_bars = len(df)

    for i in range(n_bars):
        day_ts = int(base_dates.iloc[i].value)
        open_ts = day_ts + 9 * 3600 * 1_000_000_000 + 30 * 60 * 1_000_000_000
        close_ts = day_ts + 15 * 3600 * 1_000_000_000
        o = opens[i]
        c = closes[i]
        bid_open = max(0.0001, round(o * (1.0 - SLIPPAGE), 4))
        ask_open = max(bid_open, round(o * (1.0 + SLIPPAGE), 4))
        close_px = max(0.0001, round(c, 4))
        ticks.append(QuoteTick(
            inst_id, Price(bid_open, precision=4), Price(ask_open, precision=4),
            depth, depth, open_ts, open_ts,
        ))
        meta_by_ts[open_ts] = (i, False)
        ticks.append(QuoteTick(
            inst_id, Price(close_px, precision=4), Price(close_px, precision=4),
            depth, depth, close_ts, close_ts,
        ))
        meta_by_ts[close_ts] = (i, True)

    state = {
        "cash": float(starting_cash),
        "trades": 0,
        "blocked": 0,
        "fees_paid": 0.0,
        "peak_equity": float(starting_cash),
        "max_dd": 0.0,
        "last_equity": float(starting_cash),
        "lots": [],  # list of [day_index, shares]
        "day_events": [],
        "day_fill": None,
        "current_day": 0,
    }

    def total_shares() -> int:
        return sum(s for _, s in state["lots"])

    class AShareTargetStrategy(Strategy):
        def __init__(self):
            super().__init__(StrategyConfig())

        def on_start(self):
            self.subscribe_quotes(inst_id)

        def on_order_filled(self, event):
            qty = int(event.last_qty)
            px = float(event.last_px)
            fee = float(event.commission.as_double()) if event.commission is not None else 0.0
            amount = qty * px
            day_i = state["current_day"]
            if event.order_side == OrderSide.BUY:
                state["cash"] -= amount + fee
                state["fees_paid"] += fee
                state["lots"].append([day_i, qty])
                state["trades"] += 1
                state["day_fill"] = {"side": 1, "shares": qty, "price": px, "fee": fee}
                state["day_events"].append(f"买入 {qty}股 @ {px:.2f} (佣金 {fee:.2f}元)")
            else:
                state["cash"] += amount - fee
                state["fees_paid"] += fee
                remain = qty
                for batch in state["lots"]:
                    if remain == 0:
                        break
                    if batch[0] < day_i:
                        take = min(batch[1], remain)
                        batch[1] -= take
                        remain -= take
                state["lots"] = [b for b in state["lots"] if b[1] > 0]
                state["trades"] += 1
                state["day_fill"] = {"side": -1, "shares": qty, "price": px, "fee": fee}
                state["day_events"].append(f"卖出 {qty}股 @ {px:.2f} (佣金+印花税 {fee:.2f}元)")

        def on_quote(self, tick):
            i, is_close = meta_by_ts[tick.ts_event]
            if not is_close:
                state["current_day"] = i
                state["day_events"] = []
                state["day_fill"] = None
                if i == 0:
                    return
                open_px = opens[i]
                prev_close = closes[i - 1]
                held = total_shares()
                equity_open = state["cash"] + held * open_px
                diff = targets[i] * equity_open - held * open_px
                if diff > REBALANCE_BAND * equity_open:
                    if open_px >= prev_close * (1.0 + lim) * 0.999:
                        state["day_events"].append(f"⛔ 涨停买不进: 开盘 {open_px:.2f} 已封涨停, 订单作废")
                        state["blocked"] += 1
                    else:
                        ask_px = round(open_px * (1.0 + SLIPPAGE), 4)
                        budget = min(diff, max(0.0, state["cash"] - MIN_COMMISSION) / (1.0 + COMMISSION))
                        n = int(budget // (ask_px * lot)) * lot
                        if n > 0:
                            est_fee = round(max(MIN_COMMISSION, n * ask_px * COMMISSION), 2)
                            if n * ask_px + est_fee > state["cash"]:
                                n = max(0, n - lot)
                            if n > 0:
                                self.submit_order(self.order_factory.market(
                                    inst_id, OrderSide.BUY, Quantity.from_int(n),
                                ))
                elif diff < -REBALANCE_BAND * equity_open:
                    sellable = sum(s for d, s in state["lots"] if d < i)
                    want = int(np.ceil(-diff / open_px / lot)) * lot
                    n = min(want, sellable, held)
                    if n <= 0 and held > 0:
                        state["day_events"].append("⛔ T+1: 当日买入的股票今天不能卖, 明日再试")
                        state["blocked"] += 1
                    elif open_px <= prev_close * (1.0 - lim) * 1.001:
                        state["day_events"].append(f"⛔ 跌停卖不出: 开盘 {open_px:.2f} 已封跌停, 明日再试")
                        state["blocked"] += 1
                    elif n > 0:
                        self.submit_order(self.order_factory.market(
                            inst_id, OrderSide.SELL, Quantity.from_int(n),
                        ))
            else:
                held = total_shares()
                equity = state["cash"] + held * closes[i]
                state["last_equity"] = equity
                state["peak_equity"] = max(state["peak_equity"], equity)
                dd = (state["peak_equity"] - equity) / state["peak_equity"] * 100.0
                state["max_dd"] = max(state["max_dd"], dd)
                if curve is not None:
                    curve.append(equity)
                if snapshots is not None:
                    snapshots.append({
                        "gen": 0,
                        "date": base_dates.iloc[i].strftime("%Y-%m-%d"),
                        "bar": i + 1,
                        "total": n_bars,
                        "open": float(opens[i]),
                        "high": float(highs[i]),
                        "low": float(lows[i]),
                        "close": float(closes[i]),
                        "volume": float(volumes[i]),
                        "target": float(targets[i]),
                        "shares": held,
                        "cash": state["cash"],
                        "equity": equity,
                        "trades": state["trades"],
                        "blocked": state["blocked"],
                        "fees_paid": state["fees_paid"],
                        "max_dd": state["max_dd"],
                        "events": tuple(state["day_events"]),
                        "fill": state["day_fill"],
                    })

    engine = BacktestEngine(config=BacktestEngineConfig(
        logging=LoggerConfig(stdout_level=LogLevel.ERROR),
    ))
    try:
        engine.add_venue(
            venue=venue,
            oms_type=OmsType.NETTING,
            account_type=AccountType.CASH,
            starting_balances=[Money(starting_cash, cny)],
            base_currency=cny,
            default_leverage=Decimal(1),
            fee_model=AShareFeeModel(),
        )
        engine.add_instrument(instrument)
        engine.add_data(ticks)
        engine.add_strategy(AShareTargetStrategy())
        engine.run()

        # Cross-verify independent ledger against NautilusTrader's own account & fills report
        account_df = engine.generate_account_report(venue=venue)
        engine_cash = float(account_df.iloc[-1].total)
        if abs(engine_cash - state["cash"]) > 0.10:
            raise ValueError(
                f"Nautilus 账本核对失败：引擎现金 {engine_cash:,.2f} != 逐笔重算 {state['cash']:,.2f}"
            )
        fills_df = engine.generate_order_fills_report()
        if len(fills_df) != state["trades"]:
            raise ValueError(
                f"Nautilus 成交笔数核对失败：引擎 {len(fills_df)} 笔 != 记录 {state['trades']} 笔"
            )

        return {
            "code": raw_code,
            "engine": f"NautilusTrader {nt.__version__}",
            "trades": state["trades"],
            "blocked": state["blocked"],
            "final_equity": state["last_equity"],
            "final_cash": engine_cash,
            "fees_paid": state["fees_paid"],
            "max_dd": state["max_dd"],
            "return_pct": (state["last_equity"] / starting_cash - 1.0) * 100.0,
        }
    finally:
        engine.dispose()
