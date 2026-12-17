"""HiThink contract, offline pack round-trip and keyboard/mouse tests. No live keys."""
import asyncio
import io
import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.error import HTTPError

import duckdb
from textual.widgets import Input, Static

from . import bulk, hithink as api, ths_vault
from .__main__ import ReplayApp
from .hithink_ui import HiThinkSettings
from .stocks import Stock

TOKEN = "private-example-token"
SIGNED = "https://storage.example.test/daily?signature=private-example-signature"
STOCKS = {c: Stock(c, c) for c in ("sh600519", "sz000001", "bj920001")}


class Response(io.BytesIO):
    status = 200

    def __init__(self, payload):
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        super().__init__(payload)
        self.headers = {"Content-Length": str(len(payload))}


def snapshot():
    return Response({"code": 0, "data": {"timestamp": 1784275991000,
                     "item": [{"thscode": "600519.SH", "last_price": 1277.8}]}})


def sign():
    return Response({"code": 0, "data": {"presigned_url": SIGNED}})


def parquet(path, *, price=10.12):
    with duckdb.connect() as db:
        db.execute("""
            COPY (
                SELECT symbol thscode, '1d' AS "interval", 'CNY' currency, 'none' adjusted,
                    epoch_ms(d::TIMESTAMP) - 28800000 AS date_ms,
                    10 open_price, 11 high_price, 9 low_price, ? AS close_price, 5000000000 volume
                FROM (VALUES ('600519.SH'), ('000001.SZ'), ('920001.BJ'), ('600000.SH')) codes(symbol)
                CROSS JOIN (VALUES ('2024-02-29'), ('2014-02-27'), ('2014-02-28')) days(d)
            ) TO ? (FORMAT PARQUET)
        """, [price, str(path)])
    return path.read_bytes()


class HiThinkTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(api.os.environ, {api.ENV_KEY: ""}))
        self.read = stack.enter_context(patch.object(ths_vault, "read", return_value=""))
        self.net = stack.enter_context(patch.object(api, "_open"))
        stack.enter_context(patch.object(api, "_directory", return_value=(b"list", "2024-03-01")))
        stack.enter_context(patch.object(api, "parse_directory", return_value=STOCKS))
        stack.enter_context(patch.object(bulk, "parse_directory", return_value=STOCKS))

    def test_credentials_and_snapshot(self):
        self.assertEqual(api.credentials()[0], "")
        api.os.environ[api.ENV_KEY] = "from-env"
        self.assertEqual(api.credentials()[0], "from-env")
        self.read.return_value = "stored"
        self.assertEqual(api.credentials()[0], "stored")
        for key in ("", " ", "abc\ndef"):
            with self.assertRaises(api.ServiceError):
                api.snapshot(key, "sh600519")
        self.net.assert_not_called()
        self.net.return_value = snapshot()
        line = api.snapshot(TOKEN, "sh600519")
        self.assertIn("600519.SH", line)
        self.assertIn("1277.80", line)
        req = self.net.call_args.args[0]
        self.assertEqual(req.full_url, api.SNAPSHOT_URL + "600519.SH")
        self.assertEqual(req.get_header("X-api-key"), TOKEN)
        self.assertNotIn(TOKEN, repr(bulk.BulkJob("probe", api_key=TOKEN)))

    def test_http_business_and_mismatched_responses_hide_secrets(self):
        self.net.side_effect = [
            HTTPError(api.SNAPSHOT_URL, 401, TOKEN, {}, io.BytesIO()),
            Response({"code": 2004, "message": TOKEN, "data": None}),
            Response({"code": 4001, "message": TOKEN}),
            Response({"code": 0, "data": {"item": []}}),
            snapshot(),
            Response(b"not-json"),
        ]
        for error in ("认证", "授权", "频率", "有效快照", "有效快照", "连接失败"):
            with self.assertRaisesRegex(api.ServiceError, error) as ctx:
                api.snapshot(TOKEN, "sz000001")
            self.assertNotIn(TOKEN, str(ctx.exception))

    def test_signed_download_retry_no_forwarded_key(self):
        target = self.root / "file"
        self.net.side_effect = [sign(), HTTPError(SIGNED, 403, SIGNED, {}, io.BytesIO()),
                                sign(), Response(b"download")]
        api._download(target, TOKEN, bulk.silent, None)
        self.assertEqual(target.read_bytes(), b"download")
        for i, call in enumerate(self.net.call_args_list):
            req = call.args[0]
            self.assertEqual(req.full_url, SIGNED if i % 2 else bulk.THS_URL)
            self.assertEqual(req.get_header("X-api-key"), None if i % 2 else TOKEN)
        self.net.side_effect = [Response({"code": 0, "data": {"presigned_url": "http://example.test"}})]
        with self.assertRaises(api.ServiceError):
            api._download(target, TOKEN, bulk.silent, None)
        self.net.side_effect = [sign(), OSError(SIGNED)]
        with self.assertRaises(api.ServiceError) as error:
            api._download(target, TOKEN, bulk.silent, None)
        self.assertNotIn("signature", str(error.exception))

    def test_converted_pack_round_trip(self):
        self.net.side_effect = [sign(), Response(parquet(self.root / "fake.parquet"))]
        index = bulk.import_all(self.root, hithink_key=TOKEN)
        self.assertEqual((index["first"], index["latest"], index["total"]), ("2014-02-28", "2024-02-29", 6))
        self.assertEqual(index["source"], bulk.THS_URL)
        self.assertEqual(index["format"], bulk.THS_FORMAT)
        for code, meta in index["feeds"].items():
            self.assertEqual(meta["source"], "THS")
            one, two = bulk.read_rows(self.root, code, meta)
            self.assertEqual(one, (20140228, 1000, 1100, 900, 1012, 5000000000))
            self.assertEqual(two[0], 20240229)
        dest = bulk.export_all(self.root)
        self.assertEqual(bulk.import_all(self.root / "second", dest), index)
        for f in self.root.rglob("*"):
            if f.is_file():
                self.assertNotIn(TOKEN.encode(), f.read_bytes())
                self.assertNotIn(b"private-example-signature", f.read_bytes())

    def test_cancel_bad_file_bad_prices_preserve_current(self):
        current = self.root / bulk.PACK
        current.parent.mkdir(parents=True)
        current.write_bytes(b"previous")
        event = Event()
        event.set()
        with self.assertRaisesRegex(ValueError, "取消"):
            bulk.import_all(self.root, hithink_key=TOKEN, stop=event)
        self.net.assert_not_called()
        for raw in [b"invalid", parquet(self.root / "bad.parquet", price=10.125)]:
            self.net.side_effect = [sign(), Response(raw)]
            with self.assertRaises(ValueError):
                bulk.import_all(self.root, hithink_key=TOKEN)
            self.assertEqual(current.read_bytes(), b"previous")
            self.assertEqual(list(current.parent.iterdir()), [current])

    def test_keyboard_and_mouse(self):
        asyncio.run(self.exercise())

    async def exercise(self):
        app = ReplayApp(root=self.root)
        self.net.return_value = snapshot()
        with patch.object(ths_vault, "save") as save, patch.object(ths_vault, "remove") as remove, \
                patch("replay.__main__.import_all", side_effect=api.ServiceError("测试中止")) as sync:
            async with app.run_test(size=(68, 23)) as pilot:
                await pilot.press("8")
                self.assertIn("同花顺 Financial API", app.view.render().plain)
                x, y, *_ = next(hit for hit in app.view.hits if hit[3] == "h" and hit[0] > 10)
                await pilot.click(offset=(x + 2, y))
                screen = app.screen
                self.assertIsInstance(screen, HiThinkSettings)
                field = screen.query_one(Input)
                self.assertTrue(field.password)
                await pilot.press("enter")
                self.assertIn("先输入", str(screen.query_one("#message", Static).content))
                self.net.assert_not_called()
                field.value = TOKEN
                await pilot.pause()
                await pilot.press("enter")
                await screen.workers.wait_for_complete()
                await pilot.pause()
                self.assertIn("快照正常", str(screen.query_one("#snapshot", Static).content))
                save.assert_not_called()
                self.read.return_value = TOKEN
                await pilot.press("ctrl+s")
                save.assert_called_once_with(TOKEN)
                self.assertEqual(field.value, "")
                await pilot.click("#forget")
                remove.assert_not_called()
                self.read.return_value = ""
                await pilot.pause(.4)
                await pilot.click("#forget")
                remove.assert_called_once()
                await pilot.press("escape", "u", "h")
                screen = app.screen
                screen.query_one(Input).value = TOKEN
                await pilot.pause()
                await pilot.click("#sync")
                sync.assert_not_called()
                await pilot.press("escape")
                self.assertEqual(screen.pending, "")
                await pilot.pause(.4)
                await pilot.click("#sync")
                await pilot.pause(.4)
                await pilot.click("#sync")
                await app.workers.wait_for_complete()
                await pilot.pause()
                sync.assert_called_once()
                self.assertEqual(sync.call_args.kwargs["hithink_key"], TOKEN)
                self.assertTrue(app.desk.bulk)
                self.assertFalse(app.desk.busy)
                self.assertIn("测试中止", app.view.render().plain)
                await pilot.press("escape", "q")
