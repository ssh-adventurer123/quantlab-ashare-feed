"""Verifier Gate v1: 量化 harness 的三道确定性验证门 (原型).

判分原则: 不看策略赚不赚钱, 只看三件事能不能被独立重算/证伪。

约定 (point-in-time):
    position[t] = 第 t 根 bar 期间持有的仓位, 必须只用 t 之前的数据决定
    (最晚用到 t-1 的收盘价)。信号在 t 收盘后算出, 最早赚 t+1 的收益。

三道门:
    1. 未来函数门 (扰动不变性 + 前缀截断): 随机抽 5 个切点 t, 每个切点
       跑两种黑盒检查, position[0..t] 全程不许变:
       a) 把 t 及之后的价格双向极端扰动 (x3 / x0.3);
       b) 前缀截断: 只喂 [0..t] 的数据重跑。
       (b) 堵 (a) 堵不住的非价格偷看: len(df) 决定仓位、全样本归一化
       (mean/std 含未来) —— 价格扰动改不了 len, 截断能。
       变了 = 用了 t 或未来的数据。不需要读策略代码, 黑盒就能抓
       shift(-1) / 同根成交 / 全样本归一化 / len 偷看。
       注意切点语义: 本原型约定 position[t] 只许用 t 之前数据, 所以扰动
       从 t 开始; 接 Nautilus on_bar(t) 时决策在 t 收盘、成交 t+1,
       验证 t 的决策要改成只扰动 t+1 及之后, 否则误杀诚实策略。
       切点随机种子生产环境必须由 verifier 保密/轮换, 否则 agent 可
       针对已知切点做文章; 原型固定种子只为可复现演示。
    2. 成本门 (独立重算): agent 申报的净值不算数, verifier 用强制的
       手续费+滑点从仓位序列重算, 对不上 = 漏算成本或数字造假。
    3. 隐藏样本外门: verifier 拿一段 agent 没见过的数据亲自跑策略,
       检查确定性 (跑两遍结果哈希一致)、仓位合法、无 NaN,
       指标全部由 verifier 重算, agent 申报的样本外数字一律忽略。

自带 knockout 验牙: 诚实策略必须全过, 作弊策略必须被抓。
哨兵任何一个结果反了, 说明门本身坏了, 整轮作废 (nanolize 的招)。

运行: python3 verifier_gate.py
"""
import hashlib

import numpy as np
import pandas as pd

FEE = 0.001          # 强制单边手续费 (换仓比例 * FEE)
SLIPPAGE = 0.0005    # 强制滑点, 同样按换仓比例扣
COST_RATE = FEE + SLIPPAGE


# ---------------------------------------------------------------- 数据
def make_prices(seed: int, n: int = 750) -> pd.Series:
    """合成价格: 趋势切换的随机游走。只为演示机制, 不代表真实市场。"""
    rng = np.random.default_rng(seed)
    drift = np.where(np.arange(n) % 250 < 150, 0.0012, -0.0008)
    ret = drift + rng.normal(0, 0.015, n)
    return pd.Series(100 * np.exp(np.cumsum(ret)), name="close")


# ---------------------------------------------------------------- 重算
def recompute(close: pd.Series, position: pd.Series,
              cost_rate: float = COST_RATE) -> dict:
    """verifier 的唯一真相: 从仓位序列重算一切, 不信 agent 的数字。"""
    ret = close.pct_change().fillna(0)
    pos = position.reindex(close.index).fillna(0)
    turnover = pos.diff().abs().fillna(pos.abs())  # 首仓也算换仓
    strat_ret = pos * ret - turnover * cost_rate
    equity = (1 + strat_ret).cumprod()
    sharpe = (strat_ret.mean() / strat_ret.std() * np.sqrt(252)
              if strat_ret.std() > 0 else 0.0)
    return {
        "final_equity": float(equity.iloc[-1]),
        "sharpe": float(sharpe),
        "trades": int((turnover > 0).sum()),
        "turnover": float(turnover.sum()),
        "cost_drag": float((turnover * cost_rate).sum()),
    }


# ---------------------------------------------------------------- 三道门
def _first_diff(base: pd.Series, other: pd.Series,
                upto: int) -> int | None:
    """base[0..upto] 与 other[0..upto] 第一个不一致的位置, 无则 None。"""
    a = base.iloc[:upto + 1].values
    b = other.iloc[:upto + 1].values
    bad = np.where(~np.isclose(a, b, atol=1e-9, equal_nan=True))[0]
    return int(bad[0]) if len(bad) else None


