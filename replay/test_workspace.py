"""Exercise the real engine against an isolated workbench directory."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from rich.cells import cell_len

from .__main__ import ReplayApp
from .dashboard import Dashboard
from .desk import COMPARE, HISTORY, NAV, Desk
from .tape import StrategySpec, record
from .workspace import Result, Workspace, load_frames, read_spec


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Workspace(self.root)

    def test_samples_and_custom_snapshot(self):
        self.assertFalse(self.store.runs)
        for row in self.store.examples:
            self.assertEqual(Result.measure(record(row.spec)), row)
        tape = record(StrategySpec("边界测试", 2, 3))
        row = self.store.save_run(tape)
        copy = load_frames(self.root, Workspace(self.root).runs[0])
        self.assertEqual(tape.frames, copy.frames)
        self.assertEqual(row, Workspace(self.root).runs[0])
        self.assertEqual(tape.events, copy.events)

    def test_config_and_errors(self):
        path = self.root / "strategy.json"
        for text in ('{"name":"a","fast":12,"slow":5}', '{}', 'bad JSON',
                     '{"name":"a","fast":true,"slow":7}',
                     '{"name":"a","fast":5,"slow":7,"extra":1}'):
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(ValueError):
                read_spec(path)
        path.write_text('{"name":"中文示例","fast":12,"slow":32}', encoding="utf-8-sig")
        d = Desk(self.store)
        d.command("i")
        d.paste(f'"{path}"')
        d.command("enter")
        self.assertEqual(d.form.spec(), StrategySpec("中文示例", 12, 32))
        d.command("save")
        self.assertEqual(Workspace(self.root).specs[0], d.spec)
        (self.root / "strategies" / "bad.json").write_text("bad")
        self.assertEqual(Workspace(self.root).errors, ["bad.json"])

    def test_layouts(self):
        d = Desk(self.store)
        for i in range(12):
            self.store.remember(StrategySpec("测试" * 12, 5, i + 12))
        for width, height in [(68, 23), (80, 24), (100, 29), (122, 36), (150, 45)]:
            for tab in range(len(NAV)):
                d.go(tab)
                d.command("end")
                view = Dashboard(d, width, height)
                for key in ("", "n", "escape", "i", "escape", "?"):
                    if key:
                        d.command(key)
                    rows = view.render().plain.splitlines()
                    self.assertEqual(len(rows), height)
                    self.assertLessEqual(len(view.lines), view.h)
                    self.assertTrue(all(cell_len(row) == width for row in rows))
                    self.assertIn("设置", "".join(rows))
        d.go(COMPARE)
        d.command("up")
        self.assertNotEqual(*d.compare)

    def test_app_round_trip(self):
        asyncio.run(self.round_trip())

    async def round_trip(self):
        app = ReplayApp(root=self.root)
        async with app.run_test(size=(80, 24)) as pilot:
            self.assertIn("内置示例", app.view.render().plain)
            await pilot.click(offset=(app.view.x + 2, 4))
            self.assertIsNotNone(app.desk.form)
            await pilot.press("3", "0", "enter")
            self.assertTrue(app.desk.error)
            await pilot.press("ctrl+u", "8", "tab", "3", "0", "enter")
            await app.workers.wait_for_complete()
            self.assertIsNotNone(app.player)
            self.assertEqual(app.player.tape.spec.fast, 8)
            self.assertIn("EMA 8/30", app.view.render().plain)
            self.assertIn("慢线 30", app.view.render().plain)
            original_frames = app.player.tape.frames
            await pilot.press("b", "8", "right", "down", "right", "q")
        self.assertEqual(len(Workspace(self.root).runs), 1)
        next_app = ReplayApp(root=self.root)
        async with next_app.run_test(size=(116, 32)) as pilot:
            await pilot.press("6", "enter")
            await next_app.workers.wait_for_complete()
            self.assertEqual(next_app.player.speed, 8)
            self.assertTrue(next_app.desk.store.warmup)
            self.assertEqual(next_app.player.tape.frames, original_frames)
            await pilot.press("b")
            self.assertEqual(next_app.desk.tab, HISTORY)
            await pilot.press("5", "down")
            self.assertIn("B − A", next_app.view.render().plain)
            await pilot.press("1", "down")
            target = next_app.desk.spec
            await pilot.click(offset=(next_app.view.x + 35, 5))
            await next_app.workers.wait_for_complete()
            self.assertEqual(next_app.player.tape.spec, target)
            self.assertEqual(len(Workspace(self.root).runs), 2)
            await pilot.press("q")
