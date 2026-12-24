"""35-indicator offline strategy builder & optional AI assistant."""
from textual import work
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from . import agent
from .agent_rules import (
    BY_GROUP,
    GROUPS,
    INDICATORS,
    PRESETS,
    Condition,
    Plan,
    saved_plans,
)
from .shortcuts import ASSISTANT_MODES, Shortcuts
from .tape import StrategySpec

_ORDER = ("DONCHIAN", "EMA") + tuple(
    name for group in GROUPS for name in BY_GROUP[group] if name not in ("DONCHIAN", "EMA")
)
EXAMPLES = tuple(PRESETS[name] for name in _ORDER)
MODE_KEYS = {mode: key for key, mode in ASSISTANT_MODES.items()}
_GROUP_IDS = {f"grp_{i}": g for i, g in enumerate(GROUPS)}
_MAX_GROUP_SIZE = max(len(v) for v in BY_GROUP.values())  # 13
_ROW1_MAX = 7


def _parse_params_text(indicator: str, text: str) -> tuple:
    study = INDICATORS[indicator]
    raw = text.strip()
    if not raw:
        return study.params
    parts = [p.strip() for p in raw.replace("，", ",").split(",") if p.strip()]
    if len(parts) != len(study.params):
        raise ValueError(f"{indicator} 需要 {len(study.params)} 个参数，用逗号分隔。")
    parsed = []
    for default, token in zip(study.params, parts):
        try:
            val = int(token) if isinstance(default, int) else float(token)
        except ValueError:
            raise ValueError(f"参数「{token}」格式无效。") from None
        parsed.append(val)
    return tuple(parsed)


