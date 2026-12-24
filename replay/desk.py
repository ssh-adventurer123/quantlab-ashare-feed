"""Workbench navigation and editing, independent of terminal geometry."""
from dataclasses import dataclass
from pathlib import Path

from .agent_rules import Plan, saved_plans
from .player import SPEEDS
from .tape import StrategySpec
from .stocks import Picker, Stock
from .bulk import BulkJob
from .shortcuts import ASSISTANT_MODES, Shortcuts
from .timeline import Timeline
from .workspace import Result, TEMPLATES, Workspace, read_spec

NAV = ("首页", "我的策略", "行情数据", "策略对比", "战绩记录", "策略助手", "设置")
HOME, STRATEGIES, DATA, COMPARE, HISTORY, AGENT, SETTINGS = range(len(NAV))


@dataclass
class Form:
    name: str = ""
    fast: str = "10"
    slow: str = "20"
    field: int = 1
    fresh: bool = True

    @property
    def attr(self):
        return ("name", "fast", "slow")[self.field]

    def focus(self, index):
        self.field = index % 3
        self.fresh = True

    def type_text(self, text):
        if self.field and not text.isascii():
            return
        if self.field and not text.isdigit():
            return
        value = "" if self.fresh else getattr(self, self.attr)
        setattr(self, self.attr, (value + text)[:3 if self.field else 24])
        self.fresh = False

    def change(self, amount):
        if self.field:
            value = int(getattr(self, self.attr) or 0) + amount
            setattr(self, self.attr, str(max(2, min(250, value))))
            self.fresh = True

    def spec(self):
        if not self.fast or not self.slow:
            raise ValueError("请填入两个周期")
        fast, slow = int(self.fast), int(self.slow)
        return StrategySpec(self.name.strip() or f"EMA {fast}/{slow}", fast, slow)


