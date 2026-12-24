"""Local simulations only. Never call a user's CLI, model or key store."""
import asyncio
import json
from io import BytesIO
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from textual.widgets import Button, Input, Select, Static

from demo import demo_ashare as sandbox
from . import agent
from .__main__ import ReplayApp
from .agent_check import check
from .agent_rules import (
    INDICATORS,
    PRESETS,
    Condition,
    Plan,
    parse_plan,
    saved_plans,
)
from .agent_ui import Assistant, EXAMPLES
from .assistant_replay import AssistantReplay
from .desk import AGENT
from .shortcuts import Shortcuts
from .test_stocks import CATL, STAR, fixture
from .import_cn import import_stock
from .workspace import Workspace


PLAN = PRESETS["DONCHIAN"]
PAYLOAD = json.dumps(PLAN.to_dict(), ensure_ascii=False)


class Transports(unittest.TestCase):
    def test_codex_only_text_via_stdin(self):
        prompt = "20 日突破 & echo 用户输入"

        def run(args, **options):
            self.assertEqual(args[1], "exec")
            self.assertIn("read-only", args)
            self.assertIn("--ephemeral", args)
            self.assertIn("features.shell_tool=false", args)
            self.assertEqual(args[-1], "-")
            self.assertNotIn(prompt, " ".join(args))
            self.assertIn(prompt, options["input"].decode("utf8"))
            self.assertIn("test-model", args)
            cwd = Path(options["cwd"])
            self.assertEqual(json.loads((cwd / "schema.json").read_text()), agent.SCHEMA)
            (cwd / "result.json").write_text(PAYLOAD, encoding="utf8")
            return CompletedProcess(args, 0)

        with patch.object(agent.shutil, "which", return_value="stub"), \
                patch.object(agent.subprocess, "run", side_effect=run) as cli:
            self.assertEqual(agent.generate("codex", prompt, "test-model"), PLAN)
            self.assertFalse(Path(cli.call_args.kwargs["cwd"]).exists())
            with self.assertRaises(ValueError):
                agent.generate("codex", prompt, "& other")
            self.assertEqual(cli.call_count, 1)
            cli.side_effect = TimeoutExpired("placeholder", 1)
            with self.assertRaisesRegex(ValueError, "超时"):
                agent.generate("codex", prompt)
        with patch.object(agent.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "找不到"):
                agent.generate("codex", prompt)

    def test_deepseek_http(self):
        body = json.dumps({"choices": [{"message": {"content": PAYLOAD}}]}).encode()
        with patch.object(agent, "build_opener") as build, patch.object(agent.os, "environ", {}):
            send = build.return_value.open
            with self.assertRaisesRegex(ValueError, "DEEPSEEK_API_KEY"):
                agent.generate("deepseek", "规则")
            send.assert_not_called()
            send.return_value = BytesIO(body)
            self.assertEqual(agent.generate("deepseek", "规则", key="fake-test"), PLAN)
            req = send.call_args.args[0]
            self.assertEqual(req.get_header("Authorization"), "Bearer fake-test")
            self.assertEqual(req.full_url, "https://api.deepseek.com/chat/completions")
            self.assertNotIn(b"fake-test", req.data)
            data = json.loads(req.data)
            self.assertEqual(data["messages"][1]["content"], "规则")
            self.assertEqual(data["response_format"]["type"], "json_object")
            agent.os.environ["DEEPSEEK_API_KEY"] = "fake-env"
            send.return_value = BytesIO(body)
            self.assertEqual(agent.generate("deepseek", "规则", "custom"), PLAN)
            self.assertEqual(send.call_args.args[0].get_header("Authorization"), "Bearer fake-env")
            for code in [401, 429, 503]:
                send.side_effect = HTTPError(req.full_url, code, "fake-env", {}, None)
                with self.assertRaisesRegex(ValueError, str(code)) as caught:
                    agent.generate("deepseek", "规则")
                self.assertNotIn("fake-env", str(caught.exception))
            send.side_effect = None
            send.return_value = BytesIO(b'{"choices":[]}')
            with self.assertRaisesRegex(ValueError, "响应"):
                agent.generate("deepseek", "规则")

    def test_reject_code_and_invalid_fields(self):
        for raw in ["def generate_positions(df): pass", None, "{}", "[]", "x" * 8192]:
            with self.assertRaises(ValueError):
                parse_plan(raw)
        base = PLAN.to_dict()
        for change in (
            dict(indicator="../unsafe"),
            dict(indicator="unsupported"),
            dict(indicator=[]),
            dict(exposure=True),
            dict(exposure=101),
            dict(code="untrusted"),
            dict(buy={"indicator": "RSI", "line": "RSI", "op": "exec", "target": "30", "params": [14]}),
        ):
            with self.assertRaises(ValueError):
                parse_plan(json.dumps({**base, **change}))


class AssistantTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_all_35_indicators_export_and_gates(self):
        self.assertEqual(len(INDICATORS), 35)
        self.assertEqual(len(PRESETS), 35)
        self.assertEqual(len(EXAMPLES), 35)
        df = sandbox.load("600519")
        for p in EXAMPLES:
            path = p.save(self.root)
            name, _, fn = sandbox.load_strategy(str(path))
            self.assertEqual(p.name, name)
            self.assertTrue(fn(df).equals(p.function(df)), f"{p.indicator} export mismatch")
            gates = sandbox.run_gates("600519", fn)
            self.assertTrue(all(ok for _, ok, _ in gates), f"{p.indicator} failed gates: {gates}")
            self.assertEqual(fn(df).iloc[0], 0)
            self.assertLessEqual(fn(df).max(), p.exposure / 100 + 1e-12)
        self.assertCountEqual(saved_plans(self.root), EXAMPLES)
        self.assertNotEqual(PLAN.save(self.root), PLAN.save(self.root))
        self.assertFalse(sandbox.gate_no_peek(sandbox.cheat_strategy, df)[0])
        # Volume lookahead must also be caught
        vol_cheat = lambda d: (d["volume"] > d["volume"].shift(1)).astype(float).fillna(0.0)
        self.assertFalse(sandbox.gate_no_peek(vol_cheat, df)[0])

    def test_current_stock(self):
        with self.assertRaisesRegex(ValueError, "选一只"):
            check(PLAN, Workspace(self.root))
        for stock in (CATL, STAR):
            import_stock(self.root, stock, fixture)
        store = Workspace(self.root)
        store.market = CATL.code
        with self.assertRaisesRegex(ValueError, "样本过短"):
            check(PLAN, store)
        short_plan = Plan(
            "MA",
            Condition("MA", "MA5", "gt", "MA20", (2, 3, 4)),
            Condition("MA", "MA5", "lt", "MA20", (2, 3, 4)),
            50,
        )
        days = []
        result = check(short_plan, store, snapshots=days)
        for part in ("300750", "688981", "回测检查通过", "最大回撤"):
            self.assertIn(part, result)
        self.assertEqual(len(days), 10)
        self.assertEqual(days[0]["equity"], sandbox.START_CASH)
        self.assertEqual(days[0]["events"], ())
        last = days[-1]
        self.assertEqual(last["equity"], last["cash"] + last["shares"] * last["close"])
        self.assertIn(f"成交 {last['trades']} 次", result)
        self.assertIn(f"{last['fees_paid']:,.0f} 元", result)

    def test_custom_rule_replay(self):
        asyncio.run(self.custom_rule_replay())

    async def custom_rule_replay(self):
        for stock in (CATL, STAR):
            import_stock(self.root, stock, fixture)
        app = ReplayApp(root=self.root)
        app.desk.select_stock(CATL.code)
        async with app.run_test(size=(68, 23)) as pilot:
            await pilot.press("7")
            assistant = app.screen
            assistant._select_index(EXAMPLES.index(PRESETS["MA"]))
            assistant.query_one("#b_params", Input).value = "2,3,4"
            await pilot.click("#apply_cfg")
            self.assertEqual(assistant.plan.buy.params, (2, 3, 4))
            await pilot.press("f7")
            await assistant.workers.wait_for_complete()
            watch = app.screen
            self.assertIsInstance(watch, AssistantReplay)
            self.assertFalse(watch.is_modal)
            player = watch.player
            tape = player.tape
            self.assertEqual(tape.market, CATL.code)
            await pilot.press("home", "right")
            self.assertEqual(player.cursor, 1)
            self.assertFalse(player.playing)
            self.assertEqual(watch.board.size.width, app.size.width)
            self.assertIn(tape.frames[1].time.strftime("%Y-%m-%d"), watch.view.render().plain)
            await pilot.press("end")
            self.assertEqual(player.cursor, player.last)
            equity = tape.frames[-1].equity
            await pilot.press("6")
            self.assertIn(f"{equity:,.2f}", watch.view.render().plain)
            await pilot.press("3")
            self.assertIn(f"¥{tape.frames[-1].fees:,.2f}", watch.view.render().plain)
            await pilot.press("4")
            self.assertIn("本次回测检查", watch.view.render().plain)
            await pilot.press("5")
            self.assertIn("MA(2,3,4)", watch.view.render().plain)
            await pilot.press("1", "escape")
            self.assertIs(app.screen, assistant)
            self.assertTrue(assistant.query_one("#save", Button).has_class("primary"))
            with patch("replay.agent_check.check", side_effect=AssertionError("unexpected rerun")) as run:
                await pilot.press("f7")
                self.assertIsInstance(app.screen, AssistantReplay)
                self.assertEqual(app.screen.player.tape, tape)
                run.assert_not_called()
            await pilot.press("escape", "escape")

    def test_terminal(self):
        asyncio.run(self.terminal())

    def test_data_center_assistant(self):
        asyncio.run(self.data_center_assistant())

    async def data_center_assistant(self):
        with patch("replay.agent.generate") as provider:
            app = ReplayApp(root=self.root)
            async with app.run_test(size=(112, 34)) as pilot:
                await pilot.press("u", "f2")
                self.assertIsInstance(app.screen, Assistant)
                self.assertEqual(app.screen.plan, EXAMPLES[0])
                await pilot.press("f2")
                self.assertEqual(app.screen.plan, EXAMPLES[1])
                await pilot.press("escape")
                self.assertTrue(app.desk.bulk)
                _, y, _, _, _ = next(hit for hit in app.view.hits if hit[3:] == ("go", AGENT))
                await pilot.click(offset=(5, y))
                self.assertIsInstance(app.screen, Assistant)
                self.assertEqual(app.screen.plan, EXAMPLES[0])
                await pilot.press("escape", "a", "f2")
                await pilot.click("#transfer")
                self.assertFalse(app.desk.bulk)
                self.assertIsNotNone(app.desk.form)
                await pilot.press("escape", "u", "i", "a", "7", "f2")
                self.assertEqual(app.desk.bulk_path, "a7")
                self.assertIs(app.screen, app.board.screen)
                await pilot.press("escape", "7")
                self.assertEqual(app.screen.plan, EXAMPLES[0])
                await pilot.press("f4")
                self.assertEqual(app.screen.provider, "deepseek")
                await pilot.press("escape", "f3")
                self.assertEqual(app.screen.provider, "codex")
                await pilot.press("escape", "f8")
                self.assertFalse((self.root / "agent_strategies").exists())
            app = ReplayApp(root=self.root, start_assistant=True)
            async with app.run_test(size=(68, 23)) as pilot:
                await pilot.pause()
                self.assertIsInstance(app.screen, Assistant)
                await pilot.click("#sample")
                self.assertEqual(app.screen.plan, EXAMPLES[1])
            provider.assert_not_called()

    async def terminal(self):
        with patch("replay.agent.generate", return_value=PLAN) as provider, \
                patch("replay.agent.subprocess.run") as process, \
                patch("replay.agent.build_opener") as request:
            app = ReplayApp(root=self.root)
            async with app.run_test(size=(68, 23)) as pilot:
                await pilot.press("7")
                a = app.screen
                self.assertIsInstance(a, Assistant)
                self.assertEqual([b.id for b in a.query("Button.primary")], ["check"])
                # Test offline 35-indicator dropdown select & custom parameter edit (no AI)
                a.query_one("#grp_0", Select).value = "RSI"
                await pilot.pause()
                self.assertEqual(a.plan.indicator, "RSI")
                a.query_one("#b_params", Input).value = "6"
                a.query_one("#b_buy", Input).value = "25"
                a.query_one("#b_sell", Input).value = "75"
                a.query_one("#b_exp", Input).value = "60"
                await pilot.click("#apply_cfg")
                self.assertEqual(a.plan.buy.params, (6,))
                self.assertEqual(a.plan.buy.target, "25")
                self.assertEqual(a.plan.sell.target, "75")
                self.assertEqual(a.plan.exposure, 60)
                await pilot.press("f6", "f7")
                await a.workers.wait_for_complete()
                self.assertIn("选一只", str(a.query_one("#note", Static).content))
                self.assertEqual([b.id for b in a.query("Button.primary")], ["check"])
                await pilot.press("f3", "f4")
                self.assertTrue(a.query_one("#send", Button).has_class("primary"))
                key = a.query_one("#secret", Input)
                key.value = "fake-secret"
                self.assertTrue(key.password)
                await pilot.press("a", "q", "1", "enter")
                provider.assert_not_called()
                await pilot.press("enter")
                await a.workers.wait_for_complete()
                provider.assert_called_once_with("deepseek", "aq1", "", "fake-secret")
                self.assertEqual(a.plan, PLAN)
                self.assertEqual(key.value, "")
                self.assertFalse((self.root / "agent_strategies").exists())
                self.assertEqual([b.id for b in a.query("Button.primary")], ["check"])
                with patch("replay.agent_check.check", return_value="模拟回测结果"):
                    await pilot.press("f7")
                    await a.workers.wait_for_complete()
                self.assertEqual([b.id for b in a.query("Button.primary")], ["save"])
                self.assertIn("保存策略", str(a.query_one("#note", Static).content))
                await pilot.press("f8", "f5")
                self.assertEqual(a.plan, PLAN)
                self.assertEqual([b.id for b in a.query("Button.primary")], ["check"])
                for path in (self.root / "agent_strategies").iterdir():
                    text = path.read_text(encoding="utf8")
                    self.assertNotIn("fake-secret", text)
                    self.assertNotIn("aq1", text)
                await pilot.press("f3")
                ema_plan = Plan(
                    "EMA",
                    Condition("EMA", "E5", "gt", "E20", (7, 15, 30)),
                    Condition("EMA", "E5", "lt", "E20", (7, 15, 30)),
                    100,
                )
                provider.return_value = ema_plan
                await pilot.click("#send")
                await a.workers.wait_for_complete()
                self.assertEqual(provider.call_args.args, ("codex", "aq1", "", ""))
                await pilot.click("#transfer")
                self.assertEqual(app.desk.form.fast, "7")
                await pilot.press("escape", "a", "escape")
                self.assertIs(app.screen, app.board.screen)
            process.assert_not_called()
            request.assert_not_called()

    def test_sandbox_reload(self):
        asyncio.run(self.sandbox_reload())

    async def sandbox_reload(self):
        state = dict(sandbox.CONTROL)
        with (patch.object(sandbox, "CONTROL", state),
              patch("replay.agent.generate") as provider,
              patch("replay.agent_ui.Shortcuts", return_value=Shortcuts(self.root))):
            app = sandbox.SandboxTUI("600519", sandbox.DEFAULT_STRATEGY)
            async with app.run_test(size=(100, 34)) as pilot:
                await pilot.press("a")
                a = app.screen
                self.assertIsInstance(a, Assistant)
                self.assertTrue(a.query_one("#save", Button).disabled)
                await pilot.press("f7")
                await a.workers.wait_for_complete()
                self.assertFalse(a.query_one("#save", Button).disabled)
                self.assertIsInstance(app.screen, AssistantReplay)
                await pilot.press("escape", "f8")
                await pilot.pause()
                self.assertIsNot(app.screen, a)
                self.assertIn("agent_strategies", str(app.strategy_path))
                self.assertIn("DONCHIAN", app.strategy_name)
            provider.assert_not_called()
