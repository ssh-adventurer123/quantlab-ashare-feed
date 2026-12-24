"""Textual workbench presentation. Click regions share keyboard commands."""
from rich.text import Text

from .bulk import provider_name
from .charts import (
    GREEN,
    ACTIVE, AXIS, BASE, BOLD, GOLD, LINE, MUTED, PANEL, TAG, WHITE,
    chart, fit, indices, pair, price, sign, txt,
)
from .agent_rules import INDICATORS, Plan
from .desk import AGENT, COMPARE, DATA, HOME, NAV, SETTINGS, STRATEGIES
from .player import SPEEDS
from .market import FXCM, SIZE
from .series import limits, native, cn_candles
from .stocks import FILTERS, is_stock, quantity
from .screen import keycap, money, rule
from .shortcuts import DEFAULTS
from .workspace import Result, TEMPLATES

BUTTON = f"bold {WHITE} on {TAG}"


def spark(values, width):
    low, high = min(values), max(values)
    return "".join("▁▂▃▄▅▆▇█"[round((values[i] - low) * 7 / max(1, high - low))]
                   for i in indices(0, len(values) - 1, width))


def highlight(line, width):
    row = fit(line, width)
    row.stylize_before("on " + TAG)
    return row


def samples(values, width):
    return [values[i] for i in indices(0, len(values) - 1, width)]


