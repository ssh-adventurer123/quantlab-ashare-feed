"""Persist shortcut overrides and resolve keys within the current view."""
import json
import re
from pathlib import Path

from .workspace import write_json

GROUPS = {
    "desk": ("工作台", {
        "a": "打开策略助手", "u": "打开数据中心", "s": "打开股票池",
        "h": "同花顺设置", "n": "新建策略", "i": "导入策略",
        "e": "调整策略参数", "r": "运行回测", "t": "打开时间线", "k": "查看指标",
        "f": "下载分时行情", "q": "退出应用",
    }),
    "data": ("数据中心", {
        "d": "更新通达信日线", "i": "导入行情文件", "e": "导出离线行情",
        "s": "返回股票池",
    }),
    "replay": ("回放", {
        "space": "播放或暂停", "b": "返回工作台", "e": "修改策略参数",
        "t": "调整时间线", "g": "跳到日期", "m": "打开或关闭指标目录",
        "z": "切换图表跨度", "c": "查看或切换成本", "q": "退出应用",
    }),
    "assistant": ("策略助手", {
        "f2": "切换离线示例", "f3": "选择 Codex", "f4": "选择 DeepSeek",
        "f5": "浏览已保存策略", "f6": "查看或收起源码", "f7": "运行本地回测",
        "f8": "保存策略",
    }),
}
ASSISTANT_MODES = dict(zip(GROUPS["assistant"][1], ("sample", "codex", "deepseek", "recent", "source", "check", "save")))
DEFAULTS = {f"{group}.{key}": key for group, (_, actions) in GROUPS.items() for key in actions}
LABELS = {f"{group}.{key}": label for group, (_, actions) in GROUPS.items() for key, label in actions.items()}
FIXED = {
    "desk": set("0123456789/?jx") | {"ctrl+g"},
    "data": set("78u"),
    "replay": set("123456ikp?[]-+="),
    "assistant": set(),
}
PROTECTED = {"ctrl+" + key for key in "acehijmqrsuvwxz"}
KEY_PATTERN = re.compile(r"(?:[a-z0-9]|space|f(?:[1-9]|1[0-2])|(?:alt|ctrl)\+[a-z0-9])")


def key_name(key):
    return "Space" if key == "space" else key.title() if "+" in key else key.upper()


def event_key(event):
    if "+" not in event.key and event.character and event.character.isprintable():
        return "space" if event.character == " " else event.character.lower()
    return event.key.lower()


def active_actions(scope):
    local = [f"{scope}.{key}" for key in GROUPS[scope][1]]
    if scope in ("desk", "data"):
        local.extend(f"assistant.{key}" for key in ASSISTANT_MODES)
    if scope == "data":
        local.extend(f"desk.{key}" for key in "ahq")
    return local


ACTIVE = {scope: active_actions(scope) for scope in GROUPS}


class Shortcuts:
    def __init__(self, root):
        self.path = Path(root) / "shortcuts.json"
        self.overrides = {}
        self.load_error = False
        try:
            overrides = json.loads(self.path.read_text("utf-8"))
            self.validate(overrides)
            self.overrides = overrides
        except FileNotFoundError:
            pass
        except (ValueError, OSError):
            self.load_error = True

    def label(self, group, key):
        return key_name(self.overrides.get(f"{group}.{key}", key))

    def resolve(self, scope, key):
        for action in ACTIVE[scope]:
            if self.overrides.get(action, DEFAULTS[action]) == key:
                return DEFAULTS[action]
        # The old key is available for another binding when an action is changed.
        if any(DEFAULTS[action] == key for action in ACTIVE[scope]):
            return ""
        return key

    @staticmethod
    def validate(overrides):
        if not isinstance(overrides, dict):
            raise ValueError("快捷键配置格式有误。")
        for action, key in overrides.items():
            if action not in DEFAULTS or not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
                raise ValueError("可使用字母、数字、Space、F1–F12，或 Alt、Ctrl 加单键。")
            if key in PROTECTED or (key.startswith("ctrl+") and key[-1].isdigit()):
                raise ValueError(f"{key_name(key)} 由终端或输入操作保留。")
            if action.startswith("assistant.") and not (key.startswith("alt+") or re.fullmatch(r"f\d+", key)):
                raise ValueError("策略助手请使用 F 键或 Alt 组合键，以免在输入需求时误触。")
        for scope, actions in ACTIVE.items():
            used = {}
            for action in actions:
                key = overrides.get(action, DEFAULTS[action])
                if key in FIXED[scope]:
                    raise ValueError(f"{key_name(key)} 是{GROUPS[scope][0]}的固定按键。")
                if key in used:
                    raise ValueError(f"{key_name(key)} 同时分配给「{LABELS[used[key]]}」和「{LABELS[action]}」。")
                used[key] = action

    def save(self, overrides):
        self.validate(overrides)
        overrides = {action: key for action, key in overrides.items() if key != DEFAULTS[action]}
        write_json(self.path, overrides)
        self.overrides = overrides
        self.load_error = False

    def set(self, group, action, key):
        self.save({**self.overrides, f"{group}.{action}": key})

    def use_alt(self):
        self.save({**self.overrides,
                   **{f"assistant.{key}": f"alt+{i}" for i, key in enumerate(ASSISTANT_MODES, 1)}})
