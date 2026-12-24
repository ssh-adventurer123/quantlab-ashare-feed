"""Check remapping through the editor and normal keyboard entry points."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from textual import events
from textual.widgets import Input, Static

from .__main__ import ReplayApp
from .agent_ui import Assistant, EXAMPLES
from .player import Player
from .shortcut_ui import ShortcutSettings
from .shortcuts import Shortcuts
from .tape import record


class ShortcutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_conflicts_and_contexts(self):
        shortcuts = Shortcuts(self.root)
        shortcuts.set("desk", "r", "d")
        self.assertEqual(shortcuts.resolve("desk", "d"), "r")
        self.assertEqual(shortcuts.resolve("desk", "r"), "")
        self.assertEqual(shortcuts.resolve("data", "d"), "d")
        with self.assertRaisesRegex(ValueError, "同时分配"):
            shortcuts.set("desk", "q", "d")
        with self.assertRaisesRegex(ValueError, "固定"):
            shortcuts.set("desk", "a", "ctrl+g")
        with self.assertRaisesRegex(ValueError, "同时分配"):
            shortcuts.set("assistant", "f2", "f4")
        self.assertEqual(Shortcuts(self.root).overrides, {"desk.r": "d"})
        shortcuts.path.write_text("{", encoding="utf-8")
        fallback = Shortcuts(self.root)
        self.assertTrue(fallback.load_error)
        self.assertEqual(fallback.resolve("desk", "r"), "r")

    def test_shortcut_editor(self):
        asyncio.run(self.exercise())

    async def exercise(self):
        app = ReplayApp(root=self.root)
        async with app.run_test(size=(68, 23)) as pilot:
            await pilot.press("7")
            x, y, *_ = next(hit for hit in app.view.hits if hit[3] == "shortcuts")
            await pilot.click(offset=(x + 2, y))
            editor = app.screen
            self.assertIsInstance(editor, ShortcutSettings)
            await pilot.press("enter", "s")
            self.assertIn("同时分配", str(editor.query_one("#shortcut-message", Static).content))
            await pilot.press("ctrl+q")
            self.assertIn("保留", str(editor.query_one("#shortcut-message", Static).content))
            await pilot.press("w")
            self.assertEqual(Shortcuts(self.root).overrides, {"desk.a": "w"})
            await pilot.click("#preset")
            await pilot.press("escape", "a")
            self.assertIs(app.screen, app.board.screen)
            self.assertIn("策略助手 6", app.view.render().plain)
            await pilot.press("w", "alt+3")
            assistant = app.screen
            self.assertIsInstance(assistant, Assistant)
            self.assertEqual(assistant.provider, "deepseek")
            await pilot.press("b", "2")
            # Windows virtual-terminal input can carry a printable character with Alt.
            app.post_message(events.Key("alt+2", "2"))
            await pilot.pause()
            self.assertEqual(assistant.provider, "codex")
            self.assertEqual(assistant.query_one("#prompt", Input).value, "b2")
            await pilot.press("alt+1")
            self.assertEqual(assistant.plan, EXAMPLES[1])
            await pilot.press("f2")
            self.assertEqual(assistant.plan, EXAMPLES[1])
            await pilot.press("escape", "7", "j")
            await pilot.click("#reset")
            await pilot.pause(.35)
            await pilot.click("#reset")
            self.assertEqual(Shortcuts(self.root).overrides, {})
            await pilot.press("escape", "a", "f4")
            self.assertEqual(app.screen.provider, "deepseek")
            await pilot.press("escape", "q")

    def test_reopen_replay_with_custom_keys(self):
        asyncio.run(self.replay())

    async def replay(self):
        shortcuts = Shortcuts(self.root)
        shortcuts.set("replay", "space", "v")
        shortcuts.set("replay", "b", "w")
        app = ReplayApp(root=self.root, player=Player(record(), playing=False))
        async with app.run_test(size=(98, 28)) as pilot:
            self.assertIn(" V ", app.view.render().plain)
            await pilot.press("space", "b")
            self.assertFalse(app.player.playing)
            await pilot.press("v")
            self.assertTrue(app.player.playing)
            await pilot.press("w")
            self.assertIsNone(app.player)
            await pilot.press("q")
