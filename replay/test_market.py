"""Offline tests for the local FXCM snapshot; no network or user history writes."""
import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from .__main__ import ReplayApp
from .market import CSV_NAME, DIGEST, FOLDER, FXCM, ROOT, SIZE, SYNTH, normalize, read_quotes
from .tape import record
from .workspace import Result, Workspace, load_frames


@unittest.skipUnless((ROOT / FOLDER / CSV_NAME).exists(), "FXCM snapshot not imported")
class HistoricalDataTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        shutil.copytree(ROOT / FOLDER, self.root / FOLDER)

    def test_archives_and_checksum(self):
        folder = self.root / FOLDER
        data, meta = normalize(folder)
        self.assertEqual(meta, json.loads((folder / "manifest.json").read_text("utf-8")))
        self.assertEqual(meta["sha256"], DIGEST)
        self.assertEqual(meta["bars"], SIZE)
        self.assertEqual(data, (folder / CSV_NAME).read_bytes())
        self.assertEqual(len(meta["gaps_after_before_missing_minutes"]), 48)
        (folder / CSV_NAME).write_bytes(data[:-1])
        with self.assertRaisesRegex(ValueError, "校验失败"):
            read_quotes(self.root)
        self.assertTrue(Workspace(self.root).errors)

    def test_each_fill_and_decision(self):
        quotes = read_quotes(self.root)
        store = Workspace(self.root)
        self.assertEqual(store.market, FXCM)
        tape = record(market=FXCM, root=self.root)
        self.assertEqual(Result.measure(tape), store.examples[0])
        self.assertEqual(tape.events[0], 20)
        self.assertEqual(len(tape.frames), SIZE)
        self.assertEqual(tape.frames[-1].count, 3874)
        for i, (frame, (stamp, bid, ask, bc, ac)) in enumerate(zip(tape.frames, quotes)):
            self.assertEqual((frame.time, frame.close, frame.ask_close), (stamp, bc, ac))
            if i == SIZE - 1:
                bid, ask = bc, ac
                self.assertEqual(frame.position, 0)
            elif i >= 20:
                prev = tape.frames[i-1]
                self.assertEqual(frame.position, 1 if prev.fast >= prev.slow else -1)
            for fill in frame.fills:
                self.assertEqual(fill.price, ask if fill.side == 1 else bid)
            mark = ac if frame.position < 0 else bc
            self.assertEqual(frame.pnl, frame.realized + (mark - frame.entry) * frame.position)
        result = store.save_run(tape)
        self.assertEqual(load_frames(self.root, result).frames, tape.frames)
        store.settings(1, False, SYNTH)
        self.assertFalse(Workspace(self.root).runs)
        store.settings(1, False, FXCM)
        self.assertEqual(Workspace(self.root).runs, [result])

    def test_switch_and_play(self):
        asyncio.run(self.exercise())

    async def exercise(self):
        app = ReplayApp(root=self.root)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("3")
            self.assertIn("43,031", app.view.render().plain)
            await pilot.press("right")
            self.assertFalse(app.desk.store.historical)
            self.assertTrue(all(item.market == SYNTH for item in app.desk.store.results))
            await pilot.click(offset=(22, 4))
            self.assertTrue(app.desk.store.historical)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            self.assertEqual(app.player.tape.market, FXCM)
            await pilot.press("home", "right_square_bracket", "enter")
            view = app.view.render().plain
            self.assertIn("次根开盘成交", view)
            self.assertIn("22:39", view)
            self.assertIn("22:40", view)
            await pilot.press("b", "4")
            self.assertIn("含点差", app.view.render().plain)
            await pilot.press("5", "enter")
            await app.workers.wait_for_complete()
            self.assertEqual(app.player.tape.market, FXCM)
            await pilot.press("q")
