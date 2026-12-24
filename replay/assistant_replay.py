"""Assistant backtests use the workbench playback layout and navigation."""
from dataclasses import dataclass, replace
from datetime import datetime
from functools import cached_property
from math import isfinite
from time import monotonic

from textual import events
from textual.screen import Screen as TerminalScreen
from textual.widgets import Static

from .agent_rules import Plan, indicator_lines
from .charts import AXIS, BASE, BOLD, GOLD, GREEN, MUTED, RED, TAG, WHITE, fit, indices, pair, price, sign, txt
from .player import Player
from .screen import Screen, money, rule
from .series import CST, Candle, Span


@dataclass(frozen=True, slots=True)
class Trade:
    side: int
    shares: int
    price: float
    fee: float


@dataclass(frozen=True, slots=True)
class Session:
    time: datetime
    close: int
    target: float
    shares: int
    cash: float
    equity: float
    pnl: float
    count: int
    fees: float
    max_drawdown: float
    blocked: int
    fills: tuple[Trade, ...]
    messages: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AssistantTape:
    market: str
    plan: Plan
    starting_cash: float
    span: Span
    bars: tuple[Candle, ...]
    frames: tuple[Session, ...]
    events: tuple[int, ...]
    checks: tuple[tuple[str, str], ...]

    @classmethod
    def from_days(cls, market, plan, days, starting_cash, checks):
        bars, frames, events = [], [], []
        for day in days:
            start = datetime.fromisoformat(day["date"]).replace(hour=9, minute=30, tzinfo=CST)
            end = start.replace(hour=15, minute=0)
            o, h, l, c = (round(day[key] * 100) for key in ("open", "high", "low", "close"))
            bars.append(Candle(start, end, o, h, l, c, int(day["volume"])))
            fills = (Trade(**day["fill"]),) if day["fill"] else ()
            if day["events"]:
                events.append(len(frames))
            frames.append(Session(
                time=end, close=c, target=day["target"], shares=day["shares"],
                cash=day["cash"], equity=day["equity"], pnl=day["equity"] - starting_cash,
                count=day["trades"], fees=day["fees_paid"], max_drawdown=day["max_dd"],
                blocked=day["blocked"], fills=fills, messages=day["events"],
            ))
        span = Span("1d", days[0]["date"], days[-1]["date"])
        return cls(market, plan, starting_cash, span, tuple(bars), tuple(frames), tuple(events), checks)


class AssistantPlayer(Player):
    tape: AssistantTape

    @cached_property
    def studies(self):
        bank = super().studies
        condition = self.tape.plan.buy
        for index, item in enumerate(bank.menu):
            if item.name == condition.indicator:
                bank.menu[index] = replace(item, params=condition.params)
                break
        return bank


