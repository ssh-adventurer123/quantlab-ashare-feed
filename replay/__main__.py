"""Run with python -m replay from nautilus-lab."""
import sys
import time
from threading import Event

from textual import events, work
from textual.app import App, ComposeResult
from textual.widgets import Static

from .player import Player
from .screen import Screen
from .tape import record
from .agent_rules import Plan
from .dashboard import Dashboard
from .desk import AGENT, Desk, STRATEGIES
from .shortcut_ui import ShortcutSettings
from .shortcuts import ASSISTANT_MODES, event_key
from .workspace import ROOT, Result, Workspace, load_frames
from .stocks import Stock, refresh_directory
from .import_cn import import_stock
from .bulk import BulkJob, import_all, export_all, update_examples
from .daily_patch import sync_from_feed


class ReplayApp(App):
    TITLE = "Quant Lab"
    CSS = """
    Screen { background: #07090b; color: #bec5cd; }
    #board { width: 100%; height: 100%; overflow: hidden hidden; }
    """

    def __init__(self, player=None, root=ROOT, *, start_assistant=False):
        super().__init__()
        self.start_assistant = start_assistant
        self.desk = Desk(Workspace(root))
        self.cancel_job = Event()
        self.player = player
        self.open_study = False
        self.view = None
        self.board = Static("", id="board", markup=False)
        self.before = time.monotonic()
        self.carry = 0.0

    def compose(self) -> ComposeResult:
        yield self.board

    async def on_mount(self):
        self.redraw()
        self.set_interval(1 / 24, self.advance)
        if self.start_assistant:
            await self.open_assistant("sample")
        if self.desk.store.root == ROOT and self.desk.store.pack:
            self.auto_sync_daily()

    @work(thread=True)
    def auto_sync_daily(self):
        try:
            changed, msg = sync_from_feed(self.desk.store.root)
            if changed:
                store = Workspace(self.desk.store.root)
                self.call_from_thread(self._apply_auto_sync, store, msg)
        except Exception:
            pass

    def _apply_auto_sync(self, store, msg):
        if self.desk.busy or self.player is not None:
            return
        self.desk.store = store
        self.desk.auto_pair()
        self.desk.notify(msg)
        self.redraw()

    def on_resize(self):
        if self.is_mounted:
            self.call_after_refresh(self.redraw)

    def redraw(self):
        if self.player is None:
            self.view = Dashboard(self.desk, self.size.width, self.size.height)
        else:
            stock = self.desk.store.stocks.get(self.player.tape.market)
            self.view = Screen(self.player, self.size.width, self.size.height,
                               stock.name if stock else None, shortcuts=self.desk.shortcuts)
        self.board.update(self.view.render())

    def reset_clock(self):
        self.before = time.monotonic()
        self.carry = 0.0
        self.redraw()

    def advance(self):
        now = time.monotonic()
        delta, self.before = now - self.before, now
        if self.player is None or not self.player.playing:
            return
        self.carry += delta * self.player.speed
        steps = int(self.carry)
        if steps:
            self.carry -= steps
            self.player.tick(steps)
            self.redraw()

    def on_click(self, event: events.Click):
        if self.screen is not self.board.screen:
            return
        x, y = event.screen_x, event.screen_y
        if self.player is None:
            hit = self.view.click(x, y) if self.view else None
            if hit:
                self.dispatch(*hit)
            return
        action = self.view.replay_click(x, y)
        if action == "back":
            self.back()
        elif action == "quit":
            self.exit()
        else:
            self.reset_clock()

    def back(self, edit=False):
        spec = self.player.tape.spec
        self.player = None
        if edit:
            self.desk.edit(spec)
        self.reset_clock()

    def dispatch(self, key, value=None):
        d = self.desk
        if d.busy:
            if d.bulk and key == "escape":
                self.cancel_job.set()
                d.notify("正在停止导入，请稍候")
                self.redraw()
            return
        try:
            self.open_study = (key == "k" and not (d.form or d.timeline or d.picker or d.bulk or d.help or d.busy)
                               and d.path is None)
            request = d.command("r" if self.open_study else key, value)
            if request == "exit":
                self.exit()
                return
            if request == "shortcuts":
                self.push_screen(ShortcutSettings(d.shortcuts), self.shortcuts_closed)
                return
            if request == "hithink":
                from .hithink_ui import HiThinkSettings
                self.push_screen(HiThinkSettings(d.store), self.hithink_closed)
                return
            if request == "assistant":
                self.open_assistant(ASSISTANT_MODES.get(key, "sample"))
                return
            if isinstance(request, tuple) and len(request) == 2 and request[0] == "assistant_edit":
                self.open_assistant("sample", preset_plan=request[1])
                return
            if isinstance(request, BulkJob):
                self.start_bulk(request)
            elif request == "directory" or isinstance(request, Stock):
                d.busy = ("正在更新巨潮 A 股名录" if request == "directory" else
                          f"正在下载 {request.name}  {request.code.upper()}")
                self.fetch_market(request)
            elif isinstance(request, Plan):
                d.busy = "正在用 NautilusTrader 回测 " + request.name
                self.prepare_plan(request)
            elif request is not None:
                d.busy = "正在读取保存的回放" if isinstance(request, Result) else "正在回测 " + request.label
                self.prepare(request)
        except (ValueError, OSError) as error:
            d.notify(str(error), True)
        self.redraw()

    def open_assistant(self, mode, preset_plan=None):
        from .agent_ui import Assistant

        desk = self.desk
        screen = Assistant(desk.store.root, store=desk.store, initial=mode,
                           shortcuts=desk.shortcuts, preset_plan=preset_plan)
        return self.push_screen(screen, self.assistant_closed)

    @work(thread=True, exclusive=True)
    def prepare_plan(self, plan):
        store = self.desk.store
        try:
            from .agent_check import check
            days, checks = [], []
            check(plan, store, snapshots=days, checks=checks)
        except Exception as error:
            self.call_from_thread(self.failure, str(error))
        else:
            self.call_from_thread(self.open_plan_replay, plan, tuple(days), tuple(checks))

    def open_plan_replay(self, plan, days, checks):
        from demo.demo_ashare import START_CASH
        from .assistant_replay import AssistantReplay

        d = self.desk
        d.busy = ""
        market = d.store.market
        screen = AssistantReplay(plan, market, d.store.name(market), days, START_CASH,
                                 checks, d.shortcuts, d.store.speed)
        self.push_screen(screen, lambda _: self.redraw())
        self.redraw()

    def shortcuts_closed(self, _):
        self.redraw()

    def check_action(self, action, parameters):
        if action == "quit" and isinstance(self.screen, ShortcutSettings) and self.screen.capture is not None:
            return False
        return super().check_action(action, parameters)

    def hithink_closed(self, job):
        if job is not None:
            self.start_bulk(job)
        self.redraw()

    def start_bulk(self, job):
        d = self.desk
        d.bulk = True
        d.busy = {"export": "导出离线日线包", "hithink": "同步同花顺全市场日线",
                  "patch": "拉取每日增量行情"}.get(job.action, "全市场日线导入")
        d.progress = ("正在准备", 0, 0)
        d.exported = None
        self.cancel_job.clear()
        self.run_bulk(job)

    def assistant_closed(self, spec):
        self.desk.refresh_plans()
        if spec is not None:
            if self.desk.bulk:
                self.desk.go(AGENT)
            self.desk.edit(spec, keep_name=True)
            self.desk.notify("仅复制 EMA 周期，确认后按工作台成交规则运行")
        self.redraw()

    def show_progress(self, label, done, total):
        self.desk.progress = label, done, total
        self.redraw()

    @work(thread=True, exclusive=True)
    def run_bulk(self, job):
        root = self.desk.store.root
        last = 0

        def progress(label, done, total):
            nonlocal last
            now = time.monotonic()
            if done in (0, total) or now - last >= 0.15:
                self.call_from_thread(self.show_progress, label, done, total)
                last = now

        try:
            if job.action == "export":
                path = export_all(root, progress, self.cancel_job)
                self.call_from_thread(self.bulk_done, None, path, "")
                return
            if job.action == "patch":
                changed, msg = sync_from_feed(root, progress=progress, stop=self.cancel_job)
                store = Workspace(root) if changed else self.desk.store
                self.call_from_thread(self.bulk_done, store, None, msg)
                return
            if job.action == "hithink":
                import_all(root, progress=progress, stop=self.cancel_job, hithink_key=job.api_key)
            else:
                import_all(root, job.path, progress, self.cancel_job)
            note = ""
            try:
                update_examples(root, progress)
            except Exception:
                note = "示例生成失败，行情已导入，可手动回测"
            store = Workspace(root)
        except Exception as error:
            if job.action == "hithink" and not isinstance(error, ValueError):
                self.call_from_thread(self.failure, "同花顺同步失败，请检查网络、磁盘和整包权限")
            else:
                self.call_from_thread(self.failure, str(error))
        else:
            self.call_from_thread(self.bulk_done, store, None, note)

    def bulk_done(self, store, path, note):
        d = self.desk
        d.busy = ""
        d.exported = path
        if store is not None:
            d.store = store
            d.cursor = 0
            d.auto_pair()
            d.notify(note or f"全市场日线已核验并启用    {d.shortcuts.label('data', 's')} 选择股票", bool(note))
        else:
            d.notify("离线包已导出，不含自选、策略和个人战绩")
        self.redraw()

    @work(thread=True, exclusive=True)
    def fetch_market(self, request):
        root = self.desk.store.root
        try:
            if request == "directory":
                result = refresh_directory(root)
            else:
                import_stock(root, request)
                result = request
        except Exception as error:
            self.call_from_thread(self.failure, str(error))
        else:
            self.call_from_thread(self.market_ready, result)

    def market_ready(self, result):
        d = self.desk
        d.busy = ""
        s = d.store
        try:
            if isinstance(result, Stock):
                s.register_stock(result.code)
                d.select_stock(result.code)
                if len(s.feeds[result.code]) < 3:
                    d.notify(f"已选用 {result.name}，部分分时数据不可用，"
                             f"按 {d.shortcuts.label('desk', 't')} 查看可用周期", True)
            else:
                entries, s.directory_date = result
                for code in s.feeds:
                    entries.setdefault(code, s.stocks[code])
                s.stocks = entries
                d.picker.update()
                d.notify(f"名录已更新，共 {len(entries):,} 条记录")
        except (OSError, ValueError, KeyError, StopIteration) as error:
            self.failure(str(error))
            return
        self.redraw()

    @work(thread=True, exclusive=True)
    def prepare(self, request):
        try:
            saved = isinstance(request, Result)
            storage = self.desk.store
            tape = (load_frames(storage.root, request) if saved
                    else record(request, storage.market, storage.root, storage.span))
        except Exception as error:
            self.call_from_thread(self.failure, str(error))
        else:
            self.call_from_thread(self.open_tape, tape, saved)

    def failure(self, message):
        self.desk.busy = ""
        self.desk.notify("操作失败  " + message.replace("\n", " "), True)
        self.redraw()

    def open_tape(self, tape, saved):
        d = self.desk
        d.busy = ""
        if not saved:
            try:
                if not self.open_study:
                    d.store.save_run(tape)
            except OSError as error:
                self.failure("实验保存失败  " + str(error))
                return
            d.auto_pair()
            if not self.open_study and d.tab != STRATEGIES:
                d.cursor = 0
            d.notify("只读指标预览，未保存实验" if self.open_study else
                     f"已保存实验   /   4 对比   5 战绩   {d.shortcuts.label('desk', 'e')} 调整参数")
        start = 0 if d.store.warmup or len(tape.events) < 2 else max(0, tape.events[1] - 8)
        self.player = Player(tape, cursor=start, speed_index=d.store.speed)
        if self.open_study:
            self.player.seek(self.player.last)
            self.player.show(6)
        self.open_study = False
        self.reset_clock()

    def on_paste(self, event: events.Paste):
        if self.screen is self.board.screen and self.player is None:
            self.desk.paste(event.text)
            self.redraw()

    def on_key(self, event: events.Key):
        if self.screen is not self.board.screen:
            return
        if self.player is None:
            event.stop()
            event.prevent_default()
            command = self.desk.keyboard(event_key(event))
            self.dispatch(command, event.character if "+" not in event.key else None)
            return
        action = self.view.replay_key(event)
        if action is None:
            return
        event.stop()
        event.prevent_default()
        if action == "quit":
            self.exit()
        elif action in ("back", "edit"):
            self.back(edit=action == "edit")
        elif action == "timeline":
            tape = self.player.tape
            self.back()
            if tape.spec in self.desk.store.specs:
                self.desk.go(STRATEGIES)
                self.desk.cursor = len(self.desk.agent_plans) + self.desk.store.specs.index(tape.spec)
            self.dispatch("t")
        else:
            self.reset_clock()


def main():
    ReplayApp(start_assistant="--assistant" in sys.argv[1:]).run()


if __name__ == "__main__":
    main()
