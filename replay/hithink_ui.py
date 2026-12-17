"""Configure HiThink independently from the strategy assistant and the active data pack."""
import os
from textual import work
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from . import hithink, ths_vault
from .bulk import BulkJob, provider_name


class HiThinkSettings(ModalScreen):
    BINDINGS = [("escape", "back", "返回"), ("ctrl+s", "save", "保存密钥")]
    CSS = """
    HiThinkSettings { align: center middle; background: #04070b 80%; }
    HiThinkSettings #panel {
        width: 82; max-width: 100%; height: 23; max-height: 100%;
        background: #0d151d; border: solid #52647a; padding: 0 1; color: #d5e1ed;
    }
    HiThinkSettings Static { height: 1; }
    HiThinkSettings .accent { color: #9be9d2; text-style: bold; }
    HiThinkSettings .muted { color: #9daec1; }
    HiThinkSettings #origin { margin-top: 1; }
    HiThinkSettings Input { height: 3; background: #101c28; border: solid #34465b; }
    HiThinkSettings Input:focus { border: solid #91d6c5; }
    HiThinkSettings Horizontal { height: 3; padding: 1 0; }
    HiThinkSettings Button {
        width: 1fr; min-width: 10; height: 1; border: none; padding: 0;
        background: #233345; color: #deebf5; text-style: none; margin-right: 1;
    }
    HiThinkSettings #probe, HiThinkSettings #sync {
        background: #9be9d2; color: #071312; text-style: bold;
    }
    HiThinkSettings #sync { width: 2fr; }
    HiThinkSettings #sync.confirm, HiThinkSettings #forget.confirm {
        background: #ffbf8d; color: #1d150c; text-style: bold;
    }
    HiThinkSettings Button:focus, HiThinkSettings Button:hover { tint: #88adff 28%; text-style: underline; }
    HiThinkSettings Button:disabled { opacity: 35%; }
    HiThinkSettings #snapshot { height: 2; color: #a6deff; }
    HiThinkSettings #message { height: 2; color: #a9e9db; }
    HiThinkSettings #message.error { color: #ffb997; }
    """

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.pending = ""
        self.checking = self.closing = False

    def compose(self):
        pack = self.store.pack
        active = (f"当前日线   {provider_name(pack)}   {pack['first']} → {pack['latest']}"
                  f"   {len(pack['feeds']):,} 只" if pack else "当前尚未安装全市场日线")
        with Vertical(id="panel"):
            yield Static("设置  /  数据源管理     同花顺 Financial API", classes="accent")
            yield Static("密钥管理   fuyao.aicubes.cn/admin/                 Esc 返回", classes="muted")
            yield Static("", id="origin", markup=False)
            yield Input(id="api-key", password=True, placeholder="粘贴 API Key，按 Enter 测试连接")
            yield Static("优先使用本次输入，其次为 Windows 凭据、HITHINK_FINANCE_API_KEY。", classes="muted")
            with Horizontal():
                yield Button("测试连接", id="probe")
                yield Button("保存密钥", id="persist")
                yield Button("申请密钥", id="apply")
                yield Button("删除密钥", id="forget")
            yield Static("测试只读取一只股票的快照，不会修改本地行情。", id="snapshot", markup=False)
            yield Static("全市场同步   /   沪深京 A 股  ·  近 10 年  ·  不复权", classes="accent")
            yield Static(active, id="current", markup=False)
            yield Static("使用巨潮名录筛选。校验通过后替换当前日线，保留分钟线与战绩。", classes="muted")
            with Horizontal():
                yield Button("同步全市场日线", id="sync")
                yield Button("返回", id="back")
            yield Static("仅点保存才写入本机 Windows 凭据管理器。", id="message", markup=False)

    def on_mount(self):
        self._refresh_key()
        self.query_one(Input).focus()

    def _refresh_key(self):
        key, origin, stored = hithink.credentials()
        self.origin = origin
        self.configured = bool(key)
        self.stored = stored
        self._controls()

    def _controls(self):
        field = self.query_one(Input)
        typed = bool(field.value.strip())
        origin = "本次输入" if typed else self.origin
        self.query_one("#origin", Static).update("API Key    /    " + origin)
        field.disabled = self.checking
        field.placeholder = "留空沿用已配置的密钥，粘贴新密钥可覆盖" if self.configured else "粘贴 API Key，按 Enter 测试连接"
        self.query_one("#persist", Button).disabled = self.checking or not typed
        self.query_one("#forget", Button).disabled = self.checking or not self.stored
        self.query_one("#probe", Button).disabled = self.checking
        self.query_one("#sync", Button).disabled = self.checking
        for name, title, confirm in (("sync", "同步全市场日线", "确认下载并启用"),
                                     ("forget", "删除密钥", "确认删除")):
            button = self.query_one("#" + name, Button)
            button.label = confirm if self.pending == name else title
            button.set_class(self.pending == name, "confirm")

    def _message(self, text, error=False):
        note = self.query_one("#message", Static)
        note.update(text)
        note.set_class(error, "error")

    def _key(self):
        return hithink.validate_key(self.query_one(Input).value.strip() or hithink.credentials()[0])

    def on_input_changed(self, event: Input.Changed):
        if self.closing:
            return
        self.pending = ""
        self.query_one("#snapshot", Static).update("测试只读取一只股票的快照，不会修改本地行情。")
        if event.value:
            self._message("Enter 测试连接    Ctrl+S 保存到本机    Esc 返回")
        self._controls()

    def on_input_submitted(self, event: Input.Submitted):
        self._choose("probe")

    def on_button_pressed(self, event: Button.Pressed):
        self._choose(event.button.id)

    def action_save(self):
        self._choose("persist")

    def action_back(self):
        if self.pending:
            self.pending = ""
            self._controls()
            self._message("已取消，未作更改。")
        elif not self.closing:
            self.closing = True
            self.query_one(Input).value = ""
            self.dismiss(None)

    def _choose(self, action):
        if self.closing:
            return
        if action == "back":
            self.action_back()
            return
        if self.checking:
            return
        confirmed = self.pending == action
        self.pending = ""
        try:
            if action == "apply":
                try:
                    os.startfile(hithink.ADMIN_URL)
                except (AttributeError, OSError):
                    self._message("请在浏览器打开 " + hithink.ADMIN_URL, True)
                else:
                    self._message("请在官方管理页生成 API Key，再粘贴到上方输入框。")
            elif action == "persist":
                field = self.query_one(Input)
                ths_vault.save(hithink.validate_key(field.value))
                field.value = ""
                self._refresh_key()
                self._message("密钥已保存到当前 Windows 用户的凭据管理器，可随时删除。")
            elif action == "forget" and self.stored:
                if not confirmed:
                    self.pending = action
                    self._message("再按一次删除本机保存的密钥。环境变量不受影响。Esc 取消。")
                else:
                    ths_vault.remove()
                    self._refresh_key()
                    self.query_one("#snapshot", Static).update("")
                    self._message("已删除 Windows 中的同花顺密钥。")
            elif action == "probe":
                job = BulkJob("probe", api_key=self._key())
                self.checking = True
                self.query_one("#snapshot", Static).update("正在请求同花顺行情快照…")
                self._message("密钥只随请求发送给同花顺。")
                self._probe(job)
            elif action == "sync":
                key = self._key()
                if not confirmed:
                    self.pending = action
                    self._message("确认后下载并替换当前日线包。要保留旧包，请先在数据中心按 E 导出。Esc 取消。")
                else:
                    self.closing = True
                    self.query_one(Input).value = ""
                    self.dismiss(BulkJob("hithink", api_key=key))
                    return
        except hithink.ServiceError as exc:
            self._message(str(exc), True)
        except (ValueError, OSError):
            self._message("无法更改 Windows 凭据。仍可临时输入密钥或使用环境变量。", True)
        self._controls()

    @work(thread=True, exit_on_error=False)
    def _probe(self, job):
        try:
            result = hithink.snapshot(job.api_key, self.store.market)
        except hithink.ServiceError as exc:
            result, error = "", str(exc)
        except Exception:
            result, error = "", "无法获取同花顺行情快照，请稍后再试。"
        else:
            error = ""
        self.app.call_from_thread(self._finish, result, error)

    def _finish(self, result, error):
        if self.closing or not self.is_mounted:
            return
        self.checking = False
        self._controls()
        self.query_one("#snapshot", Static).update(result or "连接测试失败")
        self._message(error or "快照接口连接成功。全市场整包权限在同步时单独检查。", bool(error))
        self.query_one("#probe", Button).focus()
