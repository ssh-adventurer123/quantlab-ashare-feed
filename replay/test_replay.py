"""Local integration tests, including simulated terminal and mouse input."""
import asyncio
import unittest
from dataclasses import replace

from rich.cells import cell_len

from .__main__ import ReplayApp
from .player import Player
from .screen import Screen
from .tape import START, build_tape, record


class ReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tape = record()

    def test_backtest_and_first_reversal(self):
        frames = self.tape.frames
        self.assertEqual(len(frames), 10_000)
        self.assertEqual(self.tape.events[:3], (19, 61, 65))
        self.assertEqual(frames[18].count, 0)
        self.assertEqual(frames[19].position, 1)
        self.assertEqual([f.action for f in frames[61].fills], ["平多", "开空"])
        self.assertEqual(frames[61].realized, 48)
        self.assertEqual(frames[61].position, -1)
        self.assertEqual(frames[-1].position, 0)
        self.assertEqual(frames[-1].count, 898)
        self.assertEqual(START + frames[-1].pnl, self.tape.engine_total)
        self.assertEqual(frames[-1].pnl, 515)

    def test_reject_mismatched_final_balance(self):
        with self.assertRaisesRegex(ValueError, "余额"):
            build_tape([(self.tape.frames[0].time, 109900, 0, 0, False)],
                       {}, START + 1, "test")

    def test_controls_and_bounds(self):
        p = Player(self.tape)
        p.jump(-1)
        self.assertEqual(p.cursor, 0)
        p.jump(1)
        p.jump(1)
        p.jump(-1)
        self.assertEqual(p.cursor, 19)
        p.seek(64)
        p.show(2)
        self.assertEqual(p.cursor, 61)
        p.toggle()
        p.tick(20_000)
        self.assertFalse(p.playing)
        self.assertEqual(p.cursor, 9999)
        p.toggle()
        self.assertEqual(p.cursor, 0)
        self.assertTrue(p.playing)
        self.assertEqual(p.page, 1)

    def test_future_bars_do_not_appear_in_the_overview(self):
        p = Player(self.tape, cursor=60, playing=False)
        before = Screen(p, 100, 30).render().plain
        self.assertNotIn("01:01", before)
        changed = list(self.tape.frames)
        changed[61] = replace(changed[61], close=10, pnl=-123456)
        p.tape = replace(self.tape, frames=tuple(changed))
        self.assertEqual(Screen(p, 100, 30).render().plain, before)

    def test_screen_sizes(self):
        for width, height in [(68, 23), (77, 24), (80, 24), (98, 29), (122, 36), (170, 46)]:
            for page in range(1, 6):
                for cursor in (0, 19, 61, 9999):
                    with self.subTest(size=(width, height), page=page, cursor=cursor):
                        p = Player(self.tape, cursor=cursor, page=page, playing=False)
                        view = Screen(p, width, height)
                        lines = view.render().plain.splitlines()
                        self.assertEqual(len(lines), height)
                        self.assertTrue(all(cell_len(row) == width for row in lines))
                        self.assertIn("4 检查", lines[0])
                        self.assertIn("退出", lines[-1])
                        if page == 3 and cursor == 9999:
                            self.assertIn("-383.00", "\n".join(lines))
                        if page == 4:
                            self.assertEqual(sum("未运行" in line[view.left:] for line in lines), 3)
        p = Player(self.tape)
        self.assertIn("扩大终端", Screen(p, 50, 15).render().plain)
        self.assertFalse(p.playing)

    def test_app(self):
        asyncio.run(self.exercise_app())

    async def exercise_app(self):
        p = Player(self.tape, cursor=60, playing=False)
        app = ReplayApp(p)
        async with app.run_test(size=(104, 30)) as pilot:
            await pilot.press("right", "enter")
            self.assertEqual((p.page, p.cursor), (2, 61))
            self.assertIn("先平多，再开空", app.view.render().plain)
            await pilot.press("right_square_bracket", "left_square_bracket")
            self.assertEqual(p.cursor, 61)
            await pilot.press("escape", "z", "plus")
            self.assertEqual((p.page, p.zoom, p.speed), (1, 2, 8))
            await pilot.press("3", "end")
            self.assertIn("-383.00", app.view.render().plain)
            await pilot.click(offset=(app.view.left + 1, 5))
            self.assertEqual(p.fee, 0)
            await pilot.press("c")
            self.assertEqual(p.fee, 0.25)
            await pilot.click(offset=(22, 0))
            self.assertEqual(p.page, 1)
            await pilot.click(offset=(52, 28))
            self.assertTrue(4000 < p.cursor < 6000)
            await pilot.press("home", "right_square_bracket", "right_square_bracket")
            self.assertEqual(p.cursor, 61)
            await pilot.click(offset=(app.view.left + 2, 23))
            self.assertEqual((p.page, p.cursor), (2, 61))
            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            self.assertEqual(app.view.width, 80)
            await pilot.press("4", "question_mark")
            self.assertEqual(p.page, 5)
            await pilot.press("space")
            await pilot.pause(0.2)
            await pilot.press("space")
            self.assertGreater(p.cursor, 61)
            self.assertFalse(p.playing)
            await pilot.press("q")