class Desk:
    def __init__(self, store: Workspace):
        self.store = store
        self.shortcuts = Shortcuts(store.root)
        self.tab = HOME
        self.cursor = 0
        self.form = None
        self.path = None
        self.timeline = None
        self.picker = None
        self.bulk = False
        self.bulk_path = None
        self.progress = ("", 0, 0)
        self.exported = None
        self.help = False
        self.busy = ""
        self.message = ""
        self.error = False
        self.compare = [0, 1]
        self.lane = 1
        self.agent_plans: list[Plan] = []
        self.refresh_plans()
        if store.errors:
            self.notify(f"未加载 {store.errors[0]}（共 {len(store.errors)} 项）", True)
        self.auto_pair()

    def refresh_plans(self):
        self.agent_plans = list(saved_plans(self.store.root))

    def auto_pair(self):
        results = self.store.results
        if len(results) < 2:
            self.compare = [0, 0]
            return
        a = results[0].spec
        other = next((i for i, r in enumerate(results)
                      if (r.spec.fast, r.spec.slow) != (a.fast, a.slow)), 1)
        self.compare = [0, other]

    def notify(self, text, error=False):
        self.message, self.error = text, error

    @property
    def items(self):
        if self.tab == HOME:
            return self.recent + (self.store.runs or self.store.examples)[:3]
        if self.tab == STRATEGIES:
            return list(self.agent_plans) + list(self.store.specs)
        if self.tab == HISTORY:
            return self.store.history
        return []

    @property
    def recent(self):
        return list(dict.fromkeys([r.spec for r in self.store.runs[:3]] + self.store.specs))[:3]

    @property
    def selection(self):
        if self.tab == COMPARE and self.store.results:
            return self.store.results[self.compare[self.lane]]
        items = self.items
        return items[self.cursor] if items else TEMPLATES[0]

    @property
    def spec(self):
        selected = self.selection
        if isinstance(selected, Result):
            return selected.spec
        if isinstance(selected, Plan):
            return TEMPLATES[0]
        return selected

    def go(self, tab):
        if tab == STRATEGIES:
            self.refresh_plans()
        self.tab, self.cursor = tab, 0
        self.form = self.path = self.timeline = self.picker = None
        self.bulk, self.bulk_path = False, None
        self.help = False
        self.notify("")

    def edit(self, spec, keep_name=False):
        self.timeline = None
        self.form = Form(spec.name if keep_name else "", str(spec.fast), str(spec.slow))
        self.path = None
        self.help = False
        self.notify("")

    def save(self, launch):
        spec = self.form.spec()
        index = self.store.remember(spec)
        self.go(STRATEGIES)
        self.cursor = index
        self.notify("已保存策略配置")
        if launch:
            return spec

    def move(self, direction):
        if self.tab == COMPARE:
            if len(self.store.results) < 2:
                return
            other = self.compare[1 - self.lane]
            index = self.compare[self.lane]
            while True:
                index = (index + direction) % len(self.store.results)
                if index != other:
                    break
            self.compare[self.lane] = index
        elif self.tab == SETTINGS:
            self.cursor = 1 - self.cursor
        elif self.items:
            self.cursor = (self.cursor + direction) % len(self.items)

    def setting(self, direction):
        speed, warmup = self.store.speed, self.store.warmup
        if self.cursor:
            warmup = not warmup
        else:
            speed = (speed + direction) % len(SPEEDS)
        self.store.settings(speed, warmup)
        self.notify("已保存，下次打开回放时生效")

    def paste(self, text):
        if self.busy:
            return
        if self.bulk_path is not None:
            self.bulk_path = text.strip().strip('"').strip("'")[:1024]
        elif self.picker:
            self.picker.type_text(text)
        elif self.timeline:
            self.timeline.type_date(text)
        elif self.path is not None:
            self.path = text.strip().strip('"').strip("'")[:1024]
        elif self.form and text.isprintable():
            self.form.type_text(text)

    def select_stock(self, code):
        s = self.store
        s.settings(s.speed, s.warmup, code)
        self.go(DATA)
        self.auto_pair()
        cap = self.shortcuts.label
        self.notify(f"已选用 {s.name(code)}    {cap('desk', 't')} 时间线   "
                    f"{cap('desk', 'k')} 看指标   {cap('desk', 'r')} 运行")

    @property
    def assistant_available(self):
        if self.busy:
            return False
        if self.bulk:
            return self.bulk_path is None
        return not (self.form or self.picker or self.timeline or self.help) and self.path is None

    def keyboard(self, key):
        if self.assistant_available:
            return self.shortcuts.resolve("data" if self.bulk else "desk", key)
        if self.timeline:
            # Date entry has its own navigation and input keys.
            run_key = self.shortcuts.overrides.get("desk.r", "r")
            return "r" if key == run_key else "" if key == "r" else key
        return key

    def command(self, key, value=None):
        """Return a strategy to run, a snapshot to reopen, or the exit command."""
        self.notify("")
        if self.busy:
            return
        if key == "go":
            if value == AGENT:
                return "assistant"
            self.go(value)
        elif self.assistant_available and key == "h":
            return "hithink"
        elif self.assistant_available and key == "f8":
            self.notify(f"按 {self.shortcuts.label('desk', 'a')} 打开策略助手，确认策略后再保存")
        elif self.assistant_available and (key in ("a", "6") or key in ASSISTANT_MODES):
            return "assistant"
        elif self.bulk:
            if self.bulk_path is not None:
                if key == "escape":
                    self.bulk_path = None
                elif key == "enter":
                    path = self.bulk_path.strip().strip('"').strip("'")
                    if not path:
                        raise ValueError("请先输入本地 .qlpack 或 hsjday.zip 路径")
                    self.bulk_path = None
                    return BulkJob("load", path)
                elif key == "backspace":
                    self.bulk_path = self.bulk_path[:-1]
                elif key == "ctrl+u":
                    self.bulk_path = ""
                elif value and value.isprintable():
                    self.bulk_path = (self.bulk_path + value)[:1024]
            elif key == "7":
                self.go(SETTINGS)
            elif key == "g":
                return BulkJob("patch")
            elif key == "d":
                return BulkJob("online")
            elif key == "i":
                self.bulk_path = ""
            elif key == "e":
                return BulkJob("export")
            elif key in ("s", "escape", "u"):
                self.bulk = False
                if key == "s":
                    self.picker = Picker(self.store)
            elif key == "q":
                return "exit"
        elif key == "escape":
            if self.form or self.path is not None or self.help or self.timeline or self.picker:
                self.form = self.path = self.timeline = self.picker = None
                self.help = False
            else:
                self.go(HOME)
        elif self.picker and key == "ctrl+g":
            self.picker = None
            self.bulk = True
        elif self.picker:
            request = self.picker.command(key, value)
            if isinstance(request, Stock) and request.code in self.store.catalog:
                self.select_stock(request.code)
            else:
                return request
        elif self.help:
            self.help = False
        elif self.timeline:
            if key in ("enter", "r"):
                spec = self.spec
                s = self.store
                s.settings(s.speed, s.warmup, span=self.timeline.span())
                self.timeline = None
                if self.tab == HISTORY:
                    self.go(STRATEGIES)
                self.cursor = self.items.index(spec) if spec in self.items else 0
                self.auto_pair()
                self.notify(f"已应用 {s.span.label(s.market, s.root)}    {self.shortcuts.label('desk', 'r')} 运行")
                if key == "r":
                    return spec
            else:
                self.timeline.command(key, value)
        elif self.path is not None:
            if key == "enter":
                raw = self.path.strip().strip('"').strip("'")
                self.edit(read_spec(Path(raw)), keep_name=True)
                self.notify("配置已读取，确认后保存")
            elif key == "backspace":
                self.path = self.path[:-1]
            elif key == "ctrl+u":
                self.path = ""
            elif value and value.isprintable():
                self.path = (self.path + value)[:1024]
        elif self.form:
            form = self.form
            if key in ("save", "run"):
                return self.save(key == "run")
            if key == "field":
                form.focus(value)
            elif key in ("up", "shift+tab", "down", "tab"):
                form.focus(form.field + (-1 if key in ("up", "shift+tab") else 1))
            elif key in ("left", "right"):
                form.change(-1 if key == "left" else 1)
            elif key == "backspace":
                setattr(form, form.attr, getattr(form, form.attr)[:-1])
                form.fresh = False
            elif key in ("delete", "ctrl+u"):
                setattr(form, form.attr, "")
                form.fresh = False
            elif key == "enter":
                return self.save(True)
            elif key == "ctrl+s" or (form.field and key == "s"):
                return self.save(False)
            elif value and value.isprintable():
                form.type_text(value)
        elif key in ("s", "/"):
            self.picker = Picker(self.store)
        elif key in ("u", "ctrl+g"):
            self.bulk = True
        elif key == "f" and self.store.stock:
            code = self.store.market
            if "1m" in self.store.feeds[code] or "5m" in self.store.feeds[code]:
                self.notify(f"已有分钟行情，按 {self.shortcuts.label('desk', 't')} 选择周期")
            else:
                return self.store.stocks[code]
        elif key == "q":
            return "exit"
        elif key == "?":
            self.help = True
        elif self.tab == SETTINGS and key in ("j", "shortcuts"):
            return "shortcuts"
        elif key in ("tab", "shift+tab"):
            self.go((self.tab + (1 if key == "tab" else -1)) % len(NAV))
        elif key in tuple("1234567"):
            self.go(int(key) - 1)
        elif key == "t":
            self.timeline = Timeline(self.store)
        elif key == "n":
            self.edit(TEMPLATES[0])
        elif key == "e":
            if isinstance(self.selection, Plan):
                return ("assistant_edit", self.selection)
            self.edit(self.spec)
        elif key == "i":
            self.path = ""
        elif self.tab == AGENT and key == "enter":
            return "assistant"
        elif key == "r":
            if isinstance(self.selection, Plan):
                return self.selection
            if self.tab == HISTORY and self.items:
                s = self.store
                s.settings(s.speed, s.warmup, span=self.selection.span)
                self.auto_pair()
            return self.spec
        elif key == "demo":
            return TEMPLATES[0]
        elif self.tab == DATA and key in ("left", "right", "up", "down", "market"):
            s = self.store
            choices = list(s.catalog)
            if key == "market":
                selected = value
            else:
                selected = choices[(choices.index(s.market) + (-1 if key in ("left", "up") else 1)) % len(choices)]
            self.select_stock(selected)
        elif key in ("up", "down"):
            self.move(-1 if key == "up" else 1)
        elif key in ("home", "end") and self.items:
            self.cursor = 0 if key == "home" else len(self.items) - 1
        elif key == "row":
            self.cursor = value
            return self.command("enter")
        elif key == "lane":
            self.lane = value
        elif self.tab == COMPARE and key in ("left", "right"):
            self.lane = 1 - self.lane
        elif self.tab == SETTINGS and key in ("left", "right", "enter", "option"):
            if key == "option":
                self.cursor = value
            self.setting(-1 if key == "left" else 1)
        elif key == "enter":
            if isinstance(self.selection, Plan):
                return self.selection
            if self.tab == DATA:
                return self.spec
            elif self.tab == HISTORY and not self.store.history:
                self.go(STRATEGIES)
            elif isinstance(self.selection, Result):
                return self.selection if self.selection.key else self.spec
            else:
                self.edit(self.spec)
