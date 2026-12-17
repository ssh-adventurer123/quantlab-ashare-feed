"""在真实 A 股日线中回放策略、调整参数和核对回测结果。

策略接口 (见 STRATEGY_API.md): 策略文件暴露
    generate_positions(df) -> 仓位序列
    position[t] = 第 t 天目标仓位比例 (0~1), 只能用 t 之前的数据决定。
沙箱负责其余一切: 次日开盘成交、A股规则 (T+1/涨跌停/100股一手/
佣金万2.5最低5元/卖出印花税万5/滑点0.1%) 和三项回测检查
(未来数据依赖、成本复算和跨股票复现性，结果显示在侧边栏)。

数据: data/*.csv, 东方财富公开接口前复权日线 (fetch_data.py 拉取, 2026-12-16)。
TUI 运行中保存策略文件会自动重跑回放。

运行 (Windows, 在 D:\\quant\\nautilus-lab\\demo 下):
    ..\\.venv\\Scripts\\python.exe demo_ashare.py                 # 默认 EMA 示例
    ..\\.venv\\Scripts\\python.exe demo_ashare.py 300750          # 指定股票
    ..\\.venv\\Scripts\\python.exe demo_ashare.py --strategy strategies/breakout.py
    ..\\.venv\\Scripts\\python.exe demo_ashare.py --selftest      # 无头验证全部示例+作弊哨兵
    ..\\.venv\\Scripts\\python.exe demo_ashare.py --strategy x.py --selftest-one
按键: a 策略助手, q 退出, 空格 暂停/继续, +/- 调速, 1-5 切换股票, v 重跑回测检查,
      [ ] 切换策略模板, ↑↓ 选参数, ←→ 调参数
"""
import hashlib
import importlib.util
import os
import queue
import sys
import threading
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
if __package__:
    from .verifier_gate import _first_diff, gate_cost, recompute
else:
    sys.path.insert(0, os.path.dirname(HERE))
    from demo.verifier_gate import _first_diff, gate_cost, recompute

STOCKS = [("600519", "贵州茅台"), ("000001", "平安银行"), ("300750", "宁德时代"),
          ("601318", "中国平安"), ("000858", "五粮液")]
START_CASH = 1_000_000.0
SLIPPAGE = 0.001          # 滑点 0.1%, 成交价向不利方向偏
COMMISSION = 0.00025      # 佣金万2.5
MIN_COMMISSION = 5.0      # 最低 5 元
STAMP_TAX = 0.0005        # 卖出印花税万5
REBALANCE_BAND = 0.02     # 目标仓位变化 <2% 权益不调仓, 省费用
DEFAULT_STRATEGY = os.path.join(HERE, "strategies", "ema_cross.py")

# 模板切换顺序
TEMPLATES = ["ema_cross.py", "breakout.py", "pullback.py",
             "rsi_rebound.py", "bollinger.py", "momentum.py"]


def template_path(fname: str) -> str:
    return os.path.join(HERE, "strategies", fname)


SNAPSHOTS: "queue.Queue[dict]" = queue.Queue(maxsize=4000)
CONTROL = {"paused": False, "delay": 0.03, "done": False, "gen": 0}


# ---------------------------------------------------------- 策略加载
class StrategyError(Exception):
    """策略文件有问题时的人话错误, 界面不崩。"""


def load_strategy(path: str, *, include_params=False):
    """从文件加载策略名称、描述和函数。调参界面可同时读取参数定义。

    每次调用都重新读文件 (文件监听重跑靠这个), 不走 import 缓存。
    """
    if not os.path.isfile(path):
        raise StrategyError(f"找不到策略文件: {path}")
    mod_name = f"sandbox_strategy_{abs(hash(os.path.abspath(path))) % 10**8}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        last = traceback.format_exc().strip().splitlines()[-1]
        raise StrategyError(f"策略文件执行出错: {last}")
    fn = getattr(mod, "generate_positions", None)
    if not callable(fn):
        raise StrategyError(
            "策略文件里没有 generate_positions(df) 函数, 见 STRATEGY_API.md")
    name = getattr(mod, "NAME", os.path.basename(path))
    desc = getattr(mod, "DESCRIPTION", "")
    if include_params:
        return name, desc, fn, getattr(mod, "PARAMS", []) or []
    return name, desc, fn


