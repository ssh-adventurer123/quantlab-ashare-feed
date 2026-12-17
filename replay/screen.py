"""Cell-based layout shared by the real terminal and headless tests."""
from rich.text import Text

from .charts import (
    ACTIVE, AXIS, BASE, BOLD, GOLD, GREEN, INK, LINE, MUTED, PANEL, RED, TAG,
    WHITE, chart, fit, indices, pair, price, sign, timescale, txt,
)
from .player import FEES, Player
from .market import FXCM
from .series import CN
from .shortcuts import event_key, key_name
from .stocks import is_stock, quantity
from .studypage import catalog_rows, study_page, stats_page
from .tape import SEED, START, UNITS


def rule(w):
    return txt(("─" * w, LINE))


def keycap(key, name):
    return txt((f" {key} ", f"bold {WHITE} on {TAG}"), (" " + name, BASE))


def money(value):
    return f"{value:+,.2f}" if value else "0.00"


class Screen:
    back_label = "工作台"
    editable_cost = True
    event_label = "成交"

    def __init__(self, player: Player, width, height, market_name=None, *, shortcuts=None):
        self.p = player
        self.f = player.frame
        self.frames = player.tape.frames
        self.fx = player.tape.market == FXCM
        self.stock = is_stock(player.tape.market)
        self.stock_name = (market_name or CN.get(player.tape.market, player.tape.market[2:])) if self.stock else None
        self.size = quantity(player.tape.market) if self.stock else UNITS
        self.cash = "CNY" if self.stock else "USD"
        self.zone = "北京" if self.stock else "UTC"
        self.symbol = player.tape.market[2:] if self.stock else "EUR/USD"
        self.period = player.tape.span.period
        self.units = 100 if self.stock else UNITS
        self.width, self.height = width, height
        self.rows = height - 5
        self.side = min(30, max(22, width // 4)) if width >= 77 else 0
        self.left = self.side + 3 if self.side else 1
        self.w = width - self.left - 1
        self.hits = []
        self.shortcuts = shortcuts
        self.back_width = 17 if width >= 77 else 11
        self.quit_width = keycap(self.cap("q"), "退出").cell_len + 1

    def cap(self, key):
        return self.shortcuts.label("replay", key) if self.shortcuts else key_name(key)

    def click(self, x, y):
        for x0, x1, y0, y1, action in reversed(self.hits):
            if x0 <= x < x1 and y0 <= y < y1:
                action(x - x0)
                return

    def replay_click(self, x, y):
        if y == 0 and x < self.back_width:
            return "back"
        if y == self.height - 1 and x >= self.width - self.quit_width:
            return "quit"
        self.click(x, y)
        return "redraw"

    def replay_key(self, event):
        p = self.p
        if p.goto is not None:
            p.goto_key(event.key, (event.character or "").lower())
            return "redraw"
        pressed = event_key(event)
        key = self.shortcuts.resolve("replay", pressed) if self.shortcuts else pressed
        if key == "q":
            return "quit"
        if p.catalog_original is not None:
            self.catalog_key(key, key)
        elif key in ("b", "e") or (key == "escape" and p.page == 1):
            return "edit" if key == "e" else "back"
        elif key == "t":
            return "timeline"
        elif key == "g":
            self.goto()
        elif key in ("5", "i", "k"):
            p.show(6)
        elif key in ("6", "p"):
            p.show(7)
        elif p.page == 6 and key == "m":
            p.catalog()
        elif p.page == 6 and key in ("up", "down", "tab", "shift+tab"):
            p.study_step(-1 if key in ("up", "shift+tab") else 1, "tab" in key)
        elif key in ("1", "2", "3", "4"):
            p.show(int(key))
        elif key == "space":
            p.toggle()
        elif key in ("left", "right", "pageup", "pagedown"):
            p.seek(p.cursor + {"left": -1, "right": 1, "pageup": -60, "pagedown": 60}[key])
        elif key in ("home", "end"):
            p.seek(0 if key == "home" else p.last)
        elif key in ("[", "]"):
            p.jump(-1 if key == "[" else 1)
        elif key in ("-", "+", "="):
            p.speed_up(-1 if key == "-" else 1)
        elif key == "enter":
            p.show(1 if p.page == 2 else 2)
        elif key == "z":
            self.zoom()
            if p.page != 6:
                p.page = 1
        elif key == "c":
            if p.page == 3 and self.editable_cost:
                p.change_fee(1)
            else:
                p.show(3)
        elif key == "escape":
            p.show(1)
        elif key == "?":
            p.show(1 if p.page == 5 else 5)
        else:
            return None
        return "redraw"

    def catalog_key(self, key, char):
        p = self.p
        if key in ("escape", "enter") or char == "m":
            p.catalog(cancel=key == "escape")
        elif key in ("left", "right", "tab", "shift+tab"):
            p.study_step(-1 if key in ("left", "shift+tab") else 1, "tab" in key)
        elif key in ("up", "down"):
            rows = list(catalog_rows(p.studies.menu, self.w))
            i = next(i for i, row in enumerate(rows) if p.selected in row)
            row = rows[(i + (1 if key == "down" else -1)) % len(rows)]
            p.selected = row[min(len(row) - 1, rows[i].index(p.selected))]

    def scale(self, xs, full_day=False):
        if self.stock:
            return timescale(self.p.tape.bars, xs, True, closing=True)
        return timescale(self.frames, xs, full_day)

    def header(self):
        p = self.p
        line = txt((f"  ‹ {self.cap('b')}  {self.back_label}      " if self.width >= 77 else
                    f" ‹ {self.back_label}   ", BOLD))
        self.back_width = line.cell_len
        for i, name in enumerate(("回放", "成交", "成本", "检查", "指标", "统计"), 1):
            page = i if i < 5 else i + 1
            begin = line.cell_len
            caption = f" {i} {name} " if self.width >= 95 else f"{i} {name}"
            line.append(caption, ACTIVE if p.page == page else MUTED)
            self.hits.append((begin, line.cell_len, 0, 1, lambda _, n=page: p.show(n)))
            line.append(" ")
        state = "▶ 播放" if p.playing else ("■ 结束" if p.cursor == p.last else "‖ 暂停")
        right = txt()
        if self.width >= 109:
            right.append((self.stock_name or ("FXCM" if self.fx else "合成")) + " SIM   ", MUTED)
        if self.width >= 83:
            right.append(f"{p.speed:>3} 根/s   ", BASE)
        right.append(f"{state}  ", GREEN if p.playing else GOLD if p.cursor < p.last else WHITE)
        line = pair(line, right, self.width)
        line.stylize_before("on " + PANEL)
        if p.catalog_original is None:
            self.hits.append((self.width - 9, self.width, 0, 1, lambda _: p.toggle()))
        return line

    def timeline(self):
        p = self.p
        if p.goto is not None:
            return fit(txt(("  跳到 ", WHITE), (p.goto + "_  ", GOLD), (p.jump_error or "YYYYMMDD 或 YYYYMMDDHHMM    Enter 确认  Esc 取消", MUTED)), self.width)
        stamp = p.tape.bars[p.cursor].end if self.stock else self.f.time
        date = stamp.strftime("%Y-%m-%d %H:%M" if self.stock else "%m-%d %H:%M")
        left = txt(("  " + date, BOLD), (" " + self.zone + "   ", MUTED))
        right = txt((f"   {p.cursor + 1:>6,}", WHITE), (f" / {p.last + 1:,}  ", MUTED))
        span = self.width - left.cell_len - right.cell_len
        at = round((span - 1) * p.cursor / p.last) if p.last else span - 1
        self.hits.append((left.cell_len, left.cell_len + span, self.height - 2,
                          self.height - 1, lambda x: p.seek(round(x * p.last / (span - 1)))))
        return txt(left, ("━" * at, BASE), ("●", WHITE), ("─" * (span - at - 1), LINE), right)

    def controls(self):
        p = self.p
        toggle = "暂停" if p.playing else "重播" if p.cursor == p.last else "播放"
        items = [(self.cap("space"), toggle, p.toggle), ("← →", "逐根", None),
                 ("[ ]", self.event_label, None)]
        if p.catalog_original is not None:
            items = [("Enter", "选用", p.catalog), ("Tab", "分组", lambda: p.study_step(1, True)),
                     ("Esc", "取消", lambda: p.catalog(cancel=True))]
        elif p.page == 6:
            items += [(self.cap("m"), "目录", p.catalog), ("Tab", "分组", lambda: p.study_step(1, True)),
                      ("↑ ↓", "指标", lambda: p.study_step(1)), (self.cap("g"), "定位", self.goto)]
        elif p.page == 3:
            if self.editable_cost:
                items.append((self.cap("c"), "调成本", lambda: p.change_fee(1)))
            items.append(("End", "看全程", lambda: p.seek(p.last)))
        elif p.page == 1:
            items += [("Enter", "拆解", lambda: p.show(2)), ("- +", "变速", None),
                      (self.cap("z"), "缩放", self.zoom)]
        else:
            items += [("Esc", "回放", lambda: p.show(1)),
                      ("End", "看全程", lambda: p.seek(p.last))]
        items += [(self.cap("g"), "定位", self.goto)] if p.page != 6 else []
        if p.catalog_original is None:
            items += [("?", "帮助", lambda: p.show(5))]
        line = txt(" ")
        for key, name, action in items:
            item = keycap(key, name)
            if line.cell_len + item.cell_len + self.quit_width + 1 > self.width:
                break
            start = line.cell_len
            line.append(item)
            if action:
                self.hits.append((start, line.cell_len, self.height - 1, self.height,
                                  lambda _, fn=action: fn()))
            else:
                adjust = {"[ ]": p.jump, "- +": p.speed_up,
                          "← →": lambda d: p.seek(p.cursor + d)}[key]
                self.hits.append((start, line.cell_len, self.height - 1, self.height,
                                  lambda x, fn=adjust: fn(-1 if x < 2 else 1)))
            line.append("  ")
        result = pair(line, txt(keycap(self.cap("q"), "退出"), " "), self.width)
        result.stylize_before("on " + PANEL)
        return result

    def goto(self):
        self.p.playing = False
        self.p.goto = self.p.jump_error = ""

    def zoom(self):
        self.p.zoom = self.p.zoom * 2 if self.p.zoom < 4 else 1

    def sidebar(self):
        f = self.f
        width = self.side - 4

        def item(label, value, color=WHITE):
            return pair(txt((label, MUTED)), txt((value, color)), width)

        def title(name, detail):
            return pair(txt((name, BOLD)), txt((detail, MUTED)), width)

        pos = {1: "多头", 0: "空仓", -1: "空头"}[f.position]
        size = f"{self.size:,}" if f.position else "0"
        spec = self.p.tape.spec
        digits = 2 if self.stock else 5
        strategy = [title("双均线", spec.label),
                    item(f"快线 {spec.fast}", f"{f.fast:.{digits}f}" if f.ready else "预热中"),
                    item(f"慢线 {spec.slow}", f"{f.slow:.{digits}f}" if f.ready else "预热中")]
        position = [title("当前持仓", "股" if self.stock else "EUR"), item("方向", pos + " " + size, sign(f.position)),
                    item("开仓价", price(f.entry, self.units) if f.entry else "—"),
                    item("浮动盈亏", money(f.pnl - f.realized), sign(f.pnl - f.realized))]
        account = [title("模拟账户", self.cash), item("权益", f"{START + f.pnl:,.2f}"),
                   item("已实现", money(f.realized), sign(f.realized)),
                   item("总盈亏", money(f.pnl), "bold " + sign(f.pnl)),
                   item("回撤", money(f.drawdown), sign(f.drawdown)),
                   item("成交", f"{f.count:,} 笔")]
        context = [title("运行条件", "SIM"), item("行情", self.symbol + " " + self.period),
                   item("成本", "含点差" if self.fx else "0 " + self.cash), item("三项检查", "未运行", GOLD)]
        groups = [strategy, position, account, context]
        if self.rows < 22:
            context[:] = [item("A 股模拟", "T+1") if self.stock else item("FXCM 历史", "含点差") if self.fx else item("合成数据", "零费用"),
                          item("检查", "未运行", GOLD)]
        if self.rows < 20:
            account.pop(4)
        if self.rows >= 29:
            strategy.insert(1, item("标的", self.symbol))
            context.insert(1, item("引擎", "Nautilus"))
        extra = self.rows - sum(map(len, groups)) - 3
        result = []
        for i, section in enumerate(groups):
            if i:
                if extra >= 7:
                    result.append(txt())
                result.append(rule(width))
            if extra >= 4 or (i == 0 and extra >= 1):
                result.append(txt())
            result += section
        return [txt("  ", fit(row, width), "  ") for row in result]

    def render(self):
        self.hits.clear()
        w, h = self.width, self.height
        if w < 68 or h < 23:
            self.p.playing = False
            small = [txt((" QUANT LAB", BOLD)), txt(" 请扩大终端至 68 × 23 以上"),
                     txt(f" 当前 {w} × {h}  /  {self.cap('space')} 继续  {self.cap('q')} 退出")]
            return Text("\n").join(fit(line, w) for line in small[:h])
        pages = (self.overview, self.detail, self.cost, self.checks, self.help_page,
                 lambda: study_page(self), self.stats)
        content = pages[self.p.page - 1]()
        side = self.sidebar() if self.side else []
        lines = [self.header(), rule(w)]
        for i in range(self.rows):
            row = txt()
            if self.side:
                row.append(fit(side[i] if i < len(side) else txt(), self.side))
                row.append("│", LINE)
            row.append("  " if self.side else " ")
            row.append(fit(content[i] if i < len(content) else txt(), self.w))
            lines.append(fit(row, w))
        lines += [rule(w), self.timeline(), self.controls()]
        return Text("\n").join(lines)

    def chart_area(self, lines, xs, height, *, prices=False, cost=False):
        """Keep the x-axis and seek targets aligned for price and P&L."""
        p = self.p
        columns = self.w - AXIS
        sampled = [self.frames[i] for i in xs]
        marks, secondary = {}, None
        targets = xs.copy()
        if prices:
            series = [f.close for f in sampled]
            secondary = self.price_overlay(xs)
            for i in p.tape.events[:p.event_count]:
                if i >= xs[0] and self.frames[i].fills:
                    x = round((i - xs[0]) * (columns - 1) / max(1, p.cursor - xs[0]))
                    marks[x] = self.frames[i].fills[-1].side
                    targets[x] = i
                    series[x] = self.frames[i].close
        elif cost:
            series = [f.pnl - f.count * p.fee for f in sampled]
            secondary = [f.pnl for f in sampled]
        else:
            series = [f.pnl for f in sampled]
        y = 2 + len(lines)
        self.hits.append((self.left, self.left + columns, y, y + height,
                          lambda x: p.seek(targets[x])))
        lines += chart(series, height, secondary=secondary, prices=prices, marks=marks,
                       fractional=cost and p.fee % 1 != 0, scale_by=self.units)

    def price_overlay(self, xs):
        return [self.frames[i].slow * self.units if self.frames[i].ready else None for i in xs]

    def price_label(self):
        return f"EMA{self.p.tape.spec.slow}"

    def pnl_basis(self):
        return "含点差  ·  零佣金" if self.fx else "零费用  ·  按收盘价估值"

    def overview_context(self):
        return []

    def no_fills_hint(self):
        p, f = self.p, self.f
        if f.ready:
            return "空仓，等待可执行的做多信号。" if self.stock else "已预热，等下一根开盘。"
        if p.cursor == p.last:
            return f"共 {p.last + 1} 根，慢线需要 {p.tape.spec.slow} 根。按 {self.cap('t')} 调整周期。"
        return f"等待第 {p.tape.spec.slow} 根收盘，慢线正在预热。"

    def overview(self):
        w, p, f = self.w, self.p, self.f
        cols = w - AXIS
        xs = indices(max(0, p.cursor - (cols - 1) * p.zoom), p.cursor, cols)
        gap = int(self.rows >= 27)
        fills = min(7, max(2, (self.rows - 8) // 4))
        context = self.overview_context()
        plot_space = self.rows - gap - fills - 7 - len(context)
        pnl_h = max(3, plot_space // 3)
        price_h = plot_space - pnl_h
        title = txt((self.symbol, BOLD), (f" {self.period} Bid " if self.fx else f"  {self.period}   ", MUTED),
                    (price(f.close, self.units), WHITE))
        legend = txt()
        overlay_label = self.price_label()
        if w >= 50 and overlay_label:
            legend.append(overlay_label + "   ", MUTED)
        legend.append("▲ 买", GREEN).append("   ").append("▼ 卖", RED)
        if w >= 59:
            legend.append(f"   {p.cursor - xs[0] + 1} 根", MUTED)
        lines = [txt()] * gap + context + [pair(title, legend, w)]
        self.chart_area(lines, xs, price_h, prices=True)
        cross_day = self.frames[xs[0]].time.date() != f.time.date()
        lines += [self.scale(xs, cross_day), rule(w)]
        lines += [pair(txt(("累计盈亏", BOLD), ("  " + self.cash + "   ", MUTED),
                           (money(f.pnl), "bold " + sign(f.pnl))),
                       txt((self.pnl_basis(), MUTED)), w)]
        self.chart_area(lines, xs, pnl_h)
        lines += [rule(w), pair(txt(("最近成交", BOLD), (f"   累计 {f.count} 笔", MUTED)),
                                txt(("选择一行查看原因  ↵", MUTED)), w)]
        lines.append(self.fill_row())
        remaining = fills
        for i in reversed(p.tape.events[:p.event_count]):
            for fill in self.frames[i].fills:
                if not remaining:
                    return lines
                self.trade_link(lines, i)
                lines.append(self.fill_row(i, fill, highlight=i == p.cursor))
                remaining -= 1
        if not f.count:
            lines.append(txt((self.no_fills_hint(), MUTED)))
        return lines

    def stats(self):
        return stats_page(self)

    def trade_link(self, lines, index):
        def open_trade(_):
            self.p.seek(index)
            self.p.show(2)
        y = 2 + len(lines)
        self.hits.append((self.left, self.left + self.w, y, y + 1, open_trade))

    def fill_row(self, index=None, fill=None, highlight=False):
        header = fill is None
        when = "时间 " + self.zone if header else self.frames[index].time.strftime("%m-%d %H:%M")
        action = "动作" if header else fill.action
        side = "方向" if header else "买入" if fill.side == 1 else "卖出"
        amount = "数量" if header else f"{self.size:,}"
        px = "成交价" if header else price(fill.price, self.units)
        profit = "平仓盈亏" if header else "—" if fill.profit is None else money(fill.profit)
        body = MUTED if header else BASE
        row = txt((when, body))
        row = fit(row, 13)
        row.append(side, body if header else sign(fill.side))
        row.append("  " + action, body)
        if self.w >= 54:
            row = pair(row, txt((amount, body)), self.w - 22)
        row = pair(row, txt((px, body)), self.w - 13)
        row = pair(row, txt((profit, body if header else sign(fill.profit or 0))), self.w)
        if highlight:
            row.stylize_before("on " + TAG)
        return row

    def detail(self):
        p, w = self.p, self.w
        if not p.event_count:
            return [txt(), txt(("尚未成交", BOLD)), txt(),
                    txt(f"慢线需要 {p.tape.spec.slow} 根。按 ] 查看后续成交。")]
        i = p.tape.events[p.event_count - 1]
        f = self.frames[i]
        first = p.event_count == 1
        last = not self.stock and i == p.last and f.position == 0
        signal = i - 1 if (self.fx or self.stock) and not last else i
        title = "结束平仓" if last else "首次开仓" if first else "多转空" if f.position < 0 else "空转多"
        if self.stock:
            title = "买入开仓" if f.position else "卖出平仓"
        stamp = f.time.strftime("%m-%d %H:%M ") + self.zone
        label = "当前成交" if p.cursor == i else f"{p.cursor - i} 根前"
        lines = [txt(), pair(txt((label + "   ", MUTED), (title, BOLD)),
                             txt((stamp, WHITE)), w), txt()]
        if self.stock:
            reason = (f"快线不低于慢线，买入 {self.size} 股。" if f.position else
                      f"快线低于慢线，卖出可用的 {self.size} 股。")
        elif last:
            reason = "回测结束，策略主动平掉剩余仓位。"
        elif first:
            reason = "慢线完成预热，比较两条均线后首次开仓。"
        else:
            move = "上穿" if f.position > 0 else "下穿"
            reason = f"快线{move}慢线，先{f.fills[0].action}，再{f.fills[-1].action}。"
        lines += [txt((reason, WHITE)), txt()]
        for j in (signal - 1, signal):
            bar = self.frames[j]
            cmp = "≥" if bar.fast >= bar.slow else "<"
            digits = 4 if self.stock else 7
            detail = (f"EMA{p.tape.spec.fast}  {bar.fast:.{digits}f}  {cmp}  EMA{p.tape.spec.slow}  {bar.slow:.{digits}f}"
                      if bar.ready else "慢线预热中")
            stamp = p.tape.bars[j].end if self.stock else bar.time
            fmt = "%m-%d" if self.stock and self.period in ("1d", "1w", "1mo", "1q", "1y") else "%H:%M"
            lines.append(pair(txt((stamp.strftime(fmt), MUTED)),
                              txt((detail, WHITE if signal == j else MUTED)), w))
        if self.rows >= 24 and not first and not last:
            xs = indices(max(p.tape.spec.slow - 1, signal - 30), signal, w - AXIS)
            gaps = [(self.frames[x].fast - self.frames[x].slow) * self.units for x in xs]
            lines += [txt(), pair(txt(("快慢线之差", BOLD), ("  单位 0.01" if self.stock else "  单位 0.00001", MUTED)),
                                  txt(("负值触发卖出信号" if self.stock else "正值偏多  /  负值偏空", MUTED)), w)]
            height = min(6, self.rows - 21)
            y = 2 + len(lines)
            self.hits.append((self.left, self.left + len(xs), y, y + height,
                              lambda x: p.seek(xs[x])))
            lines += chart(gaps, height, fractional=True)
            lines += [self.scale(xs)]
        lines += [txt(), rule(w), self.fill_row()]
        lines += [self.fill_row(i, fill, True) for fill in f.fills]
        if f.fills[0].closing:
            prior = self.frames[i - 1]
            delta = f.fills[0].profit
            a, b = (f.fills[0].price, prior.entry)
            if prior.position < 0:
                a, b = b, a
            lines += [txt(), txt((f"({price(a, self.units)} - {price(b, self.units)}) × {self.size:,} = ", BASE),
                                 (f"{delta:+,} {self.cash}", sign(delta)))]
        note = "同一根 K 线内决策和成交，费用为零。"
        if self.fx:
            note = ("末根收盘强制平仓，含点差。" if last else
                    f"{self.frames[signal].time:%m-%d %H:%M} 收盘信号，次根开盘成交。")
        if self.stock:
            when = p.tape.bars[signal].end
            note = f"{when:%m-%d %H:%M} 收盘信号，次根开盘成交。"
        lines += [txt(), txt((note, GOLD))]
        if self.rows - len(lines) >= 5 and not first:
            lines += [txt(), rule(w), txt(("历史交易   ", BOLD), ("[ 上一次    ] 下一次", MUTED))]
            for idx in reversed(p.tape.events[:p.event_count - 1]):
                if len(lines) >= self.rows:
                    break
                self.trade_link(lines, idx)
                bar = self.frames[idx]
                label = " → ".join(fill.action for fill in bar.fills)
                lines.append(pair(txt((bar.time.strftime("%m-%d %H:%M    "), MUTED), label),
                                  txt((price(bar.fills[-1].price, self.units), BASE)), w))
        return lines

    def cost(self):
        p, w, f = self.p, self.w, self.f
        net = f.pnl - f.count * p.fee
        gap = int(self.rows >= 22)
        lines = [txt()] * gap
        lines += [pair(txt(("成本实验", BOLD), ("  /  " + self.cash, MUTED)),
                       txt(("只改估算，保留原始成交", GOLD)), w), txt()]
        step = w // len(FEES)
        choices = txt()
        for n, fee in enumerate(FEES):
            x = self.left + step * n
            self.hits.append((x, x + step, len(lines) + 2, len(lines) + 3,
                              lambda _, index=n: setattr(p, "fee_index", index)))
            choices.append((f"{fee:.2f}" if self.stock else f"${fee:.2f}").center(step), ACTIVE if n == p.fee_index else f"{BASE} on {TAG}")
        lines += [choices, txt((f"每笔额外费用  ·  {self.cap('c')} 切换", MUTED)), txt()]
        for name, value in [("含点差盈亏" if self.fx else "原始盈亏", f.pnl),
                            (f"{f.count} 笔 × {p.fee:.2f}", -f.count * p.fee),
                            ("扣费后盈亏", net)]:
            lines.append(pair(txt((name, BASE)), txt((money(value), "bold " + sign(value))), w))
        lines += [txt(), rule(w),
                  pair(txt(("累计盈亏", BOLD)), txt(("灰线为原始值  /  彩线为估算", MUTED)), w)]
        xs = indices(0, p.cursor, w - AXIS)
        self.chart_area(lines, xs, self.rows - len(lines) - 3, cost=True)
        lines += [self.scale(xs, p.cursor >= 1440), txt()]
        hint = "按 End 查看整段回测。"
        if p.cursor == p.last:
            hint = f"每笔成本约 {f.pnl / f.count:.3f} {self.cash} 时盈亏平衡。" if f.pnl > 0 and f.count else "已到回放终点。"
        lines += [txt((hint + "未模拟滑点。", MUTED))]
        return lines

    def checks(self):
        p, w = self.p, self.w
        lines = [txt(), pair(txt(("结果依据", BOLD)), txt(("仅限本地模拟", GOLD)), w),
                 txt(), txt(("期末余额核对", BOLD), ("    一致", GREEN)),
                 txt(("逐笔重算与引擎账户的最终余额相同。", BASE)),
                 txt(("这项核对不涵盖以下三项检查。", MUTED))]
        checks = [
            ("未来数据", "改变后续行情，观察此前的决定会不会变。"),
            ("交易成本", "独立重算费用和滑点。成本页仅供试算。"),
            ("样本外回测", "在未参与调参的行情中重新运行策略。"),
        ]
        for name, detail in checks:
            if self.rows >= 24:
                lines.append(txt())
            lines += [rule(w), pair(txt((name, WHITE)), txt(("未运行", GOLD)), w),
                      txt((detail, BASE))]
        source = self.stock_name or ("FXCM" if self.fx else f"seed {SEED}")
        basis = ("历史买卖报价  ·  次根成交  ·  含点差" if self.fx else
                 "合成 EUR/USD  ·  1m  ·  同根成交  ·  零费用")
        if self.stock:
            basis = "A 股  ·  只做多  ·  T+1  ·  未计税费分红"
            lines[4] = txt("逐笔重算与引擎期末现金相同，持仓按收盘价估值。")
        basis = basis.replace("1m", self.period)
        lines += [txt(), txt((f"NautilusTrader  {p.tape.version}    SIM  /  {source}", MUTED)),
                  txt((basis, MUTED))]
        return lines

    def help_page(self):
        lines = [txt(), txt(("键盘与鼠标", BOLD)), rule(self.w)]
        for key, action in [
            ("1 至 6", "回放、成交、成本、检查、指标、统计"),
            (f"{self.cap('m')} / Tab", "指标页打开目录 / 切换分组"),
            (f"{self.cap('g')} / {self.cap('t')}",
             "跳到日期 / 返回工作台改周期" if self.editable_cost else "跳到日期"),
            (self.cap("space"), "播放 / 暂停，结束后从头重播"),
            ("←  →", "前后移动一根 K 线"),
            ("[  ]", f"跳到上一次 / 下一次{self.event_label}"),
            ("Home  End", "前往开头 / 结尾"),
            ("PgUp  PgDn", "前后移动 60 根 K 线"),
            ("-  +", "改变回放速度"),
            (self.cap("z"), "切换图表跨度，1 / 2 / 4 倍"),
            ("Enter", "拆解最近一次交易"),
            (self.cap("c"), "切换每笔费用假设" if self.editable_cost else "查看本次回测成本"),
            (f"{self.cap('b')} / {self.cap('e')}",
             "回工作台 / 修改本次策略参数" if self.editable_cost else "返回策略助手"),
            (self.cap("q"), "退出"),
        ]:
            lines.append(txt((key.ljust(15), WHITE), (action, BASE)))
        lines += [txt(), txt(("可点顶部页签、曲线、成交行或底部进度条。", MUTED))]
        return lines
