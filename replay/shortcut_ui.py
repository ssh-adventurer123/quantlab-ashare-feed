"""Edit the current application's keyboard shortcuts."""
from rich.cells import cell_len
from rich.text import Text
from textual import events
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, OptionList, Static
from textual.widgets.option_list import Option

from .shortcuts import GROUPS, event_key, key_name


class ShortcutSettings(ModalScreen):
    CSS = """
    ShortcutSettings { align: center middle; background: #04070b 80%; }
    ShortcutSettings #shortcut-panel {
        width: 83; max-width: 100%; height: 25; max-height: 100%;
        background: #0d151d; color: #d5e1ed; border: solid #52647a; padding: 0 1;
    }
    ShortcutSettings Static { height: 1; }
    ShortcutSettings #shortcut-title { color: #9be9d2; text-style: bold; }
    ShortcutSettings #shortcut-columns { color: #9daec1; padding-left: 2; }
    ShortcutSettings #shortcut-list { height: 1fr; border: solid #34465b; padding: 0 1; background: #101c28; }
    ShortcutSettings #shortcut-list:focus { border: solid #91d6c5; }
    ShortcutSettings #shortcut-list > .option-list--option-highlighted { background: #283b4b; color: #e7f4fa; }
    ShortcutSettings Horizontal { height: 3; padding: 1 0; }
    ShortcutSettings Button {
        width: 1fr; min-width: 11; height: 1; border: none; padding: 0;
        background: #233345; color: #deebf5; text-style: none; margin-right: 1;
    }
    ShortcutSettings Button.active { background: #9be9d2; color: #071312; text-style: bold; }
    ShortcutSettings Button:focus, ShortcutSettings Button:hover { text-style: underline; }
    ShortcutSettings #shortcut-message { height: 2; color: #a9e9db; }
    ShortcutSettings #shortcut-message.error { color: #ffb997; }
    """

    def __init__(self, shortcuts):
        super().__init__()
        self.shortcuts = shortcuts
        self.group = "desk"
        self.capture = None
        self.confirm_reset = False

    def compose(self):
        with Vertical(id="shortcut-panel"):
            yield Static("设置  /  快捷键管理", id="shortcut-title")
            with Horizontal():
                for index, (group, (title, _)) in enumerate(GROUPS.items(), 1):
                    yield Button(f"{index} {title}", id=f"group-{group}")
            yield Static("操作                     当前按键         默认按键", id="shortcut-columns")
            yield OptionList(id="shortcut-list")
            yield Static("", id="shortcut-message", markup=False)
            with Horizontal():
                yield Button("免 F 键方案", id="preset")
                yield Button("恢复默认", id="reset")
                yield Button("返回", id="back")

    def on_mount(self):
        self.show_group()
        if self.shortcuts.load_error:
            self.status("本地快捷键配置无法读取，当前使用默认按键。", True)

    def status(self, message, error=False):
        note = self.query_one("#shortcut-message", Static)
        note.update(message)
        note.set_class(error, "error")

    def clear_reset(self):
        self.confirm_reset = False
        self.query_one("#reset", Button).label = "恢复默认"

    def show_group(self, index=0, message="↑ ↓ 选择，Enter 或点击一项改键。更改自动保存。"):
        self.capture = None
        self.clear_reset()
        for group in GROUPS:
            self.query_one(f"#group-{group}").set_class(group == self.group, "active")
        options = []
        for key, label in GROUPS[self.group][1].items():
            current = self.shortcuts.label(self.group, key)
            default = key_name(key)
            prompt = Text(label + " " * (25 - cell_len(label)))
            prompt.append(current.ljust(17), "#9be9d2" if current != default else "#e2ecf5")
            prompt.append(default, "#9daec1")
            options.append(Option(prompt, id=key))
        listing = self.query_one(OptionList)
        listing.set_options(options)
        listing.highlighted = index
        listing.focus()
        self.status(message)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected):
        event.stop()
        self.clear_reset()
        self.capture = (event.option.id, event.option_index)
        current = self.shortcuts.label(self.group, event.option.id)
        self.status(f"为「{GROUPS[self.group][1][event.option.id]}」按下新键（当前 {current}）。Esc 取消。")
        self.set_focus(None)

    def on_key(self, event: events.Key):
        key = event_key(event)
        if self.capture is not None:
            event.stop()
            event.prevent_default()
            action, index = self.capture
            if key == "escape":
                self.show_group(index, "已取消本次改键。")
                return
            try:
                self.shortcuts.set(self.group, action, key)
            except (ValueError, OSError) as error:
                self.status(str(error) if isinstance(error, ValueError) else "无法保存，请检查工作区权限。", True)
            else:
                self.show_group(index, f"已保存「{GROUPS[self.group][1][action]}」为 {key_name(key)}。")
        elif key == "escape":
            event.stop()
            if self.confirm_reset:
                self.clear_reset()
                self.status("已取消恢复默认。")
            else:
                self.dismiss()
        elif key in ("1", "2", "3", "4"):
            event.stop()
            self.group = tuple(GROUPS)[int(key) - 1]
            self.show_group()

    def on_button_pressed(self, event: Button.Pressed):
        event.stop()
        action = event.button.id
        if action.startswith("group-"):
            self.group = action.removeprefix("group-")
            self.show_group()
        elif action == "back":
            self.dismiss()
        elif action == "reset" and not self.confirm_reset:
            self.confirm_reset = True
            self.capture = None
            event.button.label = "确认恢复"
            self.status("再点一次恢复所有页面的默认快捷键。Esc 取消。")
        else:
            self.capture = None
            try:
                if action == "preset":
                    self.shortcuts.use_alt()
                    self.group = "assistant"
                    message = "已保存免 F 键方案。按 Alt+1 至 Alt+7 操作策略助手。"
                else:
                    self.shortcuts.save({})
                    message = "已恢复所有默认快捷键。"
            except (ValueError, OSError) as error:
                self.clear_reset()
                self.status(str(error) if isinstance(error, ValueError) else "无法保存，请检查工作区权限。", True)
            else:
                self.show_group(message=message)
