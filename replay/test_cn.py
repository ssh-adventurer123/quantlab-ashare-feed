"""Offline A-share regression tests. Keep fixtures separate from user experiments."""
import asyncio
import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import numpy as np
from rich.cells import cell_len

from .__main__ import ReplayApp
from .indicators import Studies
from .market import ROOT
from .player import Player
from .screen import Screen
from .series import CN, CNPERIODS, Span, aggregate, candles, cn_candles
from .tape import START, record
from .workspace import Workspace, load_frames

FOLDER = Path("market/cn")
SH, SZ = CN


@unittest.skipUnless((ROOT / FOLDER / "manifest.json").exists(), "A-share data unavailable")
class ChinaMarketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tape = record(market=SH)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        shutil.copytree(ROOT / FOLDER, self.root / FOLDER)

    def test_raw_and_daily_reconciliation(self):
        folder = self.root / FOLDER
        meta = json.loads((folder / "manifest.json").read_text("utf8"))
        for name, entry in meta.items():
            self.assertEqual(sha256((folder / entry["raw"]).read_bytes()).hexdigest(), entry["source_sha256"])
            self.assertEqual(sha256((folder / name).read_bytes()).hexdigest(), entry["sha256"])
        for code in CN:
            day = {b.time.date(): b for b in cn_candles(self.root, code, "1d")}
            for period in ("1m", "5m"):
                delta = {}
                for bar in aggregate(cn_candles(self.root, code, period), "1d", True):
                    ref = day[bar.time.date()]
                    self.assertEqual(replace(bar, volume=ref.volume), ref)
                    if bar.volume != ref.volume:
                        delta[bar.time.date().isoformat()] = bar.volume - ref.volume
                self.assertEqual(delta, meta[f"{code}-{period}.csv"]["intraday_minus_daily_shares"])
        (folder / f"{SH}-1d.csv").write_bytes(b"truncated")
        self.assertNotIn(SH, Workspace(self.root).catalog)

    def test_periods_sessions_and_inclusive_dates(self):
        for code in CN:
            for period, size in zip(CNPERIODS, (1666, 560, 1920, 960, 640, 480, 320, 160, 80, 1970, 417, 98, 33, 9), strict=True):
                bars = candles(self.root, code, Span(period))
                self.assertEqual(len(bars), size)
                self.assertTrue(all(a.end <= b.time for a, b in zip(bars, bars[1:])))
                if period.endswith(("h", "m")):
                    self.assertTrue(all(b.end.hour < 12 or b.time.hour >= 13 for b in bars))
            base = candles(self.root, code, Span("1d", "2026-12-08", "2026-12-10"))
            week, = candles(self.root, code, Span("1w", "2026-12-08", "2026-12-10"))
            self.assertEqual(len(base), 3)
            self.assertEqual(week, replace(base[0], high=max(b.high for b in base), low=min(b.low for b in base),
                                          end=base[-1].end, close=base[-1].close, volume=sum(b.volume for b in base)))
            with self.assertRaises(ValueError):
                Span("5m", "2024-12-01", "").validate(code)
            with self.assertRaises(ValueError):
                Span("1d", "2026-12-01", "2026-11-25").validate(code)

    def test_next_open_t_plus_one_and_cash(self):
        for tape in (self.tape, record(market=SZ, root=self.root, span=Span("1m"))):
            bought = None
            blocked = 0
            for i, (f, bar) in enumerate(zip(tape.frames, tape.bars)):
                self.assertIn(f.position, (0, 1))
                if i and tape.frames[i-1].ready:
                    prev = tape.frames[i-1]
                    target = int(prev.fast >= prev.slow)
                    if not target and bought == f.time.date():
                        target = 1
                        blocked += 1
                    self.assertEqual(f.position, target)
                for fill in f.fills:
                    self.assertEqual(fill.price, bar.open)
                    self.assertTrue(tape.frames[i-1].ready)
                    if fill.closing:
                        self.assertLess(bought, f.time.date())
                        bought = None
                    else:
                        bought = f.time.date()
            if tape.market == SZ:
                self.assertGreater(blocked, 0)
            self.assertEqual(START + f.pnl, tape.engine_total + f.position * f.close)

    def test_snapshot_and_short_ranges(self):
        s = Workspace(self.root)
        span = Span("1d", "2026-12-15")
        tape = record(market=SH, root=self.root, span=span)
        self.assertEqual(len(tape.bars), 1)
        self.assertFalse(tape.events)
        p = Player(tape, playing=False, page=6)
        self.assertIn("预热", Screen(p, 80, 24).render().plain)
        self.assertFalse(record(market=SH, root=self.root, span=Span("1y")).events)
        s.settings(1, False, SH, span)
        result = s.save_run(tape)
        other = Workspace(self.root)
        self.assertEqual(other.results, [result])
        self.assertEqual(load_frames(self.root, other.runs[0]), tape)
        other.settings(1, False, SH, Span("1w"))
        self.assertFalse(other.results)
        self.assertEqual(other.history, [result])

    def test_indicators_use_only_prior_and_current_data(self):
        p = Player(self.tape, playing=False, page=6)
        length = 117
        p.seek(length - 1)
        partial = Studies(replace(self.tape, bars=self.tape.bars[:length], frames=self.tape.frames[:length]))
        self.assertEqual(len(partial.menu), 35)
        for i, item in enumerate(partial.menu):
            p.selected = i
            series = p.studies.get(item)
            self.assertEqual(len(series), len(item.labels.split()))
            for full, prefix in zip(series, partial.get(item)):
                self.assertTrue(np.isfinite(full[-1]), item.name)
                np.testing.assert_allclose(full[:length], prefix, equal_nan=True, err_msg=item.name)
            output = Screen(p, 77, 23).render().plain
            self.assertIn(item.name, output)
        lookup = {s.name: p.studies.get(s) for s in partial.menu}
        self.assertAlmostEqual(lookup["MA"][0][-1], sum(b.close for b in self.tape.bars[-5:]) / 500)
        self.assertEqual(lookup["VOL"][0][-1], self.tape.bars[-1].volume)
        self.assertTrue(np.isnan(lookup["RSI"][0][:14]).all())
        self.assertAlmostEqual(lookup["RSI"][0][-1], 62.2377, places=4)

    def test_screens_and_clicks(self):
        p = Player(self.tape, playing=False)
        p.seek(p.last)
        for w, h in ((68, 23), (77, 24), (80, 24), (100, 29), (122, 36)):
            for page in range(1, 8):
                p.page = page
                screen = Screen(p, w, h)
                lines = screen.render().plain.splitlines()
                self.assertIn("6 统计", lines[0])
                self.assertTrue(all(cell_len(row) == w for row in lines))
                self.assertEqual(len(lines), h)
                if page == 6:
                    self.assertIn("15:00", lines[-2])
                    screen.click(screen.left, 7)
                    self.assertLess(p.cursor, p.last)
                    p.seek(p.last)
        p.seek(0)
        p.show(7)
        self.assertIn("0 / 0 / 0", Screen(p, 100, 30).render().plain)

    def test_keyboard_flow(self):
        asyncio.run(self.exercise())

    async def exercise(self):
        app = ReplayApp(root=self.root)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("3", "right", "k")
            await app.workers.wait_for_complete()
            p = app.player
            self.assertEqual((p.tape.market, p.page, p.cursor), (SZ, 6, p.last))
            self.assertFalse(app.desk.store.history)
            await pilot.press("m", "tab", "tab")
            self.assertIn("布林带", app.view.render().plain)
            await pilot.press("escape")
            self.assertEqual(p.selected, 0)
            await pilot.press("m", "right", "enter")
            self.assertIn("DIF", app.view.render().plain)
            await pilot.press("m")
            await pilot.click(offset=(app.view.left, 4))
            self.assertEqual(p.selected, 0)
            self.assertIsNone(p.catalog_original)
            await pilot.press("tab", "down", "6")
            self.assertEqual(p.studies.menu[p.selected].name, "EMA")
            self.assertIn("最大回撤率", app.view.render().plain)
            await pilot.press("5", "g", *"202612101500", "enter")
            self.assertEqual(p.frame.time.strftime("%Y%m%d"), "20261210")
            await pilot.press("t", "left", "down", *"20261207", "r")
            await app.workers.wait_for_complete()
            self.assertEqual(app.player.tape.span, Span("2h", "2026-12-07"))
            self.assertEqual(len(app.player.tape.frames), 14)
            self.assertEqual(len(app.desk.store.runs), 1)
            await pilot.press("b", "5", "enter")
            await app.workers.wait_for_complete()
            self.assertEqual(app.player.tape.span, Span("2h", "2026-12-07"))
            await pilot.press("q")