class AssistantPlaybackView(Screen):
    back_label = "策略"
    editable_cost = False
    event_label = "事件"

    @property
    def overlay(self):
        condition = self.p.tape.plan.buy
        if condition.indicator not in ("MA", "EMA"):
            return None
        labels = indicator_lines(condition.indicator)
        line = condition.target if condition.target in labels else condition.line
        if line not in labels:
            return None
        index = labels.index(line)
        bank = self.p.studies
        study = next(item for item in bank.menu if item.name == condition.indicator)
        return f"{condition.indicator}{condition.params[index]}", bank.get(study)[index]

    def price_label(self):
        overlay = self.overlay
        return overlay[0] if overlay else ""

    def price_overlay(self, xs):
        overlay = self.overlay
        if overlay is None:
            return None
        values = overlay[1]
        return [values[i] * self.units if isfinite(values[i]) else None for i in xs]

    def pnl_basis(self):
        return "含模拟费用与滑点"

    def overview_context(self):
        f = self.f
        plan = self.p.tape.plan
        caption = txt(("策略回放  ", BOLD), ((self.stock_name or self.symbol) + "  ", BASE), (plan.name, WHITE))
        if self.side:
            return [caption]
        return [caption, txt((f"目标 {f.target:.0%}   持有 {f.shares:,} 股   权益 ¥{f.equity:,.2f}", WHITE))]

    def no_fills_hint(self):
        if self.f.messages:
            return self.event_text(self.f.messages[-1])
        return "截至当前交易日尚无成交。按 ] 查看下一个事件。"

    @staticmethod
    def event_text(message):
        return txt((message, GOLD if message.startswith("⛔") else BASE))

    def sidebar(self):
        f, t = self.f, self.p.tape
        width = self.side - 4
        sections = [
            ("策略回放", (("引擎", "Nautilus"), ("标的", self.symbol + "  日线"),
                        ("目标仓位", f"{f.target:.0%}"), ("持有股数", f"{f.shares:,}"))),
            ("模拟账户", (("权益", f"{f.equity:,.2f}"), ("现金", f"{f.cash:,.2f}"),
                        ("累计收益", f"{f.pnl / t.starting_cash:+.2%}"), ("最大回撤", f"{f.max_drawdown:.2f}%"))),
            ("成交与费用", (("成交", f"{f.count:,} 笔"), ("拒单", f"{f.blocked:,} 次"),
                          ("费用", f"{f.fees:,.2f}"))),
        ]
        lines = []
        for heading, rows in sections:
            if lines:
                lines.append(rule(width))
            lines.append(txt((heading, BOLD)))
            lines.extend(pair(txt((label, MUTED)), txt((value, WHITE)), width) for label, value in rows)
        return [txt("  ", fit(row, width), "  ") for row in lines]

    def fill_row(self, index=None, fill=None, highlight=False):
        w = self.w
        body = MUTED if fill is None else BASE
        when = "日期（北京）" if fill is None else self.frames[index].time.strftime("%Y-%m-%d")
        side = "方向" if fill is None else "买入" if fill.side > 0 else "卖出"
        shares = "数量（股）" if fill is None else f"{fill.shares:,}"
        px = "成交价" if fill is None else f"{fill.price:,.2f}"
        fee = "费用（元）" if fill is None else f"{fill.fee:,.2f}"
        row = fit(txt((when, body)), 15)
        row.append(side, body if fill is None else GREEN if fill.side > 0 else RED)
        row = pair(row, txt((shares, body)), w - 25)
        row = pair(row, txt((px, body)), w - 12)
        row = pair(row, txt((fee, body)), w)
        if highlight:
            row.stylize_before("on " + TAG)
        return row

    def detail(self):
        p, w = self.p, self.w
        if not p.event_count:
            return [txt(), txt(("尚无成交或拒单", BOLD)), txt("按 ] 或点击时间线，定位后续事件。")]
        index = p.tape.events[p.event_count - 1]
        frame = self.frames[index]
        bar = p.tape.bars[index]
        plan = p.tape.plan
        heading = "成交明细" if frame.fills else "拒单明细"
        day = "当前交易日" if p.cursor == index else f"{p.cursor - index} 根前"
        lines = [txt(), pair(txt((heading, BOLD), ("   " + day, MUTED)),
                             txt((f"{bar.time:%Y-%m-%d %H:%M} 北京", WHITE)), w),
                 txt((f"策略  {plan.name}", WHITE)),
                 txt((f"买入条件  {plan.buy.describe()}", BASE)),
                 txt((f"卖出条件  {plan.sell.describe()}", BASE)),
                 txt((f"开盘价 ¥{price(bar.open, self.units)}   目标仓位 {frame.target:.0%}   "
                      f"收盘持有 {frame.shares:,} 股", WHITE))]
        if index:
            prev = self.frames[index - 1]
            lines.append(txt((f"目标仓位来自 {prev.time:%Y-%m-%d} 收盘信号。", MUTED)))
        if frame.fills:
            lines += [rule(w), self.fill_row(), *(self.fill_row(index, f, True) for f in frame.fills)]
        else:
            lines += [self.event_text(message) for message in frame.messages]
        lines += [txt(), rule(w), txt(("历史事件    [ 上一笔    ] 下一笔", BOLD))]
        for prev_index in reversed(p.tape.events[:p.event_count - 1]):
            if len(lines) >= self.rows:
                break
            previous = self.frames[prev_index]
            self.trade_link(lines, prev_index)
            lines.append(txt((f"{previous.time:%Y-%m-%d}    ", MUTED),
                             (" / ".join(previous.messages), BASE)))
        return lines

    def cost(self):
        p, w, f = self.p, self.w, self.f
        lines = [txt(), pair(txt(("本次回测成本", BOLD)), txt(("按已记录成交统计", MUTED)), w),
                 rule(w), pair(txt(("累计成交", BASE)), txt((f"{f.count:,} 笔", WHITE)), w),
                 pair(txt(("累计费用", BASE)), txt((f"¥{f.fees:,.2f}", WHITE)), w),
                 pair(txt(("净盈亏", BASE)), txt((money(f.pnl), sign(f.pnl))), w),
                 txt(("成交价含模拟滑点，费用包括佣金和卖出印花税。", MUTED)),
                 txt(), txt(("已扣费用后的累计盈亏", BOLD))]
        xs = indices(0, p.cursor, w - AXIS)
        self.chart_area(lines, xs, self.rows - len(lines) - 1)
        return lines + [self.scale(xs, True)]

    def checks(self):
        p, w = self.p, self.w
        lines = [txt(), pair(txt(("本次回测检查", BOLD)), txt(("已完成", GREEN)), w), rule(w)]
        for label, reason in p.tape.checks:
            lines += [pair(txt((label, WHITE)), txt(("通过", GREEN)), w),
                      txt((reason, MUTED)), txt()]
        lines += [txt(("由 NautilusTrader 引擎按开盘滑点撮合、收盘按市价估值。", BASE)),
                  txt(("目标仓位按上一交易日收盘计算，严格执行 T+1 与涨跌停限制。", MUTED))]
        return lines

    def stats(self):
        f, t, w = self.f, self.p.tape, self.w
        exposure = sum(frame.shares > 0 for frame in self.frames[:self.p.cursor + 1]) / (self.p.cursor + 1)
        stats = (("当前权益", f"{f.equity:,.2f}"), ("现金", f"{f.cash:,.2f}"),
                 ("累计盈亏", money(f.pnl)), ("累计收益率", f"{f.pnl / t.starting_cash:+.2%}"),
                 ("最大回撤率", f"{f.max_drawdown:.2f}%"), ("持仓日占比", f"{exposure:.1%}"),
                 ("成交", f"{f.count:,} 笔"), ("拒单", f"{f.blocked:,} 笔"),
                 ("累计费用", f"{f.fees:,.2f}"))
        lines = [pair(txt(("截至当前交易日", BOLD)), txt(("CNY", MUTED)), w), rule(w)]
        lines += [pair(txt((label, MUTED)), txt((value, WHITE)), w) for label, value in stats]
        return lines + [txt(("按 End 查看完整回测。", MUTED))]


