"""Unified NautilusTrader A-share backtest and verification for all 35-indicator plans."""
import pandas as pd
from demo import demo_ashare as sandbox
from . import nautilus_ashare
from .dashboard import spark
from .series import Span, candles


def _daily(store, market, span):
    rows = candles(store.root, market, Span("1d", span.start, span.end))
    return pd.DataFrame([(pd.Timestamp(b.time.date()), b.open / 100, b.high / 100,
                          b.low / 100, b.close / 100, b.volume) for b in rows],
                        columns=["date", "open", "high", "low", "close", "volume"])


def check(plan, store=None, sandbox_code=None, *, snapshots=None, checks=None):
    if sandbox_code:
        code = sandbox_code
        frame = sandbox.load(code)
        other = next(c for c, _ in sandbox.STOCKS if c != code)
        comparison = (other, sandbox.load(other))
    else:
        if not store or not store.stock:
            raise ValueError("请返回工作台，按 S 选一只已导入日线的 A 股。")
        code = store.market[2:]
        frame = _daily(store, store.market, store.span)
        other = next((c for c in store.feeds if c != store.market and "1d" in store.feeds[c]), None)
        if not other:
            raise ValueError("跨股票检查还需要另一只股票的日线。请按 S 或 U 导入。")
        comparison = (other[2:], _daily(store, other, Span("1d")))
    if len(frame) < plan.min_bars or comparison[1].empty:
        raise ValueError(f"样本过短，当前策略至少需要 {plan.min_bars} 根日线。请按 T 扩大日期范围。")

    fn = plan.function
    # 1. Pre-execution causal & cross-stock determinism gates
    ok_peek, reason_peek = sandbox.gate_no_peek(fn, frame)
    if not ok_peek:
        raise ValueError(f"未偷看未来未通过 · {reason_peek}")
    ok_other, reason_other = sandbox.gate_other_market(fn, comparison[1])
    if not ok_other:
        raise ValueError(f"换股复跑未通过 · {reason_other}")

    # 2. Execute through unified NautilusTrader 2.0 BacktestEngine (with AShareFeeModel + slippage)
    target = sandbox.call_strategy(fn, frame)
    curve = []
    local_snaps = snapshots if snapshots is not None else []
    result = nautilus_ashare.run_backtest(code, target, frame, curve=curve, snapshots=local_snaps)

    # 3. Post-execution cost & ledger consistency verification against actual fills
    fills_fee_sum = sum(day["fill"]["fee"] for day in local_snaps if day["fill"])
    if abs(fills_fee_sum - result["fees_paid"]) > 0.05:
        raise ValueError(
            f"账本与费用核对未通过 · 逐笔费用合计 {fills_fee_sum:,.2f} != 报告费用 {result['fees_paid']:,.2f}"
        )
    reason_cost = (
        f"{result['engine']} 真实撮合并扣费 {result['fees_paid']:,.2f} 元，"
        f"期末现金 ¥{result['final_cash']:,.2f} 与逐笔账本一致"
    )

    if checks is not None:
        checks.extend([
            ("未偷看未来", reason_peek),
            ("已扣真实手续费（Nautilus 账本核对）", reason_cost),
            (f"换股复跑 ({comparison[0]})", reason_other),
        ])

    equity = pd.Series(curve)
    loss = (equity / equity.cummax() - 1).min()
    return (f"{code}   {frame.date.iloc[0]:%Y-%m-%d} → {frame.date.iloc[-1]:%Y-%m-%d}   {len(frame)} 日\n"
            f"引擎 {result['engine']}   ·   回测检查通过（未来数据 · 账本费用 · 换股 {comparison[0]}）\n"
            f"模拟收益 {result['return_pct']:+.2f}%   成交 {result['trades']} 次   "
            f"费用 {result['fees_paid']:,.0f} 元\n"
            f"权益  {spark(curve, 30)}   最大回撤 {loss:.1%}")
