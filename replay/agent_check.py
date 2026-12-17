"""Local, opt-in simulation on the selected A-share daily data, without changing the live replay."""
import pandas as pd
from demo import demo_ashare as sandbox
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
    gates = sandbox.run_gates(code, fn, df=frame, comparison=comparison)
    for label, ok, reason in gates:
        if not ok:
            raise ValueError(f"{label}未通过 · {reason}")
    if checks is not None:
        checks.extend((label, reason) for label, _, reason in gates)
    curve = []
    result = sandbox.replay(code, fn, 0, emit=False, df=frame, curve=curve, snapshots=snapshots)
    equity = pd.Series(curve)
    loss = (equity / equity.cummax() - 1).min()
    return (f"{code}   {frame.date.iloc[0]:%Y-%m-%d} → {frame.date.iloc[-1]:%Y-%m-%d}   {len(frame)} 日\n"
            f"回测检查通过   未来数据抽查 · 成本重算 · 换股复跑 {comparison[0]}\n"
            f"模拟收益 {result['return_pct']:+.2f}%   成交 {result['trades']} 次   "
            f"费用 {result['fees_paid']:,.0f} 元\n"
            f"权益  {spark(curve, 30)}   最大回撤 {loss:.1%}")