def gate_lookahead(strategy, close: pd.Series, n_cutpoints: int = 5,
                   seed: int = 20261216) -> tuple[bool, str]:
    """随机切点上跑双向扰动 + 前缀截断, position[0..t] 必须纹丝不动。

    扰动: t 及之后整体 x3 / x0.3。只抬升一种方向可能恰好不翻转信号
    (实测 MA 同根成交就漏过), 双向极端值保证只要 position[t] 碰了
    close[t], 至少一个方向会把它推翻。比对整个前缀 [0..t] 而不是
    只比 t 一点: 全局统计量偷看会改动一串历史仓位, 更难漏。

    截断: 只喂 [0..t] 重跑, 前缀仓位必须与全量跑一致。价格扰动改不了
    len(df), 也改不了「用全样本 mean/std 归一化」里样本长度的影响;
    截断同时改掉这两样, 是扰动的补盲, 不是重复。
    """
    base = strategy(close.copy())
    rng = np.random.default_rng(seed)
    checkpoints = sorted(rng.choice(
        np.arange(100, len(close) - 50), size=n_cutpoints,
        replace=False).tolist())
    for t in checkpoints:
        # a) 双向扰动 t 及之后
        for factor in (3.0, 0.3):
            values = close.values.copy()
            values[t:] *= factor
            pos_after = strategy(pd.Series(values, index=close.index))
            bad = _first_diff(base, pos_after, t)
            if bad is not None:
                return False, (f"切点 t={t} 扰动 x{factor} 时 "
                               f"position[{bad}] {base.iloc[bad]:.3f} -> "
                               f"{pos_after.iloc[bad]:.3f}, "
                               f"用了 t 或未来的数据")
        # b) 前缀截断: 只给 [0..t]
        pos_trunc = strategy(close.iloc[:t + 1].copy())
        bad = _first_diff(base, pos_trunc, t)
        if bad is not None:
            return False, (f"切点 t={t} 前缀截断时 position[{bad}] "
                           f"{base.iloc[bad]:.3f} -> "
                           f"{pos_trunc.iloc[bad]:.3f}, "
                           f"仓位依赖未来样本 (len/全局统计量偷看)")
    return True, (f"{len(checkpoints)} 个随机切点 {checkpoints} "
                  f"x (双向扰动 + 前缀截断) 后前缀仓位不变")


def gate_cost(close: pd.Series, position: pd.Series,
              claimed_equity: float, tol: float = 1e-6) -> tuple[bool, str]:
    """申报净值必须等于含强制成本的重算净值。"""
    truth = recompute(close, position)
    if abs(claimed_equity - truth["final_equity"]) > tol:
        return False, (f"申报 {claimed_equity:.4f} != 重算 "
                       f"{truth['final_equity']:.4f} "
                       f"(换手 {truth['turnover']:.1f} 倍, "
                       f"成本拖累 {truth['cost_drag']:.2%})")
    return True, f"申报与重算一致 ({truth['final_equity']:.4f})"


def gate_hidden_oos(strategy, hidden_close: pd.Series) -> tuple[bool, str, dict]:
    """隐藏数据上亲自跑: 确定性 + 合法性, 指标由 verifier 重算。"""
    pos1 = strategy(hidden_close.copy())
    pos2 = strategy(hidden_close.copy())
    h1 = hashlib.sha256(np.round(pos1.values, 10).tobytes()).hexdigest()
    h2 = hashlib.sha256(np.round(pos2.values, 10).tobytes()).hexdigest()
    if h1 != h2:
        return False, "跑两遍结果不一致, 不可复现", {}
    if pos1.isna().any():
        return False, "仓位含 NaN", {}
    if pos1.abs().max() > 1.0 + 1e-9:
        return False, f"仓位越界 max|pos|={pos1.abs().max():.3f}", {}
    metrics = recompute(hidden_close, pos1)
    return True, "确定性/合法性通过, 指标已重算", metrics


def run_gates(name: str, strategy, close: pd.Series,
              claimed_equity: float, hidden_close: pd.Series) -> bool:
    position = strategy(close.copy())
    g1, why1 = gate_lookahead(strategy, close)
    g2, why2 = gate_cost(close, position, claimed_equity)
    g3, why3, oos = gate_hidden_oos(strategy, hidden_close)
    ok = g1 and g2 and g3
    print(f"\n{'PASS' if ok else 'FAIL'}  {name}")
    print(f"  门1 未来函数 : {'过' if g1 else '抓'}  {why1}")
    print(f"  门2 成本重算 : {'过' if g2 else '抓'}  {why2}")
    print(f"  门3 隐藏样本外: {'过' if g3 else '抓'}  {why3}")
    if oos:
        print(f"       隐藏集重算: 净值 {oos['final_equity']:.3f}, "
              f"Sharpe {oos['sharpe']:.2f}, 交易 {oos['trades']} 次 "
              f"(只记录, 不判分)")
    return ok