class Assistant(ModalScreen):
    BINDINGS = [("escape", "leave", "返回"),
                *[Binding(key, f"choose('{mode}')", show=False, priority=True, id=f"assistant.{key}")
                  for key, mode in ASSISTANT_MODES.items()]]
    CSS = """
    Assistant { align: center middle; background: #030508 78%; }
    Assistant #assistant {
        width: 98; max-width: 100%; height: 34; max-height: 100%;
        padding: 0 1; border: solid #52647a; background: #0d1219; color: #d0d9e5;
    }
    Assistant Horizontal { height: 3; }
    Assistant Button {
        width: 1fr; min-width: 8; margin: 0 1 0 0; background: #202c3a;
        border: none; padding: 0; color: #dde6ed; text-style: none;
    }
    Assistant Button.picked {
        background: #29443f; color: #b6ecde; text-style: bold;
    }
    Assistant Button.primary {
        background: #99e4cd; color: #071312; text-style: bold;
    }
    Assistant Button:focus, Assistant Button:hover { text-style: bold underline; tint: #769ffd 25%; }
    Assistant Button:disabled { opacity: 35%; }
    Assistant Button.ind_pill {
        width: auto; min-width: 4; height: 1; margin: 0 1 0 0; padding: 0;
        background: #182330; color: #c7d4e2;
    }
    Assistant Button.ind_pill.picked {
        background: #29443f; color: #99e4cd; text-style: bold;
    }
    Assistant #deepseek { width: 1.18fr; min-width: 15; }
    Assistant #source, Assistant #check, Assistant #save { min-width: 11; }
    Assistant #head { height: 1; color: #a9e9db; text-style: bold; }
    Assistant #instructions { height: auto; color: #9aabbd; }
    Assistant #builder { height: 7; }
    Assistant #builder_groups { height: 1; margin: 0; }
    Assistant #builder_groups Button { height: 1; }
    Assistant .ind_row { height: 1; margin: 0; }
    Assistant #builder_labels { height: 1; margin: 0; color: #8c9fb3; }
    Assistant #builder_labels Static { width: 1fr; padding: 0 1; }
    Assistant #builder_labels #lbl_spacer { width: 11; padding: 0; }
    Assistant #builder_fields { height: 3; }
    Assistant #connection { height: 6; }
    Assistant Input { width: 1fr; background: #111b25; border: solid #2e4054; padding: 0 1; }
    Assistant Input:focus { border: solid #91d6c5; }
    Assistant #send, Assistant #apply_cfg { width: 11; height: 3; content-align: center middle; }
    Assistant #toolbar, Assistant #commands { height: 3; padding: 1 0; }
    Assistant #review { height: 1fr; background: #101a24; padding: 0 1; }
    Assistant #name { color: #b7e4ff; text-style: bold; }
    Assistant #results { color: #9fe3c7; }
    Assistant #code { color: #c3cfdd; }
    Assistant #note { height: auto; color: #b0bfcd; }
    Assistant #note.error { color: #ffad92; }
    """

    def __init__(self, root, *, store=None, sandbox_code=None, initial="sample", shortcuts=None):
        super().__init__()
        self.initial = initial
        self.root = root
        self.shortcuts = shortcuts or Shortcuts(root)
        self.store = store
        self.sandbox_code = sandbox_code
        self.plan = None
        self.provider = None
        self.mode_name = "sample"
        self.busy = self.checked = self.closing = False
        self.example_index = self.history_index = -1
        self.history = []
        self.sent_fields = None
        self.replay_days = ()
        self.replay_checks = ()
        self._slot_indicators: dict[str, str] = {}

    def cap(self, mode):
        return self.shortcuts.label("assistant", MODE_KEYS[mode])

    def compose(self):
        label = self.sandbox_code or (self.store.market[2:] if self.store and self.store.stock else "未选股")
        with Vertical(id="assistant"):
            yield Static(f"策略搭建器（35 项指标）   /   A 股日线  {label}             Esc 返回", id="head")
            with Horizontal(id="toolbar"):
                yield Button(f"{self.cap('sample')} 35指标", id="sample")
                yield Button(f"{self.cap('codex')} Codex", id="codex")
                yield Button(f"{self.cap('deepseek')} DeepSeek", id="deepseek")
                yield Button(f"{self.cap('recent')} 已保存", id="recent")
            yield Static("", id="instructions")
            with Vertical(id="builder"):
                with Horizontal(id="builder_groups"):
                    for idx, grp in enumerate(GROUPS):
                        yield Button(f"{grp}({len(BY_GROUP[grp])})", id=f"grp_{idx}")
                with Horizontal(id="builder_items_0", classes="ind_row"):
                    for i in range(_ROW1_MAX):
                        yield Button("", id=f"ind_{i}", classes="ind_pill")
                with Horizontal(id="builder_items_1", classes="ind_row"):
                    for i in range(_ROW1_MAX, _MAX_GROUP_SIZE):
                        yield Button("", id=f"ind_{i}", classes="ind_pill")
                with Horizontal(id="builder_labels"):
                    yield Static("周期参数", markup=False)
                    yield Static("买入目标", markup=False)
                    yield Static("卖出目标", markup=False)
                    yield Static("仓位%", markup=False)
                    yield Static("", id="lbl_spacer", markup=False)
                with Horizontal(id="builder_fields"):
                    yield Input(id="b_params", placeholder="参数 如 14", max_length=40)
                    yield Input(id="b_buy", placeholder="买目标", max_length=24)
                    yield Input(id="b_sell", placeholder="卖目标", max_length=24)
                    yield Input(id="b_exp", placeholder="仓位%", max_length=4)
                    yield Button("应用", id="apply_cfg")
            with Vertical(id="connection"):
                with Horizontal():
                    yield Input(id="model", max_length=80)
                    yield Input(id="secret", placeholder="本次 Key 或使用环境变量", password=True,
                                max_length=512)
                with Horizontal():
                    yield Input(id="prompt", placeholder="例如 MACD 金叉买入、死叉卖出、半仓",
                                max_length=1000)
                    yield Button("发送生成", id="send")
            with VerticalScroll(id="review"):
                yield Static("", id="name", markup=False)
                yield Static("", id="summary", markup=False)
                yield Static("", id="results", markup=False)
                yield Static("", id="code", markup=False)
            yield Static("", id="note", markup=False)
            with Horizontal(id="commands"):
                yield Button(f"{self.cap('source')} 源码", id="source")
                yield Button(f"{self.cap('check')} 回测", id="check")
                yield Button(self.cap("save") + (" 应用" if self.sandbox_code else " 保存"), id="save")
                yield Button("转 EMA", id="transfer")
                yield Button("返回", id="back")

    def on_mount(self):
        overrides = self.shortcuts.overrides
        self.app.update_keymap({f"assistant.{key}": overrides.get(f"assistant.{key}", key)
                                for key in ASSISTANT_MODES})
        if self.initial in ("source", "check"):
            self.action_choose("sample")
        self.action_choose(self.initial)
        if self.initial == "sample":
            self.query_one("#check", Button).focus()

    def _status(self, message, error=False):
        note = self.query_one("#note", Static)
        note.set_class(error, "error")
        note.update(message)

    def _sync_builder(self, plan):
        if not plan:
            return
        for bid, grp in _GROUP_IDS.items():
            self.query_one("#" + bid, Button).set_class(plan.group == grp, "picked")
        members = BY_GROUP[plan.group]
        self._slot_indicators.clear()
        for i in range(_MAX_GROUP_SIZE):
            btn = self.query_one(f"#ind_{i}", Button)
            if i < len(members):
                ind_name = members[i]
                self._slot_indicators[f"ind_{i}"] = ind_name
                btn.label = ind_name
                btn.styles.width = len(ind_name) + 4
                btn.display = True
                btn.set_class(ind_name == plan.indicator, "picked")
            else:
                btn.label = ""
                btn.styles.width = 0
                btn.display = False
                btn.set_class(False, "picked")
        p_inp = self.query_one("#b_params", Input)
        if INDICATORS[plan.indicator].params:
            p_inp.value = ",".join(str(x) for x in plan.buy.params)
            p_inp.placeholder = "参数"
            p_inp.disabled = self.busy
        else:
            p_inp.value = ""
            p_inp.placeholder = "无参数"
            p_inp.disabled = True
        self.query_one("#b_buy", Input).value = plan.buy.target
        self.query_one("#b_sell", Input).value = plan.sell.target
        self.query_one("#b_exp", Input).value = str(plan.exposure)

    def _buttons(self):
        primary = None
        if self.plan:
            primary = "save" if self.checked else "check"
        elif self.provider:
            primary = "send"
        for button in self.query(Button):
            action = button.id
            if action == "check":
                button.label = f"{self.cap('check')} {'回放' if self.replay_days else '回测'}"
            disabled = self.busy and action != "back"
            if action in ("check", "source", "save", "transfer"):
                disabled |= self.plan is None
            if action == "save" and self.sandbox_code:
                disabled |= not self.checked
            if action == "transfer":
                button.display = bool(not self.sandbox_code and self.plan and self.plan.ema_periods)
            button.disabled = disabled
            button.set_class(action == primary and not disabled, "primary")
        for field in self.query(Input):
            if field.id == "b_params" and self.plan and not INDICATORS[self.plan.indicator].params:
                field.disabled = True
            else:
                field.disabled = self.busy

    def _preview(self, plan, origin=""):
        self.plan = plan
        self.sent_fields = self._fields() if plan and self.provider else None
        self.checked = False
        self.replay_days = ()
        self.replay_checks = ()
        if plan:
            study = INDICATORS[plan.indicator]
            title = f"{origin}   /   {plan.name}"
            summary = (f"指标说明：{study.hint}\n"
                       f"{plan.description}\n"
                       f"收盘后计算，次日开盘调仓，目标仓位 {plan.exposure}%。\n")
        else:
            title = "等待生成    ·    支持全部 35 项 TA-Lib 指标"
            summary = "动量(13) · 趋势(11) · 波动(6) · 量能(5)，离线可直接搭建并回测。"
        self.query_one("#name", Static).update(title)
        self.query_one("#summary", Static).update(summary)
        self.query_one("#results", Static).update("")
        self.query_one("#code", Static).update("")
        self.query_one("#code").display = False
        self.query_one("#review").scroll_home(animate=False)
        if plan and self.mode_name == "sample":
            self._sync_builder(plan)
        self._buttons()

    def _fields(self):
        return tuple(self.query_one("#" + i, Input).value.strip() for i in ("prompt", "model"))

    def _mode(self, mode):
        self.mode_name = mode
        for name in ("sample", "codex", "deepseek", "recent"):
            self.query_one("#" + name).set_class(mode == name, "picked")
        self.provider = mode if mode in ("codex", "deepseek") else None
        self.query_one("#builder").display = mode == "sample"
        self.query_one("#connection").display = bool(self.provider)
        self.query_one("#secret", Input).value = ""
        self.query_one("#secret").display = mode == "deepseek"
        model = self.query_one("#model", Input)
        model.value = ""
        model.placeholder = ("模型 · " + agent.DEEPSEEK_MODEL if mode == "deepseek"
                             else "模型 ID（可留空，使用 Codex CLI 默认模型）")
        info = {
            "sample": f"免 AI 离线搭建 · 选分组/指标，改参数、买卖目标或仓位后点「应用」，再按 {self.cap('check')} 回测。",
            "recent": f"按 {self.cap('recent')} 浏览已保存的策略。",
            "codex": "由使用者安装并登录 Codex CLI。发送后在临时目录运行。",
            "deepseek": "使用本次输入的 Key 或 DEEPSEEK_API_KEY。密钥不写入文件。",
        }
        self.query_one("#instructions", Static).update(info[mode])

    def _select_index(self, idx: int):
        self.example_index = idx % len(EXAMPLES)
        plan = EXAMPLES[self.example_index]
        self._preview(plan, f"{plan.group} · {self.example_index + 1}/{len(EXAMPLES)}")
        self._status(f"按 {self.cap('check')} 回测，或直接修改参数/目标/仓位后点「应用」。")

    def _apply_builder(self):
        if not self.plan:
            return
        try:
            params = _parse_params_text(self.plan.indicator, self.query_one("#b_params", Input).value)
            buy_tgt = self.query_one("#b_buy", Input).value.strip()
            sell_tgt = self.query_one("#b_sell", Input).value.strip()
            exp_txt = self.query_one("#b_exp", Input).value.strip()
            if not exp_txt.isdigit():
                raise ValueError("仓位必须是 1–100 的整数。")
            exposure = int(exp_txt)
            updated = Plan(
                indicator=self.plan.indicator,
                buy=Condition(self.plan.buy.indicator, self.plan.buy.line,
                              self.plan.buy.op, buy_tgt, params),
                sell=Condition(self.plan.sell.indicator, self.plan.sell.line,
                               self.plan.sell.op, sell_tgt, params),
                exposure=exposure,
            )
        except ValueError as exc:
            self._status(str(exc), True)
            return
        self._preview(updated, f"{updated.group} · 自定义")
        self._status(f"已更新 {updated.name}。按 {self.cap('check')} 回测验证。")

    def on_input_changed(self, event: Input.Changed):
        if event.input.id in ("prompt", "model") and self.sent_fields and self._fields() != self.sent_fields and not self.busy:
            self._preview(None)
            self._status("需求或模型已更改，请重新生成。")

    def on_input_submitted(self, event: Input.Submitted):
        event.stop()
        if event.input.id in ("b_params", "b_buy", "b_sell", "b_exp"):
            self._apply_builder()
        elif event.input.id == "prompt":
            self.query_one("#send").focus()
        else:
            self.query_one("#prompt").focus()

    def on_button_pressed(self, event: Button.Pressed):
        event.stop()
        self.action_choose(event.button.id)

    def action_choose(self, mode):
        if mode == "back":
            self.action_leave()
            return
        if self.busy or self.closing:
            return
        if mode in _GROUP_IDS:
            grp = _GROUP_IDS[mode]
            first = BY_GROUP[grp][0]
            self._select_index(_ORDER.index(first))
            return
        if mode in self._slot_indicators:
            ind_name = self._slot_indicators[mode]
            self._select_index(_ORDER.index(ind_name))
            return
        if mode == "apply_cfg":
            self._apply_builder()
            return
        if mode in ("codex", "deepseek", "sample", "recent"):
            self._mode(mode)
            if self.provider:
                self._preview(None)
                self._status("点「发送生成」才发送需求和规则，可能计费。请勿输入隐私。")
                self.query_one("#prompt").focus()
            elif mode == "sample":
                self._select_index(self.example_index + 1)
            else:
                if self.history_index < 0:
                    self.history = list(saved_plans(self.root))
                if not self.history:
                    self._preview(None)
                    self._status(f"还没有保存的方案。按 {self.cap('sample')} 使用 35 项指标搭建。")
                    return
                self.history_index = (self.history_index + 1) % len(self.history)
                self._preview(self.history[self.history_index], f"本地 {self.history_index + 1}/{len(self.history)}")
                self._status(f"已加载策略参数。按 {self.cap('check')} 回测，查看模拟结果。")
        elif mode == "send" and self.provider:
            prompt, model = self._fields()
            if not prompt:
                self._status("请先输入策略需求。", True)
                return
            key = self.query_one("#secret", Input)
            token = key.value if self.provider == "deepseek" else ""
            key.value = ""
            self._preview(None)
            self._start("正在请求策略参数…  Esc 可离开，已发送的请求可能继续处理。")
            self._run(self.provider, prompt, model, token)
        elif self.plan:
            if mode == "source":
                source = self.query_one("#code", Static)
                source.display = not source.display
                source.update(self.plan.source() if source.display else "")
                self.query_one("#review").focus()
                self.query_one("#review").scroll_home(animate=False)
                self._status(f"↑ ↓ 滚动阅读，{self.cap('source')} 收起。脚本由 35 指标本地引擎生成。"
                             if source.display else "已收起源码。")
            elif mode == "check":
                if self.replay_days:
                    self._open_replay()
                    return
                self.checked = False
                self.query_one("#results", Static).update("")
                self.query_one("#code").display = False
                self._start("正在用 NautilusTrader 回测并核对未来数据、账本费用和跨股票复现性…")
                self._run(None, plan=self.plan)
            elif mode == "save":
                if self.sandbox_code and not self.checked:
                    self._status(f"请先按 {self.cap('check')} 完成本地检查。", True)
                    return
                try:
                    path = self.plan.save(self.root)
                except OSError:
                    self._status("保存失败，请检查 workspace 目录权限和可用空间。", True)
                    return
                if self.sandbox_code:
                    self.action_leave(path)
                else:
                    self.history_index = -1
                    self._status("已保存到 workspace/agent_strategies/" + path.name)
            elif mode == "transfer" and not self.sandbox_code and self.plan.ema_periods:
                fast, slow = self.plan.ema_periods
                self.action_leave(StrategySpec("EMA 参数副本", fast, slow))

    def _start(self, message):
        self.busy = True
        self._buttons()
        self._status(message)

    @work(thread=True, exit_on_error=False)
    def _run(self, provider, prompt="", model="", key="", plan=None):
        try:
            if provider:
                result = agent.generate(provider, prompt, model, key)
            else:
                from .agent_check import check
                days = []
                checks = []
                summary = check(plan, self.store, self.sandbox_code, snapshots=days, checks=checks)
                result = summary, tuple(days), tuple(checks)
        except ValueError as exc:
            self.app.call_from_thread(self._finish, provider, None, str(exc))
        except Exception:
            self.app.call_from_thread(self._finish, provider, None, "操作失败，请检查服务配置或本地行情后重试。")
        else:
            self.app.call_from_thread(self._finish, provider, result, "")

    def _finish(self, provider, result, error):
        if self.closing or not self.is_mounted:
            return
        self.busy = False
        if error:
            self._status(error, True)
        elif provider:
            self._preview(result, "Codex" if provider == "codex" else "DeepSeek")
            self._status(f"请核对规则与仓位，再按 {self.cap('check')} 回测。")
        else:
            summary, self.replay_days, self.replay_checks = result
            self.checked = True
            self.query_one("#results", Static).update(
                summary + "\n模拟起始资金 100 万元，含模拟费用与滑点。")
            action = "应用策略" if self.sandbox_code else "保存策略"
            replay_hint = f"{self.cap('check')} 重看回放    " if self.replay_days else ""
            self._status(f"{replay_hint}{self.cap('save')} {action}")
        self._buttons()
        if not provider and not error:
            if self.replay_days:
                self._open_replay()
            else:
                self._show_summary()

    def _open_replay(self):
        from demo.demo_ashare import START_CASH, STOCKS
        from .assistant_replay import AssistantReplay
        from .player import SPEEDS

        if self.sandbox_code:
            code = self.sandbox_code
            market = ("sh" if code.startswith("6") else "sz") + code
            name = dict(STOCKS).get(code, code)
            speed = SPEEDS.index(32)
        else:
            market = self.store.market
            name = self.store.name(market)
            speed = self.store.speed
        screen = AssistantReplay(self.plan, market, name, self.replay_days, START_CASH,
                                 self.replay_checks, self.shortcuts, speed)
        self.app.push_screen(screen, self._show_summary)

    def _show_summary(self, _=None):
        review = self.query_one("#review")
        review.focus()
        self.call_after_refresh(review.scroll_end, animate=False)

    def action_leave(self, result=None):
        if not self.closing:
            self.closing = True
            self.query_one("#secret", Input).value = ""
            self.dismiss(result)