class Dashboard:
    def __init__(self, desk, width, height):
        self.d, self.store = desk, desk.store
        self.width, self.height = width, height
        self.side = min(24, max(16, width // 5))
        self.pad = 3 if width >= 104 else 2
        self.x = self.side + self.pad + 1
        self.w, self.h = width - self.x - self.pad, height - 5
        self.hits = []
        self.lines = []

    @property
    def feed(self):
        return self.store.name(self.store.market)

    @property
    def symbol(self):
        return self.store.market[2:] if self.store.stock else "EUR/USD"

    @property
    def cash(self):
        return "CNY" if self.store.stock else "USD"

    @property
    def interval(self):
        return self.store.span.period

    @property
    def dataset(self):
        return f"{self.symbol}  {self.store.span.label(self.store.market, self.store.root)}"

    @property
    def execution(self):
        if self.store.stock:
            return f"只做多  ·  T+1  ·  {quantity(self.store.market)} 股  ·  零费用"
        return "次根成交  ·  含点差  ·  零佣金" if self.store.historical else "同根成交  ·  零费用"

    def click(self, x, y):
        for left, top, end, key, value in reversed(self.hits):
            if y == top and left <= x < end:
                return key, value
        return None

    def add(self, line=None, action=None, selected=False):
        if action:
            self.hits.append((self.x, len(self.lines) + 2, self.x + self.w, *action))
        line = line or txt()
        self.lines.append(highlight(line, self.w) if selected else fit(line, self.w))

    def title(self, title, note=""):
        if self.h >= 23:
            self.add()
        self.add(pair(txt((title, BOLD)), txt((note, MUTED)), self.w))
        self.add()

    def heading(self, title, note=""):
        self.add(pair(txt((title, BOLD)), txt((note, MUTED)), self.w))
        self.add(rule(self.w))

    def cap(self, key):
        group = "data" if self.d.bulk and f"data.{key}" in DEFAULTS else "desk"
        return self.d.shortcuts.label(group, key)

    def assistant_cap(self, key):
        return self.d.shortcuts.label("assistant", key)

    def actions(self, *buttons):
        line = txt()
        for i, (label, key) in enumerate(buttons):
            command = "r" if key == "demo" else key
            if label.startswith(command.upper() + " ") and len(command) == 1:
                label = self.cap(command) + label[1:]
            if i:
                line.append("  ")
            left = self.x + line.cell_len
            line.append(" " + label + " ", ACTIVE if not i else BUTTON)
            self.hits.append((left, len(self.lines) + 2, self.x + line.cell_len, key, None))
        self.add(line)

    def sidebar(self):
        rows = [txt() for _ in range(self.h)]
        w = self.side - 2
        top = 1 if self.h >= 23 else 0
        step = 2 if self.h >= 25 else 1
        rows[top] = txt(("  WORKSPACE", MUTED))
        slots = [top + 2 + step * i for i in range(5)]
        block = slots[-1] + 2
        rows[block] = txt(" ", rule(w))
        rows[block + 1] = txt(("  AGENT", MUTED))
        slots.extend((block + 2, self.h - 2))
        if self.h >= 26:
            rows[-5] = txt(" ", rule(w))
            rows[-4] = txt(("  " + self.feed, MUTED))
        for i, y in enumerate(slots):
            active = self.d.tab == i
            label = NAV[i]
            entry = txt((" › " if active else "   ", WHITE),
                        (label, BOLD if active else BASE))
            entry = pair(entry, txt((str(i+1) + " ", WHITE if active else MUTED)), w)
            rows[y] = txt(" ", highlight(entry, w) if active else entry)
            self.hits.append((0, y + 2, self.side, "go", i))
        return rows

    def footer(self):
        d = self.d
        keys = [("N", "新建", "n"), ("R", "运行", "r"), ("Enter", "打开", "enter"),
                ("Tab", "切页", "tab"), ("?", "帮助", "?"), ("Q", "退出", "q")]
        keys.insert(1, ("T", "周期", "t"))
        if d.bulk and d.busy:
            keys = [("Esc", "停止", "escape")]
        elif d.bulk and d.bulk_path is not None:
            keys = [("Enter", "导入", "enter"), ("Ctrl+U", "清空", "ctrl+u"), ("Esc", "返回", "escape")]
        elif d.bulk:
            keys = [("H", "同花顺", "h"), ("D", "通达信", "d"), ("I", "导入", "i"), ("E", "导出", "e"),
                    ("S", "股票池", "s"), ("Esc", "返回", "escape"), ("Q", "退出", "q")]
        elif d.busy:
            keys = []
        elif d.picker:
            keys = [("Enter", "选用", "enter"), ("Space", "自选", "space"), ("Tab", "分类", "tab"),
                    ("Ctrl+U", "清空", "ctrl+u"), ("Esc", "返回", "escape"), ("Ctrl+R", "更新名录", "ctrl+r")]
        elif d.timeline:
            keys = [("Enter", "应用", "enter"), ("R", "应用并运行", "r"),
                    ("X", "全时段", "x"), ("Esc", "取消", "escape")]
        elif d.help:
            keys = [("Esc", "返回", "escape")]
        elif d.path is not None:
            keys = [("Enter", "读取配置", "enter"), ("Esc", "取消", "escape")]
        elif d.form:
            keys = [("Enter", "保存并运行", "run"), ("Ctrl+S", "仅保存", "save"),
                    ("Esc", "取消", "escape")]
        elif d.tab == AGENT:
            keys = [("A", "策略助手", "a"), ("S", "选股", "s"), ("I", "导入 EMA", "i"),
                    ("Esc", "首页", "escape"), keys[-1]]
        elif d.tab == COMPARE:
            keys = [("← →", "选择列", "right"), ("↑ ↓", "更换实验", "down"),
                    ("Enter", "打开", "enter"), ("Esc", "首页", "escape"), keys[-1]]
        elif d.tab == DATA:
            keys = [("U", "全市场", "u"), ("S", "股票池", "s"), ("← →", "切换", "right"), ("T", "周期", "t"), ("R", "运行", "r"),
                    ("Esc", "首页", "escape"), keys[-1]]
        elif d.tab != HOME:
            keys.insert(0, ("Esc", "首页", "escape"))
            if d.tab == SETTINGS:
                keys = [("J", "快捷键", "shortcuts"), ("↑ ↓", "选择", "down"),
                        ("← →", "调整", "right"), keys[0], keys[-1]]
        line = txt(" ")
        for key, name, command in keys:
            if len(command) == 1 and key == command.upper():
                key = self.cap(command)
            item = keycap(key, name)
            if line.cell_len + item.cell_len > self.width:
                break
            start = line.cell_len
            line.append(item)
            self.hits.append((start, self.height - 1, line.cell_len, command, None))
            line.append("  ")
        result = fit(line, self.width)
        result.stylize_before("on " + PANEL)
        return result

    def render(self):
        d = self.d
        self.lines.clear()
        self.hits.clear()
        if self.width < 68 or self.height < 23:
            msg = [txt((" QUANT LAB", BOLD)), txt(" 请扩大终端至 68 × 23 以上"),
                   txt(f" 当前 {self.width} × {self.height}")]
            return Text("\n").join(fit(row, self.width) for row in msg[:self.height])
        side = self.sidebar()
        head = txt(("  ▂▄▆  QUANT LAB", BOLD))
        if self.width >= 84:
            head.append("    /    " + ("数据中心" if d.bulk else "股票池" if d.picker else NAV[d.tab]), MUTED)
        head = pair(head, txt(("● 本地   ", BASE), (" SIM ", ACTIVE),
                             ("  " + self.feed + "  " + self.interval + "  ", MUTED)), self.width)
        head.stylize_before("on " + PANEL)
        self.hits.append((0, 0, self.side, "go", HOME))
        if d.bulk:
            self.bulk_page()
        elif d.busy:
            self.add()
            self.title(d.busy, "SIM")
            self.add(txt(("正在获取和校验行情数据…" if d.picker else "正在准备完整的回放记录…", BASE)))
        elif d.picker:
            self.picker()
        elif d.timeline:
            self.timeline()
        elif d.help:
            self.help_page()
        elif d.form:
            self.edit()
        elif d.path is not None:
            self.import_file()
        else:
            (self.home, self.strategies, self.data, self.compare,
             self.history, self.agent, self.settings)[d.tab]()
        result = [head, rule(self.width)]
        for i in range(self.h):
            content = self.lines[i] if i < len(self.lines) else txt()
            row = txt(fit(side[i], self.side), ("│", LINE), " " * self.pad, content)
            result.append(fit(row, self.width))
        hint = d.message or self.hint()
        status = txt(("  " + hint, GOLD if d.error else MUTED))
        result += [rule(self.width), fit(status, self.width), self.footer()]
        return Text("\n").join(result)

    def hint(self):
        d = self.d
        if d.bulk:
            if d.busy:
                return "校验完成后自动启用，原有个人记录保留"
            if d.bulk_path is not None:
                return "粘贴 .qlpack 或 hsjday.zip 完整路径，按 Enter 导入"
            return f"{self.cap('h')} 同花顺同步    {self.cap('a')} 策略助手    {self.cap('s')} 股票池    Esc 返回"
        if d.busy:
            return "正在连接公开数据源，原有行情会保留" if d.picker else "NautilusTrader   /   本地计算中"
        if d.picker:
            return "↑ ↓ 选择   PgUp PgDn 翻页   Ctrl+G 全市场   Ctrl+R 更新名录"
        if d.timeline:
            return "↑ ↓ 换字段   ← → 调整   日期输入 8 位数字   X 全时段"
        if d.form:
            return "↑ ↓ 选择字段    ← → 调周期    直接输入替换    名称可留空"
        if d.path is not None:
            return "粘贴本机 JSON 文件路径，按 Enter 预览。Ctrl+U 清空"
        if d.help:
            return "按 Esc 返回工作区"
        cap = self.cap
        return (f"{cap('u')} 全市场导入    {cap('s')} 股票池    {cap('t')} 时间线    {cap('k')} 看指标",
                f"↑ ↓ 选择策略    {cap('r')} 回测    {cap('a')} 35指标搭建    {cap('e')} 调参    {cap('n')} 新建EMA",
                f"{cap('u')} 全市场    {cap('s')} 股票池    {cap('f')} 下载分时    {cap('k')} 指标",
                "← → 选 A 或 B    ↑ ↓ 更换实验    Enter 打开所选列",
                f"↑ ↓ 选择记录    Enter 回放    {cap('e')} 派生新配置    {cap('r')} 重新运行",
                f"Enter 打开策略助手    {cap('s')} 选股    {cap('t')} 调整回测日期",
                "J 管理快捷键    ← → 调整回放")[d.tab]

    def strategy_head(self):
        line = txt(("  策略名称", MUTED))
        line = fit(line, self.name_width())
        line.append("参数", MUTED)
        if self.w >= 64:
            line = fit(line, self.name_width() + 15)
            line.append("行情", MUTED)
        self.add(pair(line, txt(("三项检查 ", MUTED)), self.w))

    def name_width(self):
        return min(31, max(18, self.w // 3))

    def strategy_row(self, i, spec):
        selected = i == self.d.cursor
        if isinstance(spec, Plan):
            line = txt(("› " if selected else "  ", WHITE), (spec.name, BOLD if selected else BASE))
            line.truncate(self.name_width() - 1, overflow="ellipsis")
            line = fit(line, self.name_width())
            line.append(f"35指标·{spec.group}", BASE)
            if self.w >= 64:
                line = fit(line, self.name_width() + 15)
                line.append(f"{self.symbol}  1d", MUTED)
            self.add(pair(line, txt(("Nautilus ", GREEN)), self.w), ("row", i), selected)
            return
        line = txt(("› " if selected else "  ", WHITE), (spec.name, BOLD if selected else BASE))
        line.truncate(self.name_width() - 1, overflow="ellipsis")
        line = fit(line, self.name_width())
        line.append(spec.label, BASE)
        if self.w >= 64:
            line = fit(line, self.name_width() + 15)
            line.append(f"{self.symbol}  {self.interval}", MUTED)
        self.add(pair(line, txt(("未运行 ", MUTED)), self.w), ("row", i), selected)

    def result_row(self, i, result, history=False):
        selected = i == self.d.cursor
        line = txt(("› " if selected else "  ", WHITE))
        if history and self.w >= 72:
            line.append(result.created[5:16] + "   ", MUTED)
        line.append((result.span.period + "  " if history else "") + result.spec.name, BOLD if selected else BASE)
        label = 19 + (14 if history and self.w >= 72 else 0)
        line.truncate(label - 1, overflow="ellipsis")
        line = fit(line, label)
        if self.w - label >= 44:
            line.append(result.spec.label.ljust(14), MUTED)
        bars = min(32, self.w - line.cell_len - 14)
        line.append(spark(result.curve, bars), BASE)
        self.add(pair(line, txt((money(result.pnl) + " ", sign(result.pnl))), self.w),
                 ("row", i), selected)

    def home(self):
        s = self.store
        self.title("策略工作台", f"{len(s.specs)} 个策略   /   {len(s.runs)} 次实验")
        action = "R  运行示例" if self.d.spec == TEMPLATES[0] else "R  运行所选"
        if self.w >= 72:
            self.actions(("N  新建策略", "n"), ("I  导入配置", "i"), (action, "r"), ("S  股票池", "s"), ("U  全市场", "u"))
        elif self.w >= 57:
            self.actions(("N  新建策略", "n"), ("I  导入配置", "i"), (action, "r"), ("S  股票池", "s"))
        else:
            self.actions(("N 新建", "n"), ("I 导入", "i"), ("R 运行", "r"), ("S 股票池", "s"))
        if self.h >= 26:
            self.add()
        indicator = txt((f"{self.cap('k')} 指标", WHITE))
        self.add(pair(txt((f"{self.cap('t')} 时间线   ", WHITE), (s.span.label(s.market, s.root), MUTED)),
                      indicator, self.w))
        line_y = len(self.lines) + 1
        split = self.x + self.w - indicator.cell_len
        self.hits.extend([(self.x, line_y, split, "t", None),
                          (split, line_y, self.x + self.w, "k", None)])
        self.heading("最近策略", f"{self.symbol}   ·   {self.interval}" if self.w < 64 else
                     f"Enter 编辑    {self.cap('r')} 运行所选")
        self.strategy_head()
        for i, spec in enumerate(self.d.recent):
            self.strategy_row(i, spec)
        self.add()
        rows = (s.runs or s.examples)[:3]
        caption = "最近实验" if s.runs else ("FXCM 回测示例" if s.historical else "内置示例")
        self.heading(caption, "累计盈亏  /  " + self.cash)
        if not rows:
            self.add(txt((f"当前时间范围还没有实验。按 {self.cap('r')} 开始。", MUTED)))
            return
        for i, result in enumerate(rows):
            self.result_row(i + 3, result)
        available = self.h - len(self.lines)
        if available >= 6:
            focus = self.d.selection
            sample = focus if isinstance(focus, Result) else next(
                (r for r in s.results if r.spec == focus), None)
            self.add()
            if sample:
                self.curve(sample, available - 1)
            else:
                self.add(txt((focus.label, BOLD), ("   尚未运行", MUTED)))
                self.add()
                self.actions(("R  运行这组参数", "r"))
        elif available:
            self.add(txt((self.execution, MUTED)))

    def curve(self, result, height):
        note = f"{result.fills:,} 笔   最大回撤 {result.drawdown:,}"
        self.add(pair(txt((result.spec.label, BOLD), ("  /  " + self.cash, MUTED)),
                      txt((note, MUTED)), self.w))
        for line in chart(samples(result.curve, self.w - AXIS), height - 1):
            self.add(line)

    def strategies(self):
        d = self.d
        self.title("我的策略", f"{d.cursor + 1} / {len(d.items)}")
        self.actions(("R  开始回测", "r"), ("A  35指标搭建", "a"), ("E  调整参数", "e"), ("N  新建双均线", "n"))
        self.add()
        self.strategy_head()
        self.add(rule(self.w))
        limit = max(3, self.h - len(self.lines) - 8)
        offset = max(0, d.cursor - limit + 1)
        for i in range(offset, min(offset + limit, len(d.items))):
            self.strategy_row(i, d.items[i])
        self.add()
        selected = d.selection
        if isinstance(selected, Plan):
            study = INDICATORS[selected.indicator]
            self.heading(selected.name, f"35指标 · {selected.group}")
            self.add(txt((f"指标说明：{study.hint}", BASE)))
            self.add(txt((selected.description, WHITE)))
            self.add()
            self.add(txt((f"{self.symbol}  1d  {self.store.span.label(self.store.market, self.store.root)}", MUTED)))
            self.add(txt((f"NautilusTrader  ·  目标仓位 {selected.exposure}%  ·  含佣金印花税与滑点", MUTED)))
        else:
            spec = d.spec
            self.heading(spec.label, "内置模板" if spec in TEMPLATES else "本地配置")
            self.add(txt((f"快线 {spec.fast} 根   /   慢线 {spec.slow} 根", WHITE)))
            self.add(txt("快线不低于慢线时做多，否则按 T+1 平仓。" if self.store.stock
                         else "快线达到或超过慢线时做多，否则做空。"))
            self.add()
            self.add(txt((self.dataset, MUTED)))
            self.add(txt((self.execution, MUTED)))

    def history(self):
        d = self.d
        self.title("战绩记录", f"{self.feed}  /  {len(self.store.history)} 次")
        if not self.store.history:
            self.add(txt(("当前行情还没有个人回测记录。", WHITE)))
            self.add()
            self.add(txt("完成第一次回测后，可以在这里重新打开。"))
            self.add()
            self.actions(("R  运行示例", "demo"), ("N  新建策略", "n"))
            return
        self.heading("实验记录", "盈亏  /  " + self.cash)
        limit = min(self.h // 2, len(d.items))
        start = max(0, d.cursor - limit + 1)
        for i in range(start, min(start + limit, len(d.items))):
            self.result_row(i, d.items[i], True)
        self.add()
        self.add(txt((d.selection.span.label(self.store.market, self.store.root), WHITE)))
        self.curve(d.selection, self.h - len(self.lines))

    def compare(self):
        d = self.d
        if len(self.store.results) < 2:
            self.title("策略对比", self.interval)
            self.add(txt("相同标的、周期和日期需要至少两次实验。"))
            self.add(txt((self.dataset, MUTED)))
            self.add()
            self.actions(("E  修改参数", "e"), ("R  运行", "r"))
            return
        rows = [self.store.results[i] for i in d.compare]
        self.title("策略对比", self.dataset)
        cell = (self.w - 12) // 2

        def metric(name, values, colors=(BASE, BASE)):
            line = fit(txt((name, MUTED)), 12)
            for value, color in zip(values, colors):
                value = txt((value, color))
                value.truncate(cell - 1, overflow="ellipsis")
                line.append(pair(txt(), value, cell))
            self.add(line)

        head = fit(txt(("实验", MUTED)), 12)
        for i, r in enumerate(rows):
            start = self.x + head.cell_len
            name = ("A" if not i else "B") + ("  本地" if r.key else "  示例")
            head.append(pair(txt(), txt((" " + name + " ", ACTIVE if i == d.lane else BUTTON)), cell))
            for y in range(len(self.lines) + 2, len(self.lines) + 11):
                self.hits.append((start, y, start + cell, "lane", i))
        self.add(head)
        metric("策略", [r.spec.name for r in rows], (WHITE, WHITE))
        metric("参数", [r.spec.label for r in rows])
        metric("运行时间", [r.created[5:16] or "内置" for r in rows])
        self.add(rule(self.w))
        metric("成交笔数", [f"{r.fills:,}" for r in rows])
        metric("最大回撤", [money(r.drawdown) for r in rows])
        metric("期末盈亏", [money(r.pnl) for r in rows], [sign(r.pnl) for r in rows])
        self.add()
        self.heading("累计盈亏  /  " + self.cash, "A 灰线   B 彩线")
        cols = self.w - AXIS
        for line in chart(samples(rows[1].curve, cols), self.h - len(self.lines) - 1,
                          secondary=samples(rows[0].curve, cols)):
            self.add(line)
        diff = rows[1].pnl - rows[0].pnl
        self.add(txt(("B − A    ", MUTED), (money(diff) + " " + self.cash, sign(diff)),
                     ("    含点差，零佣金" if self.store.historical else "    零费用", MUTED)))

    def bulk_page(self):
        d, s, w = self.d, self.store, self.w
        pack = s.pack
        if d.busy:
            self.title(d.busy, "QUANT LAB")
            label, n, total = d.progress
            caption = f"{n/total:.0%}" if total else "准备中"
            self.add(pair(txt((label, BOLD)), txt((caption, WHITE)), w))
            filled = min(w, round(w*n/total)) if total else 0
            self.add(txt(("━" * filled, GREEN), ("─" * (w-filled), LINE)))
            if total:
                status = (f"{n/1048576:.0f} / {total/1048576:.0f} MiB" if total > 1_000_000
                          else f"{n:,} / {total:,}")
                self.add(txt((status, MUTED)))
            self.add()
            self.add(txt(("仅处理行情，个人自选、策略和回放保留。", BASE)))
            return
        if d.bulk_path is not None:
            self.title("从文件导入", "全市场日线")
            self.heading("本机文件路径", "Ctrl+U 清空")
            line = txt((d.bulk_path or "请粘贴完整文件路径", WHITE))
            while line.cell_len > w-4:
                line = line[1:]
            self.add(txt(" ", line, "_"), selected=True)
            self.add()
            self.add(txt(("支持 Quant Lab 离线包 .qlpack", BASE)))
            self.add(txt(("支持通达信沪深京日线整包 hsjday.zip", BASE)))
            self.add(txt(("按整包最新交易日向前保留 10 年日线。", BASE)))
            self.add(txt(("原始 ZIP 缺少本地名录时需联网获取名录。", MUTED)))
            self.add()
            self.actions(("Enter 校验并导入", "enter"), ("Esc 返回", "escape"))
            return
        self.title("全市场日线", "近 10 年   沪 / 深 / 京   不复权")
        if not pack:
            self.heading("导入 A 股行情", "首次使用")
            self.add(txt(("一次导入，之后可以离线选择股票和回测。", WHITE)))
            self.add()
            self.actions(("H 同花顺", "h"), ("D 联网下载", "d"), ("I 本地导入", "i"))
            self.add()
            self.add(txt(("同花顺支持通过 API Key 同步十年日线。", BASE)))
            self.add(txt(("通达信和巨潮名录可在线下载，约 530 MiB。", BASE)))
            self.add(txt(("本地导入支持 .qlpack 和 hsjday.zip。", BASE)))
            self.add()
            self.add(txt(("含日、周、月、季、年线。分钟线按股下载。", MUTED)))
            self.add(txt((f"已有单股行情可按 {self.cap('s')} 查看。Esc 跳过。", MUTED)))
            return

        count = len(pack["feeds"])
        total = count + len(pack["missing"])
        self.add(pair(txt((f"{count:,}", BOLD), (f" / {total:,} 只   已有日线", BASE)),
                      txt((f"{pack['total']:,} 根", WHITE)), w))
        n = min(w-int(count < total), round(w*count/total))
        self.add(txt(("━"*n, GREEN), ("─"*(w-n), GOLD)))
        self.add(pair(txt((provider_name(pack) + "日线", MUTED)), txt((pack["first"]+"  →  "+pack["latest"], WHITE)), w))
        if self.h >= 22:
            self.add()
        self.heading("市场覆盖", "日线股票数")
        peak = max(pack["exchanges"].values())
        for k, name in (("sh", "上海"), ("sz", "深圳"), ("bj", "北京")):
            value = pack["exchanges"].get(k, 0)
            width = w - 16
            size = round(width*value/peak)
            self.add(pair(txt((name+"   ", BASE), ("▪"*size, GREEN), ("·"*(width-size), LINE)),
                          txt((f"{value:,}", WHITE)), w))
        self.add()
        self.add(pair(txt((f"有 {pack['latest']} 日线", BASE)), txt((f"{pack['latest_count']:,} 只", WHITE)), w))
        self.add(pair(txt(("止于更早日期  /  无日线", BASE)),
                      txt((f"{len(pack['lagging'])} 只   /   {len(pack['missing'])} 只", GOLD)), w))
        if self.h >= 22:
            self.add()
            self.add(txt((f"名录  巨潮资讯    日线  {provider_name(pack)}    分时  按需下载", MUTED)))
            self.add(txt(("逐股明细  workspace/market/ashares/coverage.csv", MUTED)))
        self.add()
        self.actions(("G 每日更新", "g"), ("H 同花顺", "h"), ("D 通达信", "d"), ("I 导入", "i"), ("E 导出", "e"),
                     *([("S 股票池", "s")] if w >= 66 else []))
        if d.exported:
            self.add(txt(("已导出  workspace/exports/", GREEN)))
            self.add(txt((d.exported.name, WHITE)))
        else:
            self.add(txt(("导出包仅含名录和日线，不含个人实验。", MUTED)))
        if self.h >= 27 and pack["missing"]:
            self.add()
            self.heading("未取得日线", "保留代码，不填补行情")
            columns = max(1, w // 24)
            missing = pack["missing"]
            for offset in range(0, len(missing), columns):
                if len(self.lines) >= self.h:
                    break
                row = txt()
                for code in missing[offset:offset+columns]:
                    row.append(fit(txt((code.upper()+"  ", MUTED), (s.name(code), BASE)), 24))
                self.add(row)

    def picker(self):
        s, p, w = self.store, self.d.picker, self.w
        stamp = "巨潮 " + s.directory_date if s.directory_date else "Ctrl+R 获取名录"
        self.title("A 股股票池", f"{len(s.stocks):,} 只   /   {stamp}")
        prompt = txt((" 搜索  ", BOLD))
        if p.query:
            prompt.append(p.query + "_", WHITE)
        else:
            prompt.append("代码、简称、拼音首字母", MUTED)
        position = f"{p.cursor+1:,} / {len(p.matches):,} " if p.matches else "无结果 "
        self.add(pair(prompt, txt((position, BASE)), w), selected=True)
        self.add()
        choices = txt()
        for i, name in enumerate(FILTERS):
            start = self.x + choices.cell_len
            choices.append(" " + name + " ", ACTIVE if p.tab == i else BUTTON)
            self.hits.append((start, 2+len(self.lines), self.x + choices.cell_len, "filter", i))
            choices.append(" ")
        self.add(choices)
        if self.h >= 22:
            self.add()

        def row(star, code, name, board, initials, last, status, selected=False, heading=False):
            style = MUTED if heading else BOLD if selected else BASE
            line = fit(txt((star, GOLD if star == " ●" else MUTED)), 4)
            line = fit(txt(line, (code, style)), 15)
            line = fit(txt(line, (name, style)), 29)
            line = fit(txt(line, (board, MUTED)), 38)
            if w >= 58:
                line = fit(txt(line, (initials, MUTED)), 49)
            if w >= 72:
                line.append(last, MUTED)
            return pair(line, txt((status + " ", WHITE if status == "使用中" else MUTED)), w)

        self.add(row(" 选", "代码", "简称", "板块", "拼音", "日线截至", "行情", heading=True))
        self.add(rule(w))
        free = self.h - len(self.lines) - 4
        preview = min(9, free - 7) if free >= 14 and p.tab in (0, 1, 2) else 0
        p.page_size = max(1, free - preview)
        start = p.cursor // p.page_size * p.page_size
        for index in range(start, min(start + p.page_size, len(p.matches))):
            code = p.matches[index]
            stock = s.stocks[code]
            last = s.feeds.get(code, {}).get("1d", {}).get("end", "—")
            status = ("使用中" if code == s.market else "本地" if code in s.catalog else
                      "无日线" if code in s.pack.get("missing", ()) else "待下载")
            star = " ●" if code in s.favorites else " ·"
            selected = p.cursor == index
            line = row(star, code.upper(), stock.name, stock.board, stock.initials.upper(), last,
                       status, selected)
            self.add(line, ("pick", code), selected)
            self.hits.append((self.x, 1+len(self.lines), self.x+4, "favorite", code))
        if not p.matches:
            msg = ("还没有自选股，切到全部后按空格添加。" if not p.query and p.tab == 1
                   else "没有匹配的股票，试试切换分类或清空搜索。")
            self.add(txt((msg, MUTED)))
            self.add(txt(("可输入 300750、宁德时代 或 NDSD", BASE)))
        code = p.selected
        space = self.h - len(self.lines) - 4
        if space >= 7 and code in s.feeds:
            bars = s.recent_bars(code)
            last = bars[-1]
            self.add()
            self.add(pair(txt((s.name(code) + "  ", BOLD), (f"近 {len(bars)} 个交易日", MUTED)),
                          txt(("收盘  ", MUTED), (price(last.close, 100), WHITE)), w))
            values = [b.close for b in bars]
            for line in chart(samples(values, w - AXIS), min(space - 3, 10), prices=True, scale_by=100):
                self.add(line)
            self.add(pair(txt((f"{bars[0].time:%Y-%m-%d}", MUTED)),
                          txt((f"{last.time:%Y-%m-%d}" + " " * AXIS, MUTED)), w))
        elif space >= 5 and code:
            self.add()
            self.heading("下载历史行情", "新浪财经")
            self.add(txt(("按 Enter 获取日线、5 分钟线和 1 分钟线。", BASE)))
            self.add(txt(("可用周期按校验结果显示。按空格可先加入自选。", MUTED)))
        while len(self.lines) < self.h - 4:
            self.add()
        self.add(rule(w))
        if code:
            stock = s.stocks[code]
            local = code in s.catalog
            desc = f"{stock.name}  {code.upper()}   {stock.board}"
            self.add(pair(txt((desc, BOLD)), txt((f"{quantity(code)} 股 / 笔", MUTED)), w))
            if local:
                meta = s.feeds[code]["1d"]
                note = f"日线 {meta['count']:,} 根    {meta['start']} → {meta['end']}"
            else:
                note = ("整包中无日线，按 Enter 向新浪查询。" if code in s.pack.get("missing", ()) else
                        "首次从新浪财经下载历史行情，保存在本机。")
            self.add(txt((note, MUTED)))
            self.actions(("Enter 选用" if local else "Enter 下载并选用", "enter"),
                         ("Space 移出自选" if code in s.favorites else "Space 加入自选", "space"))
        else:
            self.actions(("Ctrl+U 清空", "ctrl+u"), ("Ctrl+R 更新名录", "ctrl+r"), ("Esc 返回", "escape"))

    def data(self):
        s = self.store
        keys = list(s.catalog)
        selected = keys.index(s.market)
        if self.h >= 23:
            self.add()
        action = txt((" S  股票池 / 搜索 ", ACTIVE))
        self.hits.append((self.x+self.w-action.cell_len, len(self.lines)+2, self.x+self.w, "s", None))
        self.add(pair(txt(("行情数据  ", BOLD), (f"本地 {selected+1}/{len(keys)}", MUTED)), action, self.w))
        self.add()
        count = min(7, max(4, self.h - 18))
        start = max(0, min(selected-count//2, len(keys)-count))
        for key in keys[start:start+count]:
            current = s.market == key
            label = (s.name(key) + "   " + key.upper() if is_stock(key) else
                     "FXCM  历史买卖报价" if key == FXCM else "合成行情  随机游走")
            self.add(pair(txt((("› " if current else "  ") + label, WHITE)),
                          txt(("已选用 " if current else "切换 ", BASE)), self.w),
                     ("market", key), current)
        self.add()
        if s.stock:
            self.heading(self.symbol + "   " + self.interval, "北京时间  /  不复权")
            self.add(txt((s.span.label(s.market, s.root), WHITE)))
            feeds = s.feeds[s.market]
            daily = feeds["1d"]
            sources = [f"{p} {feeds[p]['days']} 日" if p in feeds else f"{p} 暂缺" for p in ("1m", "5m")]
            self.add(txt(("    ".join(sources + [f"日线 {daily['count']:,} 根"]), BASE)))
            gaps = any(v.get("excluded_days") for v in feeds.values())
            if len(feeds) > 1:
                self.add(txt(("已排除不完整或价格不一致的分时日期。" if gaps else "盘中周期按上下午分别合成。", BASE)))
            if any(v.get("intraday_minus_daily_shares") for v in feeds.values()):
                self.add(txt(("部分日期的分钟成交量合计与日线有差异。", GOLD)))
            self.add(txt((self.execution, MUTED)))
            self.add(txt(("未计分红、涨跌停排队和交易税费。", GOLD)))
            self.add()
            self.actions(("T  时间线", "t"), ("K  看指标", "k"), ("R  运行", "r"))
            if self.h - len(self.lines) >= 6:
                self.add()
                self.add(txt((f"日线收盘价    {daily['start'][:7]} 至 {daily['end'][:7]}", MUTED)))
                values = [b.close for b in cn_candles(s.root, s.market, "1d")]
                for line in chart(samples(values, self.w - AXIS), self.h - len(self.lines),
                                  prices=True, scale_by=100):
                    self.add(line)
            return
        self.heading("EUR/USD   1m 源", "UTC  /  分钟起点")
        info = [("来源", "FXCM  ·  Bid / Ask"),
                ("首根", "2026-11-01 22:20"),
                ("末根", "2026-12-11 21:59"),
                ("K 线数量", f"{SIZE:,}"),
                ("时间空档", "48 处（含周末） · 未填充"),
                ("模拟撮合", "买入用 Ask，卖出用 Bid")] if s.historical else [
                    ("首根", "2024-01-01 00:00"), ("末根", "2024-01-07 22:39"),
                    ("K 线数量", "10,000"), ("生成方式", "随机游走，固定种子 42")]
        for label, value in info:
            self.add(pair(txt((label, MUTED)), txt((value, WHITE)), self.w))
        self.add()
        self.add(txt((self.execution, BASE)))
        self.actions(("T  时间线", "t"), ("K  看指标", "k"), ("R  运行", "demo"))
        remaining = self.h - len(self.lines)
        if s.historical and remaining >= 7:
            self.add()
            self.add(pair(txt(("Bid 收盘价", BOLD)), txt(("首末价格  ", MUTED),
                          (price(s.fx_prices[0]) + " → " + price(s.fx_prices[-1]), WHITE)), self.w))
            for line in chart(samples(s.fx_prices, self.w - AXIS), remaining - 3, prices=True):
                self.add(line)
            self.add(pair(txt(("11-01", MUTED)), txt(("12-11           ", MUTED)), self.w))

    def settings(self):
        self.title("设置", "QUANT LAB")
        source = provider_name(self.store.pack) if self.store.pack else "尚未导入整包"
        self.heading("数据源管理", "当前日线  /  " + source)
        self.actions(("H 同花顺 Financial API", "h"), ("U 数据中心", "u"))
        self.actions(("J 快捷键管理", "shortcuts"))
        if self.h > 18:
            self.add()
        self.heading("回放设置", "← → 调整  ·  自动保存")
        options = [("播放速度", f"{SPEEDS[self.store.speed]} 根 / 秒"),
                   ("开始位置", "第一根 K 线" if self.store.warmup else "第二次成交前")]
        for i, (label, value) in enumerate(options):
            self.add(pair(txt(("  " + label, WHITE)), txt(("‹  " + value + "  › ", BASE)),
                          self.w), ("option", i), i == self.d.cursor)
        if self.h > 18:
            self.add()
        self.add(txt(("播放速度和开始位置只影响回放。", MUTED)))
        self.add()
        self.heading("文件位置")
        self.add(txt((str(self.store.root), BASE)))
        self.add(txt(("strategies   策略参数", MUTED)))
        self.add(txt(("runs         实验摘要与逐根回放", MUTED)))

    def edit(self):
        form = self.d.form
        self.title("新建策略配置", "EMA  /  双均线")
        self.heading("策略参数", "↑ ↓ 选择   ← → 调整")
        for i, (label, value) in enumerate([("名称", form.name or "自动命名"),
                                             ("快线周期", form.fast), ("慢线周期", form.slow)]):
            active = form.field == i
            item = txt((value, BOLD if active else BASE))
            item.truncate(self.w - 16, overflow="ellipsis")
            if active:
                item.append("_", WHITE)
            self.add(pair(txt((("› " if active else "  ") + label, BASE)), txt(item, " "),
                          self.w), ("field", i), active)
        self.add()
        self.add(txt(("快线越短，对近期价格变化越敏感。", BASE)))
        self.add(txt(("2 ≤ 快线 < 慢线 ≤ 250，单位为 K 线根数。", MUTED)))
        self.add()
        self.heading("回测条件", f"每笔 {quantity(self.store.market)} 股" if self.store.stock else "每笔 100,000 EUR")
        self.add(txt(self.dataset))
        self.add(txt((self.execution, MUTED)))
        self.add()
        self.actions(("Enter  保存并运行", "run"), ("Ctrl+S  仅保存", "save"))

    def import_file(self):
        self.title("导入策略配置", "EMA  /  JSON")
        self.heading("本机文件路径", "UTF-8")
        path = txt((self.d.path or "", WHITE))
        while path.cell_len > self.w - 4:
            path = path[1:]
        self.add(txt(" ", path, ("_", WHITE)), selected=True)
        self.add()
        self.add(txt(("文件内容示例", MUTED)))
        self.add(txt(('{"name":"EMA 8/30","fast":8,"slow":30}', WHITE)))
        self.add()
        self.add(txt("读取参数后可以先预览，再决定是否运行。"))
        self.add(txt(("仅接受双均线 JSON 配置，不执行脚本。", GOLD)))
        self.add()
        self.actions(("Enter  读取配置", "enter"), ("Esc  返回", "escape"))

    def agent(self):
        self.title("策略助手", "35 项指标  /  日线沙箱")
        self.actions(("A  打开助手", "a"), ("S  选股", "s"), ("I  导入 EMA", "i"))
        self.add()
        self.heading("35 项指标离线搭建（免 AI）", "默认离线")
        self.add(txt(("覆盖动量(13)、趋势(11)、波动(6)、量能(5)，可直接调参数回测。", WHITE)))
        cap = self.assistant_cap
        self.add(txt((f"{cap('f2')} 35 指标搭建    ", WHITE), (f"{cap('f5')} 已保存策略", BASE)))
        self.add(txt((f"{cap('f3')} Codex CLI    ", WHITE), (f"{cap('f4')} DeepSeek API（可选）", WHITE)))
        self.add(txt(("不接 AI 也能离线调参、回测、看源码与保存。", MUTED)))
        self.add()
        self.heading("在本机验证", self.feed + " " + self.symbol if self.store.stock else f"{self.cap('s')} 选择 A 股")
        self.add(txt(f"{cap('f6')} 看源码    {cap('f7')} 回测    {cap('f8')} 保存"))
        self.add(txt(("模拟费用与滑点，独立于双均线实验。", MUTED)))
        if self.h >= 21:
            self.add()
            self.add(txt(("文件  workspace/agent_strategies/", MUTED)))

    def help_page(self):
        self.title("工作台快捷键", "键盘 / 鼠标")
        cap = self.cap
        for key, label in [
            ("1 … 7", "打开左侧对应页面，6 直达策略助手，7 进设置"),
            ("Tab", "切换页面，Shift+Tab 反向切换"),
            ("↑ ↓", "选择策略或实验"),
            (f"{cap('u')} / {cap('f')}", "导入全市场日线 / 下载分时"),
            (cap("h"), "同花顺密钥管理、测试和同步"),
            (f"{cap('s')} 或 /", "股票池，搜代码、简称或拼音首字母"),
            (f"{cap('t')} / {cap('k')}", "时间线设置 / 查看指标"),
            (f"{cap('n')} / {cap('i')}", "新建或导入 EMA 参数"),
            (cap("e"), "复制所选参数，调整后另存"),
            (cap("r"), "用所选参数运行一次新实验"),
            ("Enter", "编辑策略或打开选中实验"),
            ("5", "对比实验，左右选列，上下换记录"),
            ("6", "查看本地保存的实验"),
            ("8 后按 J", "打开快捷键管理"),
            ("Esc", "返回"),
            (cap("q"), "退出应用"),
        ]:
            self.add(txt((key.ljust(12), WHITE), (label, BASE)))
        if self.h > 19:
            self.add()
            self.add(txt(("也可以点左侧菜单、按钮和列表行。", MUTED)))

    def timeline(self):
        edit = self.d.timeline
        s = self.store
        lo, hi = limits(s.market, edit.period, s.root)
        self.title("时间线", self.feed + ("  /  北京时间" if s.stock else "  /  UTC"))
        self.heading("K 线周期", "← → 切换" if not edit.focus else "↑ 回到周期")
        cols = min(9, self.w // 6)
        for index in range(0, len(edit.periods), cols):
            row = txt()
            for period in edit.periods[index:index + cols]:
                x = self.x + row.cell_len
                row.append(period.center(5), ACTIVE if period == edit.period else BUTTON)
                row.append(" ")
                self.hits.append((x, len(self.lines) + 2, x + 5, "interval", period))
            self.add(row)
        self.add()
        self.heading("回测区间", f"{lo} → {hi}")
        for i, title in enumerate(("起始日", "结束日"), 1):
            value = edit.fields[i-1]
            label = value[:4] + "-" + value[4:6] + "-" + value[6:8]
            self.add(pair(txt(("  " + title, BASE)), txt((label + "  ", WHITE)), self.w),
                     ("timefield", i), edit.focus == i)
        self.add()
        row = txt()
        for days in (0, 7, 30, 90, 365):
            label = f" {days}天 " if days else " 全部 "
            x = self.x + row.cell_len
            row.append(label, BUTTON)
            self.hits.append((x, len(self.lines) + 2, self.x + row.cell_len, "preset", days))
            row.append("  ")
        self.add(row)
        self.add()
        source = native(edit.period) if s.stock else "1m"
        self.add(txt((f"基于 {source} 数据，包含起止日，缺口不补价。", MUTED)))
        if self.h >= 22:
            self.add(txt(("样本不足时只展示行情和可计算的指标。", MUTED)))
            self.add()
        self.actions(("Enter 应用", "enter"), ("R 应用并运行", "r"), ("X 全部", "x"))