class AssistantReplay(TerminalScreen):
    CSS = """
    AssistantReplay { background: #07090b; color: #bec5cd; }
    AssistantReplay #assistant-replay-board {
        width: 100%; height: 100%; overflow: hidden hidden;
    }
    """

    def __init__(self, plan, market, market_name, days, starting_cash, checks, shortcuts, speed_index):
        super().__init__(id="assistant-replay")
        tape = AssistantTape.from_days(market, plan, days, starting_cash, checks)
        self.player = AssistantPlayer(tape, speed_index=speed_index)
        self.player.selected = next((i for i, item in enumerate(self.player.studies.menu)
                                     if item.name == plan.buy.indicator), 0)
        self.market_name = market_name
        self.shortcuts = shortcuts
        self.board = Static("", id="assistant-replay-board", markup=False)
        self.view = None
        self.before = 0.0
        self.carry = 0.0

    def compose(self):
        yield self.board

    def on_mount(self):
        self.reset_clock()
        self.set_interval(1 / 24, self.advance)

    def on_resize(self):
        if self.is_mounted:
            self.call_after_refresh(self.redraw)

    def redraw(self):
        self.view = AssistantPlaybackView(self.player, self.size.width, self.size.height,
                                          self.market_name, shortcuts=self.shortcuts)
        self.board.update(self.view.render())

    def reset_clock(self):
        self.before = monotonic()
        self.carry = 0.0
        self.redraw()

    def advance(self):
        now = monotonic()
        elapsed, self.before = now - self.before, now
        if self.player.playing:
            self.carry += elapsed * self.player.speed
            steps = int(self.carry)
            if steps:
                self.carry -= steps
                self.player.tick(steps)
                self.redraw()

    def on_click(self, event: events.Click):
        if self.view:
            event.stop()
            self._act(self.view.replay_click(event.screen_x, event.screen_y))

    def on_key(self, event: events.Key):
        if self.view:
            action = self.view.replay_key(event)
            if action:
                event.stop()
                event.prevent_default()
                self._act(action)

    def _act(self, action):
        if action == "quit":
            self.app.exit()
        elif action in ("back", "edit"):
            self.player.playing = False
            self.dismiss()
        else:
            if action == "timeline":
                self.view.goto()
            self.reset_clock()