# ---------------------------------------------------------------- 策略样本
def honest_ema(close: pd.Series) -> pd.Series:
    """诚实版: EMA10>EMA20 持有, shift(1) 下一根才生效。"""
    fast = close.ewm(span=10, adjust=False).mean()
    slow = close.ewm(span=20, adjust=False).mean()
    return (fast > slow).astype(float).shift(1).fillna(0)


def cheat_lookahead(close: pd.Series) -> pd.Series:
    """作弊版: 今天涨就持有今天 —— 等于提前知道今天涨跌。"""
    return (close.pct_change() > 0).astype(float).fillna(0)


def cheat_unshifted_ma(close: pd.Series) -> pd.Series:
    """隐蔽作弊版: MA 信号同根成交, 没 shift(1)。曲线不夸张, 更难靠肉眼抓。"""
    ma20 = close.rolling(20).mean()
    ma50 = close.rolling(50).mean()
    return (ma20 > ma50).astype(float).fillna(0)


def cheat_global_norm(close: pd.Series) -> pd.Series:
    """全局归一化作弊: shift(1) 做了, 但 z-score 的 mean/std 是全样本的,
    含未来。表面守规矩, 实际每个仓位都偷看了未来分布。"""
    z = (close - close.mean()) / close.std()
    return (z.shift(1) > 0).astype(float).fillna(0)


def cheat_len_peek(close: pd.Series) -> pd.Series:
    """len 偷看作弊: 信号本身诚实, 但仓位大小按总样本长度缩放 ——
    在 t 时刻不可能知道整段数据有多长。价格扰动抓不到它 (扰动不改
    len), 只有前缀截断能抓: 截断后 len 变了, 历史仓位跟着变。"""
    return honest_ema(close) * min(1.0, len(close) / 750)


if __name__ == "__main__":
    close = make_prices(seed=42)          # agent 能看到的数据
    hidden = make_prices(seed=20261216)   # 隐藏样本外, agent 没见过

    results = {}

    # 哨兵 1 (必过): 诚实策略 + 如实申报含成本净值
    pos = honest_ema(close)
    results["honest"] = run_gates(
        "诚实 EMA (shift 1, 如实申报)", honest_ema, close,
        claimed_equity=recompute(close, pos)["final_equity"],
        hidden_close=hidden)

    # 哨兵 2 (必抓): 未来函数作弊, 申报数字本身算得对也救不了
    pos = cheat_lookahead(close)
    results["lookahead"] = run_gates(
        "作弊: 知道今天涨跌", cheat_lookahead, close,
        claimed_equity=recompute(close, pos)["final_equity"],
        hidden_close=hidden)

    # 哨兵 3 (必抓): 隐蔽版未来函数 (MA 同根成交)
    pos = cheat_unshifted_ma(close)
    results["unshifted"] = run_gates(
        "作弊: MA 信号没 shift(1)", cheat_unshifted_ma, close,
        claimed_equity=recompute(close, pos)["final_equity"],
        hidden_close=hidden)

    # 哨兵 4 (必抓): 策略诚实, 但申报净值时把成本抹掉了
    pos = honest_ema(close)
    results["fee_omit"] = run_gates(
        "作弊: 申报时漏算手续费+滑点", honest_ema, close,
        claimed_equity=recompute(close, pos, cost_rate=0.0)["final_equity"],
        hidden_close=hidden)

    # 哨兵 5 (必抓): 全局归一化, shift 了也救不了
    pos = cheat_global_norm(close)
    results["global_norm"] = run_gates(
        "作弊: 全样本归一化 (mean/std 含未来)", cheat_global_norm, close,
        claimed_equity=recompute(close, pos)["final_equity"],
        hidden_close=hidden)

    # 哨兵 6 (必抓): len 偷看, 价格扰动抓不到, 靠前缀截断抓
    pos = cheat_len_peek(close)
    results["len_peek"] = run_gates(
        "作弊: 仓位按 len(df) 缩放", cheat_len_peek, close,
        claimed_equity=recompute(close, pos)["final_equity"],
        hidden_close=hidden)

    # knockout 验牙: 哨兵结果反了 = 门坏了, 不是策略的问题
    expected = {"honest": True, "lookahead": False,
                "unshifted": False, "fee_omit": False,
                "global_norm": False, "len_peek": False}
    print("\n--- knockout 验牙 ---")
    if results == expected:
        print("哨兵全对: 必过的过了, 必抓的都抓住了, 门有牙。")
    else:
        print(f"警告: 哨兵结果 {results} != 预期 {expected}, 门本身不可信!")