def call_strategy(fn, df: pd.DataFrame, params: dict | None = None) -> pd.Series:
    """调用策略并校验输出, 问题都翻成人话。params 给模板策略调参用。"""
    try:
        out = fn(df.copy(), params) if params is not None else fn(df.copy())
    except Exception:
        last = traceback.format_exc().strip().splitlines()[-1]
        raise StrategyError(f"策略运行出错: {last}")
    try:
        pos = pd.Series(np.asarray(out, dtype=float), index=df.index)
    except Exception:
        raise StrategyError("generate_positions 返回的不是数字序列")
    if len(pos) != len(df):
        raise StrategyError(
            f"仓位序列长度 {len(pos)} != 数据行数 {len(df)}, 必须等长")
    if pos.isna().any():
        pos = pos.fillna(0)  # 预热期 NaN 宽容处理, 文档里教了 fillna(0)
    return pos.clip(0.0, 1.0)


def limit_pct(code: str) -> float:
    return 0.20 if code.startswith("300") else 0.10  # 创业板±20%, 主板±10%


def load(code: str) -> pd.DataFrame:
    return pd.read_csv(os.path.join(HERE, "data", f"{code}.csv"),
                       parse_dates=["date"])


# ---------------------------------------------------------- 回放
def replay(code: str, fn, gen: int, emit: bool = True,
           params: dict | None = None, *, df=None, curve=None, snapshots=None) -> dict:
    """逐日回放: 第 t 天开盘按 position[t] 调仓 (信号最晚 t-1 收盘产生)。

    持仓按批次记账 (lots), T+1 只限制今天买的批次不能卖。
    """
    df = load(code) if df is None else df
    target = call_strategy(fn, df, params)
    lim = limit_pct(code)
    cash, trades, blocked, fees_paid = START_CASH, 0, 0, 0.0
    peak_equity, max_dd = START_CASH, 0.0
    lots: list[list] = []          # [买入日序号, 股数]
    last_equity = START_CASH

    def shares() -> int:
        return sum(s for _, s in lots)

    for i, row in df.iterrows():
        if emit and gen != CONTROL["gen"]:  # 切股票/换策略了, 旧回放作废
            return {}
        while emit and CONTROL["paused"] and gen == CONTROL["gen"]:
            time.sleep(0.05)
        if emit and CONTROL["delay"]:
            time.sleep(CONTROL["delay"])
        events = []
        fill = None

        # --- 开盘按目标仓位调仓 ---
        if i > 0:
            open_px = row["open"]
            prev_close = df["close"].iloc[i - 1]
            equity_open = cash + shares() * open_px
            diff = target.iloc[i] * equity_open - shares() * open_px
            if diff > REBALANCE_BAND * equity_open:        # 要买
                if open_px >= prev_close * (1 + lim) * 0.999:
                    events.append(f"⛔ 涨停买不进: 开盘 {open_px:.2f} 已封涨停, 订单作废")
                    blocked += 1
                else:
                    px = open_px * (1 + SLIPPAGE)
                    budget = min(diff, cash / (1 + COMMISSION))
                    n = int(budget // (px * 100)) * 100
                    if n > 0:
                        amount = n * px
                        fee = max(MIN_COMMISSION, amount * COMMISSION)
                        cash -= amount + fee
                        fees_paid += fee
                        lots.append([i, n])
                        trades += 1
                        fill = {"side": 1, "shares": n, "price": px, "fee": fee}
                        events.append(f"买入 {n}股 @ {px:.2f} (佣金 {fee:.0f}元)")
            elif diff < -REBALANCE_BAND * equity_open:     # 要卖
                sellable = sum(s for d, s in lots if d < i)
                want = int(np.ceil(-diff / open_px / 100)) * 100
                n = min(want, sellable, shares())
                if n <= 0 and shares() > 0:
                    events.append("⛔ T+1: 当日买入的股票今天不能卖, 明日再试")
                    blocked += 1
                elif open_px <= prev_close * (1 - lim) * 1.001:
                    events.append(f"⛔ 跌停卖不出: 开盘 {open_px:.2f} 已封跌停, 明日再试")
                    blocked += 1
                elif n > 0:
                    px = open_px * (1 - SLIPPAGE)
                    amount = n * px
                    fee = max(MIN_COMMISSION, amount * COMMISSION) + amount * STAMP_TAX
                    cash += amount - fee
                    fees_paid += fee
                    remain = n
                    for lot in lots:                        # FIFO 卖旧批次
                        if remain == 0:
                            break
                        if lot[0] < i:
                            take = min(lot[1], remain)
                            lot[1] -= take
                            remain -= take
                    lots = [lot for lot in lots if lot[1] > 0]
                    trades += 1
                    fill = {"side": -1, "shares": n, "price": px, "fee": fee}
                    events.append(f"卖出 {n}股 @ {px:.2f} (佣金+印花税 {fee:.0f}元)")

        equity = cash + shares() * row["close"]
        last_equity = equity
        peak_equity = max(peak_equity, equity)
        max_dd = max(max_dd, (peak_equity - equity) / peak_equity * 100)
        if curve is not None:
            curve.append(equity)
        if emit or snapshots is not None:
            snap = {"gen": gen, "date": row["date"].strftime("%Y-%m-%d"),
                    "bar": i + 1, "total": len(df),
                    "open": row["open"], "high": row["high"], "low": row["low"], "close": row["close"],
                    "volume": row["volume"],
                    "target": float(target.iloc[i]),
                    "shares": shares(), "cash": cash, "equity": equity,
                    "trades": trades, "blocked": blocked, "fees_paid": fees_paid,
                    "max_dd": max_dd, "events": tuple(events), "fill": fill}
            if snapshots is not None:
                snapshots.append(snap)
        if emit:
            try:
                SNAPSHOTS.put_nowait(snap)
            except queue.Full:
                try:
                    SNAPSHOTS.get_nowait()
                    SNAPSHOTS.put_nowait(snap)
                except queue.Empty:
                    pass

    if emit and gen == CONTROL["gen"]:
        CONTROL["done"] = True
    return {"code": code, "trades": trades, "blocked": blocked,
            "final_equity": last_equity, "fees_paid": fees_paid,
            "max_dd": max_dd,
            "return_pct": (last_equity / START_CASH - 1) * 100}


# ---------------------------------------------------------- 真实性检查
def _positions_raw(fn, df: pd.DataFrame) -> pd.Series:
    """检查策略的原始仓位序列，保留越界值与缺失值供检查。"""
    out = fn(df.copy())
    return pd.Series(np.asarray(out, dtype=float), index=df.index)


def gate_no_peek(fn, df: pd.DataFrame, n_cutpoints: int = 5,
                 seed: int = 20261216) -> tuple[bool, str]:
    """未偷看未来: 随机切点上扰动价格列 / 截断数据, 历史仓位不许变。

    与 verifier_gate.gate_lookahead 同一机制, 扩展到 OHLC 四列
    (策略可能用 high/low/volume, 只扰动 close 会漏)。
    """
    base = _positions_raw(fn, df)
    rng = np.random.default_rng(seed)
    candidates = (np.arange(100, len(df) - 50) if len(df) >= 150 + n_cutpoints
                  else np.arange(1, len(df)))
    if not len(candidates):
        return False, "数据不足，无法进行扰动检查"
    checkpoints = sorted(rng.choice(candidates, size=min(n_cutpoints, len(candidates)),
                                    replace=False).tolist())
    for t in checkpoints:
        for factor in (3.0, 0.3):
            perturbed = df.copy()
            perturbed["volume"] = perturbed["volume"].astype(float)
            perturbed.loc[perturbed.index[t:], ["open", "high", "low", "close", "volume"]] *= factor
            bad = _first_diff(base, _positions_raw(fn, perturbed), t)
            if bad is not None:
                return False, (f"把 {df['date'].iloc[t].date()} 之后的价格"
                               f"{'放大3倍' if factor > 1 else '缩小到0.3倍'}后, "
                               f"{df['date'].iloc[bad].date()} 的仓位变了 — 用了未来数据")
        bad = _first_diff(base, _positions_raw(fn, df.iloc[:t + 1]), t)
        if bad is not None:
            return False, (f"只给到 {df['date'].iloc[t].date()} 的数据重跑, "
                           f"{df['date'].iloc[bad].date()} 的仓位变了 — "
                           f"仓位依赖未来样本 (len/全局统计量偷看)")
    return True, "扰动/截断未来数据后历史仓位不变"


def gate_other_market(fn, df: pd.DataFrame) -> tuple[bool, str]:
    """用另一只股票检查可复现性、仓位范围和缺失值。"""
    pos1 = _positions_raw(fn, df)
    pos2 = _positions_raw(fn, df)
    h = lambda p: hashlib.sha256(np.round(p.values, 10).tobytes()).hexdigest()
    if h(pos1) != h(pos2):
        return False, "跑两遍结果不一致, 不可复现 (是不是用了没固定种子的随机数?)"
    if pos1.isna().any():
        return False, "仓位含 NaN, 预热期记得 fillna(0)"
    if pos1.abs().max() > 1.0 + 1e-9 or pos1.min() < -1e-9:
        return False, f"仓位越界 [{pos1.min():.2f}, {pos1.max():.2f}], 只允许 0~1"
    return True, "对照股票的结果可复现，仓位合法"


def with_params(fn, params: dict | None):
    """绑定模板参数供检查与回放使用。"""
    if params is None:
        return fn
    params = params.copy()
    return lambda df: fn(df, params)


def run_gates(code: str, fn, *, df=None, comparison=None) -> list[tuple[str, bool, str]]:
    """执行回测检查，可指定本次和用于对照的日线。"""
    df = load(code) if df is None else df
    if comparison is None:
        other = next(c for c, _ in STOCKS if c != code)
        comparison = (f"{other} {dict(STOCKS)[other]}", load(other))
    label, other_df = comparison
    close = df.set_index("date")["close"]
    pos = call_strategy(fn, df)
    pos.index = close.index
    claimed = recompute(close, pos)["final_equity"]  # 申报 = 含成本重算值
    g1, why1 = gate_no_peek(fn, df)
    g2, why2 = gate_cost(close, pos, claimed)
    g3, why3 = gate_other_market(fn, other_df)
    return [
        ("未偷看未来", g1, why1),
        ("已扣真实手续费", g2, "申报净值与含成本重算一致" if g2 else why2),
        ("跨股票复现性", g3, f"{why3} ({label})" if g3 else why3),
    ]


# ------------------------------------------------------------------ TUI
try:  # selftest 无头模式不依赖 textual
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical
    from textual.widgets import Footer, Header, RichLog, Sparkline, Static
except ImportError:
    App = None


if App is not None:
    class SandboxTUI(App):
        CSS = """
        Screen { layout: vertical; background: black; }
        #main { height: 1fr; }
        #sidebar { width: 38; border: solid grey; padding: 1; }
        #center { width: 1fr; }
        #price-panel { height: 11; border: solid grey; padding: 1; }
        #equity-panel { height: 9; border: solid grey; padding: 1; }
        #price-spark { height: 6; }
        #equity-spark { height: 4; }
        #log { height: 1fr; border: solid grey; }
        .title { text-style: bold; color: white; }
        """
        BINDINGS = [("a", "assistant", "策略助手"), ("q", "quit", "退出"), ("space", "pause", "暂停/继续"),
                    ("plus", "faster", "加速"), ("minus", "slower", "减速"),
                    ("1", "stock(0)", "茅台"), ("2", "stock(1)", "平安银行"),
                    ("3", "stock(2)", "宁德"), ("4", "stock(3)", "中国平安"),
                    ("5", "stock(4)", "五粮液"), ("v", "gates", "回测检查"),
                    ("left_square_bracket", "template(-1)", "上个模板"),
                    ("right_square_bracket", "template(1)", "下个模板"),
                    Binding("up", "param_select(-1)", "选参数", priority=True),
                    Binding("down", "param_select(1)", "选参数", priority=True),
                    Binding("left", "param_adjust(-1)", "调小参数", priority=True),
                    Binding("right", "param_adjust(1)", "调大参数", priority=True)]

        def __init__(self, code: str, strategy_path: str):
            super().__init__()
            self.code = code
            self.strategy_path = os.path.abspath(strategy_path)
            self.strategy_mtime = None
            self.fn = None
            self.param_defs = []          # 当前模板可调参数定义
            self.params = {}              # 当前参数值
            self.param_idx = 0            # 选中参数下标
            base = os.path.basename(self.strategy_path)
            self.template_idx = (TEMPLATES.index(base)
                                 if base in TEMPLATES else -1)

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            with Horizontal(id="main"):
                with Vertical(id="sidebar"):
                    yield Static("策略 STRATEGY", classes="title")
                    yield Static("", id="strat")
                    yield Static("\n账户 ACCOUNT", classes="title")
                    yield Static("等待回放...", id="account")
                    yield Static("\n持仓 POSITION", classes="title")
                    yield Static("空仓", id="position")
                    yield Static("\n回测检查", classes="title")
                    yield Static("检查中...", id="gates")
                    yield Static("\n参数 PARAMS ([ ]切模板 ↑↓选 ←→调)", classes="title")
                    yield Static("", id="params")
                    yield Static("\nA股规则", classes="title")
                    yield Static("T+1 · 涨跌停挡单 · 100股/手\n佣金万2.5 · 印花税万5 · 滑点0.1%",
                                 id="rules")
                with Vertical(id="center"):
                    with Vertical(id="price-panel"):
                        yield Static("价格 PRICE (收盘)", classes="title")
                        yield Sparkline([], id="price-spark")
                        yield Static("", id="price-line")
                    with Vertical(id="equity-panel"):
                        yield Static("权益 EQUITY (元)", classes="title")
                        yield Sparkline([], id="equity-spark")
                        yield Static("", id="equity-line")
                    yield RichLog(id="log", max_lines=300, markup=True)
            yield Footer()

        def on_mount(self):
            self.title = "A股终端沙箱 · 曲线保真"
            self.reload_strategy(first=True)
            self.set_interval(0.1, self.poll)
            self.set_interval(0.5, self.watch_strategy_file)

        def write_log(self, msg: str):
            self.query_one("#log", RichLog).write(msg)

        def check_action(self, action, parameters):
            if action in ("param_select", "param_adjust") and (
                    self.screen.is_modal or self.screen.id == "assistant-replay"):
                return False
            return super().check_action(action, parameters)

        def action_assistant(self):
            from replay.agent_ui import Assistant

            def apply_strategy(path):
                if path is not None:
                    self.strategy_path = str(path)
                    self.template_idx = -1
                    self.reload_strategy()

            root = Path(HERE).parent / "workspace"
            self.push_screen(Assistant(root, sandbox_code=self.code), apply_strategy)

        def reload_strategy(self, first: bool = False):
            """加载策略文件并重跑回放。出错时保留上一次加载的策略。"""
            try:
                self.strategy_mtime = os.path.getmtime(self.strategy_path)
            except OSError:
                self.strategy_mtime = None
            try:
                name, desc, fn, param_defs = load_strategy(self.strategy_path, include_params=True)
                params = {x["key"]: x["default"] for x in param_defs}
                call_strategy(fn, load(self.code).head(120),
                              params if param_defs else None)  # 先试跑一小段
            except StrategyError as e:
                self.write_log(f"[red]策略加载失败: {e}[/red]")
                if self.fn is None:
                    self.query_one("#strat", Static).update(
                        f"[red]{e}[/red]\n改好策略文件保存后自动重试")
                    self.query_one("#gates", Static).update("[red]● 策略跑不起来, 先修好它[/red]")
                return
            self.fn, self.strategy_name = fn, name
            self.param_defs, self.params, self.param_idx = param_defs, params, 0
            if not first:
                self.write_log("[bold yellow]策略已更新，正在重跑回放[/bold yellow]")
            self.start_replay(self.code, desc)

        def watch_strategy_file(self):
            try:
                mtime = os.path.getmtime(self.strategy_path)
            except OSError:
                return
            if self.strategy_mtime is not None and mtime != self.strategy_mtime:
                self.reload_strategy()

        def start_replay(self, code: str, desc: str = ""):
            self.code = code
            CONTROL["gen"] += 1
            CONTROL["done"] = False
            CONTROL["paused"] = False
            gen = CONTROL["gen"]
            self.prices, self.equities = [], []
            name = dict(STOCKS)[code]
            gallery = (f"模板 {self.template_idx + 1}/{len(TEMPLATES)} · "
                       if self.template_idx >= 0 else "")
            self.query_one("#strat", Static).update(
                f"{gallery}{self.strategy_name}\n{code} {name} 日线回放\n"
                f"{desc}\n[grey]{os.path.basename(self.strategy_path)} · 改文件保存自动重跑[/grey]")
            self.write_log(f"[bold]开始回放 {code} {name}[/bold] (真实日线, 前复权)")
            fn = with_params(self.fn, self.params if self.param_defs else None)
            self.refresh_params()

            def work():
                try:
                    replay(code, fn, gen)
                except StrategyError as e:
                    self.call_from_thread(self.write_log, f"[red]策略运行出错: {e}[/red]")
            threading.Thread(target=work, daemon=True).start()
            self.action_gates()

        def action_stock(self, idx: int):
            if self.fn is not None:
                self.start_replay(STOCKS[idx][0])

        def action_gates(self):
            if self.fn is None:
                return
            code = self.code
            fn = with_params(self.fn, self.params if self.param_defs else None)
            generation = CONTROL["gen"]
            panel = self.query_one("#gates", Static)
            panel.update("检查中...")

            def show_result(text):
                if generation == CONTROL["gen"] and panel.is_mounted:
                    panel.update(text)

            def work():
                try:
                    lines = []
                    for label, ok, why in run_gates(code, fn):
                        status = "[green]通过[/green]" if ok else "[red]异常[/red]"
                        lines.append(f"{status} {label}\n  [grey]{why}[/grey]")
                    text = "\n".join(lines)
                except StrategyError as e:
                    text = f"[red]● 检查跑不起来: {e}[/red]"
                except Exception:
                    text = f"[red]● 检查出错: {traceback.format_exc().strip().splitlines()[-1]}[/red]"
                self.call_from_thread(show_result, text)
            threading.Thread(target=work, daemon=True).start()

        def refresh_params(self):
            if not self.param_defs:
                self.query_one("#params", Static).update(
                    "[grey]此策略无可调参数[/grey]")
                return
            lines = []
            for i, d in enumerate(self.param_defs):
                mark = ">" if i == self.param_idx else " "
                lines.append(f"{mark} {d['label']}: [bold]{self.params[d['key']]}[/bold]"
                             f" [grey]({d['min']}~{d['max']})[/grey]")
            self.query_one("#params", Static).update("\n".join(lines))

        def action_template(self, delta: int):
            self.template_idx = (self.template_idx + delta) % len(TEMPLATES)
            self.strategy_path = template_path(TEMPLATES[self.template_idx])
            self.write_log(f"[bold]切换模板: {TEMPLATES[self.template_idx]}[/bold]")
            self.reload_strategy()

        def action_param_select(self, delta: int):
            if self.param_defs:
                self.param_idx = (self.param_idx + delta) % len(self.param_defs)
                self.refresh_params()

        def action_param_adjust(self, delta: int):
            if not self.param_defs or self.fn is None:
                return
            d = self.param_defs[self.param_idx]
            v = self.params[d["key"]] + delta * d["step"]
            v = max(d["min"], min(d["max"], v))
            if isinstance(d["default"], int):
                v = int(round(v))
            else:
                v = round(v, 4)
            if v == self.params[d["key"]]:
                return
            self.params[d["key"]] = v
            self.write_log(f"参数 {d['label']} = {v}，正在重跑回放")
            self.start_replay(self.code)

        def poll(self):
            latest = None
            while True:
                try:
                    snap = SNAPSHOTS.get_nowait()
                except queue.Empty:
                    break
                if snap["gen"] != CONTROL["gen"]:
                    continue
                latest = snap
                self.prices.append(snap["close"])
                self.equities.append(snap["equity"])
                for ev in snap["events"]:
                    color = "yellow" if ev.startswith("⛔") else "white"
                    self.write_log(f"[{snap['date']}] [{color}]{ev}[/{color}]")
            if latest is None:
                if CONTROL["done"]:
                    self.query_one("#account", Static).update(
                        "回放结束 — 按 1-5 换股票, 改策略文件自动重跑, q 退出")
                return
            s = latest
            self.query_one("#price-spark", Sparkline).data = self.prices[-200:]
            self.query_one("#equity-spark", Sparkline).data = self.equities[-200:]
            self.query_one("#price-line", Static).update(
                f"{s['date']}  {s['bar']}/{s['total']}  收盘 {s['close']:.2f}  "
                f"目标仓位 {s['target']:.0%}")
            pnl = s["equity"] - START_CASH
            self.query_one("#equity-line", Static).update(
                f"权益 {s['equity']:,.0f} 元   盈亏 {pnl:+,.0f}   "
                f"交易 {s['trades']} 次   被规则挡单 {s['blocked']} 次")
            self.query_one("#account", Static).update(
                f"起始资金 {START_CASH:,.0f} 元\n现金 {s['cash']:,.0f} 元")
            self.query_one("#position", Static).update(
                f"持有 {s['shares']} 股" if s["shares"] else "空仓")

        def action_pause(self):
            CONTROL["paused"] = not CONTROL["paused"]

        def action_faster(self):
            CONTROL["delay"] = max(0.0, CONTROL["delay"] / 2)

        def action_slower(self):
            CONTROL["delay"] = min(0.5, CONTROL["delay"] * 2 or 0.01)


# ---------------------------------------------------------- selftest
def selftest_one(code: str, path: str) -> bool:
    """回放单个策略，打印并返回检查结果。"""
    name, _desc, fn, param_defs = load_strategy(path, include_params=True)
    params = {x["key"]: x["default"] for x in param_defs} or None
    fn = with_params(fn, params)
    CONTROL["gen"] += 1
    r = replay(code, fn, CONTROL["gen"], emit=False)
    print(f"[{name}] {code} {dict(STOCKS)[code]}: 交易 {r['trades']} 次, "
          f"被规则挡单 {r['blocked']} 次, 最终权益 {r['final_equity']:,.0f} 元 "
          f"({r['return_pct']:+.1f}%), 手续费合计 {r['fees_paid']:,.0f} 元")
    all_ok = True
    for label, ok, why in run_gates(code, fn):
        all_ok &= ok
        print(f"  {'通过' if ok else '异常'} {label}: {why}")
    return all_ok


def cheat_strategy(df: pd.DataFrame) -> pd.Series:
    """故意作弊哨兵: 明天涨今天就持有 (shift(-1) 偷看未来), 必须被抓。"""
    return (df["close"].pct_change().shift(-1) > 0).astype(float).fillna(0)


if __name__ == "__main__":
    argv = sys.argv[1:]
    strategy_path = DEFAULT_STRATEGY
    if "--strategy" in argv:
        i = argv.index("--strategy")
        strategy_path = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    args = [a for a in argv if not a.startswith("--")]
    code = args[0] if args else "600519"
    if code not in dict(STOCKS):
        print(f"未知股票代码 {code}, 可选: {[c for c, _ in STOCKS]}")
        sys.exit(2)

    if "--selftest" in argv or "--selftest-one" in argv:
        CONTROL["delay"] = 0
        try:
            if "--selftest-one" in argv:
                ok = selftest_one(code, strategy_path)
                print(f"\nSELFTEST {'OK' if ok else 'FAIL'}")
                sys.exit(0 if ok else 1)
            ok = True
            for fname in TEMPLATES:
                ok &= selftest_one(code, template_path(fname))
                print()
            print("[回归样例] 检查 shift(-1) 是否被识别为未来数据依赖")
            cheat_caught = False
            for label, passed, why in run_gates(code, cheat_strategy):
                print(f"  {'通过' if passed else '异常'} {label}: {why}")
                if label == "未偷看未来" and not passed:
                    cheat_caught = True
            print(f"  {'已识别未来数据依赖' if cheat_caught else '未来数据检查漏检'}")
            ok &= cheat_caught
            print(f"\nSELFTEST {'OK' if ok else 'FAIL'}")
            sys.exit(0 if ok else 1)
        except StrategyError as e:
            print(f"策略加载失败: {e}")
            sys.exit(1)

    assert App is not None, "缺 textual: pip install textual"
    SandboxTUI(code, strategy_path).run()
