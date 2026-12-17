"""Offline checks for archive boundaries, cancellation, and new workspaces."""
import json
import struct
import tempfile
import unittest
import zipfile
from hashlib import sha256
from pathlib import Path
from threading import Event
from unittest.mock import patch

from .bulk import PACK, ROW, build_pack, export_all, import_all, installed, normalize, verify
from .dashboard import Dashboard
from .desk import Desk
from .market import ROOT
from .series import Span, candles, daily_window_start, periods
from .stocks import Stock
from .tape import record
from .workspace import Workspace, load_frames


class BulkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_price_order_date_and_shape(self):
        good = ROW.pack(20260105, 1354, 1389, 1330, 1377, 3000000001)
        data, meta = normalize(good, "sz000001", 20260106, False)
        self.assertEqual(data, good)
        self.assertEqual(meta["start"], "2026-01-05")
        for bad in (good[:-1], good + good, ROW.pack(20260230, 10, 11, 10, 10, 3),
                    ROW.pack(20260401, 10, 11, 12, 10, 3)):
            with self.assertRaises(ValueError):
                normalize(bad, "sz000001", 20261231, False)

    def test_calendar_boundary(self):
        self.assertEqual(daily_window_start("2026-12-15"), "2016-12-15")
        self.assertEqual(daily_window_start("2024-02-29"), "2014-02-28")

    def test_market_window_across_imports_and_exports(self):
        stocks = {f"sz{n:06}": Stock(f"sz{n:06}", f"测试{n}") for n in range(1, 11)}
        directory = b"test-directory"
        listing = self.root / "market/cn/directory.json"
        listing.parent.mkdir(parents=True)
        listing.write_text(json.dumps(dict(date="2025-01-01", data=directory.decode(),
                                           sha256=sha256(directory).hexdigest())), "utf8")
        source = self.root / "hsjday.zip"
        with zipfile.ZipFile(source, "w") as archive:
            for i, code in enumerate(stocks):
                dates = [20140303, 20140304, 20230303]
                if i == 0:
                    dates.append(20240304)
                if i == 9:
                    dates = [20140303]
                archive.writestr(code + ".day", b"".join(
                    struct.pack("<8I", day, 101, 102, 98, 99, 0, 800, 0) for day in dates))
        with patch("replay.bulk.parse_directory", return_value=stocks):
            legacy = self.root / PACK
            legacy.parent.mkdir(parents=True)
            build_pack(source, legacy, directory, "2025-01-01")
            before = legacy.read_bytes()
            exported = export_all(self.root)
            self.assertEqual(legacy.read_bytes(), before)
            _, meta = verify(exported)
            self.assertEqual((meta["first"], meta["latest"]), ("2014-03-04", "2024-03-04"))
            self.assertEqual(meta["total"], 19)
            self.assertEqual(meta["missing"], ["sz000010"])
            self.assertEqual(meta["feeds"]["sz000002"]["count"], 2)
            self.assertEqual(meta["feeds"]["sz000002"]["start"], "2014-03-04")
            stop = Event()

            def cancel(stage, *_):
                if "10 年" in stage:
                    stop.set()

            with self.assertRaisesRegex(ValueError, "取消"):
                import_all(self.root, legacy, cancel, stop)
            self.assertEqual(legacy.read_bytes(), before)
            for path in (legacy, source, exported):
                self.assertEqual(import_all(self.root, path), meta)
                self.assertEqual(verify(legacy)[1], meta)

    def test_no_partial_writes(self):
        path = self.root / PACK
        path.parent.mkdir(parents=True)
        original = b"already exists"
        path.write_bytes(original)
        bad = self.root / "input.zip"
        with zipfile.ZipFile(bad, "w") as archive:
            archive.writestr("../a.day", b"bad")
        with self.assertRaises(ValueError):
            import_all(self.root, bad)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse((self.root / "a.day").exists())
        stop = Event()
        stop.set()
        with self.assertRaisesRegex(ValueError, "取消"):
            import_all(self.root, bad, stop=stop)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_empty_workspace_and_file_input(self):
        d = Desk(Workspace(self.root))
        d.command("u")
        self.assertIn("联网下载", Dashboard(d, 68, 23).render().plain)
        self.assertEqual(d.command("d").action, "online")
        d.command("i")
        with self.assertRaises(ValueError):
            d.command("enter")
        d.paste('"D:/data path/中文.qlpack"')
        job = d.command("enter")
        self.assertEqual(job.path, "D:/data path/中文.qlpack")
        d.command("escape")
        self.assertFalse(d.bulk)
        with self.assertRaises(ValueError):
            export_all(self.root)

    @unittest.skipUnless((ROOT / PACK).exists(), "optional offline daily archive")
    def test_real_archive_import_export_and_replay(self):
        (self.root / "favorites.json").write_text('["sh600036"]')
        stocks, index = installed(ROOT)
        meta = import_all(self.root, ROOT / PACK)
        self.assertGreaterEqual(meta["first"], daily_window_start(meta["latest"]))
        self.assertEqual(meta["total"], index["total"])
        self.assertEqual(len(stocks), sum(meta["exchanges"].values()) + len(meta["missing"]))
        s = Workspace(self.root)
        self.assertFalse(s.errors)
        self.assertEqual(s.favorites, {"sh600036"})
        self.assertEqual(len(s.feeds), len(meta["feeds"]))
        self.assertTrue((self.root / PACK.with_name("coverage.csv")).exists())
        d = Desk(s)
        d.command("u")
        for width, height in [(68, 23), (80, 24), (100, 30), (122, 36)]:
            view = Dashboard(d, width, height)
            screen = view.render().plain
            self.assertIn("近 10 年", screen)
            self.assertIn(f"{meta['total']:,}", screen)
            self.assertLessEqual(len(view.lines), view.h)
        d.command("s")
        d.paste("600036")
        self.assertIsNone(d.command("enter"))
        self.assertEqual(s.market, "sh600036")
        self.assertEqual(periods(s.market, self.root), ("1d", "1w", "1mo", "1q", "1y"))
        for code in ("sh600036", "sz000002", "bj920001"):
            bars = candles(self.root, code, Span("1d"))
            self.assertEqual(len(bars), s.feeds[code]["1d"]["count"])
            self.assertEqual(bars[-1], s.recent_bars(code)[-1])
        tape = record(market=s.market, root=self.root)
        self.assertEqual(tape.dataset, s.dataset)
        s.save_run(tape)
        reloaded = Workspace(self.root)
        self.assertEqual(load_frames(self.root, reloaded.runs[0]), tape)
        package = export_all(self.root)
        with zipfile.ZipFile(package) as z:
            self.assertEqual(set(z.namelist()), {"directory.json", "index.json"} |
                             {code+".bin" for code in s.feeds})
