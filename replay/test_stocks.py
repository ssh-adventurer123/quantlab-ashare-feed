"""Local directory, failed imports and the terminal stock picker, without network calls."""
import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from rich.cells import cell_len

from .__main__ import ReplayApp
from .dashboard import Dashboard
from .desk import Desk
from .import_cn import import_stock
from .market import ROOT
from .series import Span, candles, cn_folder, periods
from .stocks import Picker, Stock, read_directory
from .tape import START, StrategySpec, record
from .workspace import Workspace, load_frames

CATL = Stock("sz300750", "宁德时代", "ndsd")
STAR = Stock("sh688981", "中芯国际", "zxgj")
BSE = Stock("bj920001", "纬达光电", "wdgd")
DIRECTORY = Path("market/cn/directory.json")


def fixture(url):
    if "scale=240" not in url:
        return b"null"
    prices = (10, 11, 12, 13, 14, 9, 8, 7, 12, 13)
    return json.dumps([dict(day=f"2025-03-{day:02}", open=n, high=n+1, low=n-1, close=n, volume=800)
                       for day, n in zip((3, 4, 5, 6, 7, 10, 11, 12, 13, 14), prices)]).encode()


class StockPickerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Workspace(self.root)
        for item in (CATL, STAR, BSE):
            self.store.stocks[item.code] = item

    @unittest.skipUnless((ROOT / DIRECTORY).exists(), "directory not installed")
    def test_directory(self):
        entries, stamp = read_directory(ROOT)
        self.assertTrue(stamp)
        self.assertGreater(len(entries), 4000)
        self.assertEqual(entries[CATL.code], CATL)
        self.assertIn(BSE.code, entries)
        self.assertNotIn("sz000003", entries)
        self.assertNotIn("bj430017", entries)
        self.assertNotIn("sh900948", entries)
        (self.root / DIRECTORY).parent.mkdir(parents=True)
        shutil.copyfile(ROOT / DIRECTORY, self.root / DIRECTORY)
        s = Workspace(self.root)
        self.assertEqual(len(s.stocks), len(entries))
        self.assertEqual(len(s.catalog), 1)
        (self.root / DIRECTORY).write_text("{}", encoding="utf8")
        self.assertTrue(Workspace(self.root).errors)

    def test_search_and_favorites(self):
        p = Picker(self.store)
        for query in ("300750", "300750.SZ", "SZ300750", "宁德", "ndsd", "NDSD"):
            p.command("ctrl+u", None)
            p.type_text(query)
            self.assertEqual(p.matches, [CATL.code])
        p.command("space", None)
        self.assertIn(CATL.code, Workspace(self.root).favorites)
        self.assertFalse(cn_folder(self.root, CATL.code).exists())
        p.command("ctrl+u", None)
        p.command("tab", None)
        self.assertEqual(p.matches, [CATL.code])
        p.command("space", None)
        self.assertIsNone(p.selected)
        self.assertFalse(Workspace(self.root).favorites)
        for index, sample in ((3, STAR), (4, CATL), (5, BSE)):
            p.command("filter", index)
            self.assertIn(sample.code, p.matches)
            self.assertTrue(all(code[:2] == sample.code[:2] for code in p.matches))

    def test_old_daily_rows_are_not_cached(self):
        def download(url):
            if "scale=240" not in url:
                return b"null"
            rows = json.loads(fixture(url))
            return json.dumps([dict(rows[0], day="1999-03-03"), *rows]).encode()

        import_stock(self.root, BSE, download)
        folder = cn_folder(self.root, BSE.code)
        meta = json.loads((folder / "manifest.json").read_bytes())[BSE.code + "-1d.csv"]
        self.assertEqual(meta["start"], "2025-03-03")
        self.assertEqual(meta["count"], 10)
        self.assertEqual(json.loads((folder / meta["raw"]).read_bytes()), json.loads(fixture("scale=240")))

    def test_failed_download_and_daily_only(self):
        with self.assertRaises(ValueError):
            import_stock(self.root, BSE, lambda _: b"invalid")
        self.assertFalse(cn_folder(self.root, BSE.code).exists())
        self.assertFalse(list((self.root / "market/cn/imports").iterdir()))
        self.assertEqual(Workspace(self.root).market, self.store.market)
        import_stock(self.root, BSE, fixture)
        s = Workspace(self.root)
        s.settings(1, False, BSE.code)
        self.assertEqual(periods(BSE.code, self.root), ("1d", "1w", "1mo", "1q", "1y"))
        self.assertEqual(s.span.dates(BSE.code, self.root), ("2025-03-03", "2025-03-14"))
        self.assertEqual(len(candles(self.root, BSE.code, Span("1w"))), 2)
        with self.assertRaises(ValueError):
            s.settings(1, False, BSE.code, Span("5m"))
        with self.assertRaises(ValueError):
            import_stock(self.root, BSE, lambda _: self.fail("duplicate download"))
        self.assertEqual(Workspace(self.root).market, BSE.code)

    def test_star_share_count_and_replay(self):
        import_stock(self.root, STAR, fixture)
        s = Workspace(self.root)
        s.settings(1, False, STAR.code)
        tape = record(StrategySpec("demo", 2, 3), STAR.code, self.root)
        self.assertGreaterEqual(len(tape.events), 2)
        opened = tape.frames[tape.events[0]]
        closed = tape.frames[tape.events[1]]
        self.assertEqual(closed.realized, 2 * (closed.fills[0].price - opened.entry))
        last = tape.frames[-1]
        self.assertEqual(tape.engine_total + 2 * last.position * last.close, START + last.pnl)
        s.save_run(tape)
        restored = Workspace(self.root)
        self.assertFalse(restored.errors)
        self.assertEqual(load_frames(self.root, restored.runs[0]), tape)

    def test_render_and_mouse(self):
        d = Desk(self.store)
        d.command("/")
        d.paste("宁德时代")
        for width, height in ((68, 23), (80, 24), (97, 30), (124, 38)):
            view = Dashboard(d, width, height)
            lines = view.render().plain.splitlines()
            self.assertTrue(all(cell_len(row) == width for row in lines))
            self.assertEqual(len(lines), height)
            row = next(i for i, line in enumerate(lines) if "SZ300750" in line)
            self.assertEqual(view.click(view.x + 1, row), ("favorite", CATL.code))
            self.assertEqual(view.click(view.x + 9, row), ("pick", CATL.code))
        self.assertEqual(d.command("enter"), CATL)
        d.command("escape")
        self.assertIsNone(d.picker)

    def test_keyboard(self):
        asyncio.run(self.exercise())

    async def exercise(self):
        import_stock(self.root, CATL, fixture)
        app = ReplayApp(root=self.root)
        app.desk.store.stocks[CATL.code] = CATL
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("s", "k", "q", "9")
            self.assertIsNone(app.player)
            self.assertIn("无结果", app.view.render().plain)
            await pilot.press("ctrl+u", *"ndsd", "space", "tab")
            self.assertEqual(app.desk.picker.matches, [CATL.code])
            await pilot.press("enter")
            self.assertEqual(app.desk.store.market, CATL.code)
            self.assertIn("宁德时代", app.view.render().plain)
            await pilot.press("t", "right", "enter", "k")
            await app.workers.wait_for_complete()
            self.assertEqual(app.player.tape.span.period, "1w")
            self.assertFalse(app.desk.store.runs)
            await pilot.press("b", "q")
        restored = Workspace(self.root)
        self.assertEqual(restored.favorites, {CATL.code})
        self.assertEqual(restored.market, CATL.code)
        self.assertEqual(restored.span, Span("1w"))
