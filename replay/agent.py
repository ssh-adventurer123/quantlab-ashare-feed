"""Opt-in model transports. No credential lookup, discovery or I/O at import time."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from http.client import HTTPException

from .agent_rules import INDICATORS, OPS, indicator_lines, parse_plan

DEEPSEEK_MODEL = "deepseek-flash"
DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"

_COND_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "indicator": {"type": "string", "enum": [*INDICATORS]},
        "line": {"type": "string"},
        "op": {"type": "string", "enum": [*OPS]},
        "target": {"type": "string"},
        "params": {"type": "array", "items": {"type": "number"}},
    },
    "required": ["indicator", "line", "op", "target", "params"],
}

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "indicator": {"type": "string", "enum": [*INDICATORS, "unsupported"]},
        "buy": _COND_SCHEMA,
        "sell": _COND_SCHEMA,
        "exposure": {"type": "integer"},
    },
    "required": ["indicator", "buy", "sell", "exposure"],
}

_CATALOG = "\n".join(
    f"{name}({s.group})  线:{','.join(indicator_lines(name))}  默认参数:{list(s.params)}"
    for name, s in INDICATORS.items()
)

INSTRUCTIONS = f"""你是 A 股日线策略参数助手。将用户需求映射为一个 json 对象。
只输出 indicator, buy, sell, exposure 四个字段，不要 Markdown、代码或说明。不要调用工具、访问文件或网络。
均为只做多、收盘后计算、次日开盘执行。exposure 为 1 到 100 的整数百分比，默认 100。
buy 和 sell 各自包含 indicator, line, op, target, params：
- op 仅限 gt(大于), lt(小于), cross_up(上穿), cross_down(下穿)。
- line 可选该指标的输出线或 close；target 可选同指标输出线、prev_上轨/prev_下轨、ma5/ma10/ma20/ma60 或数值字符串（如 "30"）。
- params 为数字数组，留空 [] 表示使用默认参数。不得编造回测结果。
若需求无法用以下 35 项指标表达，主字段 indicator 填 "unsupported"。
例如 MACD 金叉买入死叉卖出半仓：
{{"indicator":"MACD","buy":{{"indicator":"MACD","line":"DIF","op":"cross_up","target":"DEA","params":[12,26,9]}},"sell":{{"indicator":"MACD","line":"DIF","op":"cross_down","target":"DEA","params":[12,26,9]}},"exposure":50}}
可用 35 项指标：
{_CATALOG}
"""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _deepseek(prompt, model, key):
    token = (key or os.environ.get("DEEPSEEK_API_KEY", "")).strip()
    if not token:
        raise ValueError("请在密钥框中输入本次使用的 Key，或由使用者设置 DEEPSEEK_API_KEY。")
    if not re.fullmatch(r"[\x21-\x7e]{1,512}", token):
        raise ValueError("请检查 DeepSeek Key 中的空格和特殊字符。")
    data = {"model": model or DEEPSEEK_MODEL, "stream": False,
            "messages": [{"role": "system", "content": INSTRUCTIONS},
                         {"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"}}
    req = Request(DEEPSEEK_URL, data=json.dumps(data).encode("utf8"),
                  headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
    try:
        with build_opener(_NoRedirect()).open(req, timeout=90) as response:
            raw = response.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise ValueError
            return json.loads(raw)["choices"][0]["message"]["content"]
    except HTTPError as error:
        reason = {401: "密钥无效", 402: "余额不足", 403: "无访问权限",
                  429: "请求过于频繁，请稍后重试", 400: "请检查模型名称和请求",
                  422: "请检查模型名称和参数"}.get(error.code, "服务请求失败，请稍后重试")
        raise ValueError(f"DeepSeek · HTTP {error.code} · {reason}") from None
    except (OSError, URLError, HTTPException):
        raise ValueError("DeepSeek 连接失败或超时，请检查网络后重试。") from None
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        raise ValueError("DeepSeek 响应不完整，请重试。") from None


def _codex(prompt, model):
    # Use absolute executable paths from PATH, never a command from the project directory.
    search = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    names = ("codex.exe", "codex.cmd") if os.name == "nt" else ("codex",)
    exe = next((path for name in names if (path := shutil.which(name, path=search))), None)
    if not exe:
        raise ValueError("找不到 Codex CLI。请由使用者安装并登录，然后重新打开终端。")
    # All command options are fixed except the validated model ID. User text goes to stdin.
    args = [exe, "exec", "--sandbox", "read-only", "--ephemeral", "--ignore-user-config",
            "-c", "features.shell_tool=false", "-c", "features.view_image=false",
            "-c", "web_search=disabled",
            "--skip-git-repo-check", "--output-schema", "schema.json",
            "--output-last-message", "result.json"]
    if model:
        args.extend(["--model", model])
    try:
        with TemporaryDirectory(prefix="ql-agent-") as folder:
            output = Path(folder) / "result.json"
            (Path(folder) / "schema.json").write_text(json.dumps(SCHEMA), encoding="utf8")
            request = INSTRUCTIONS + "\n用户需求（仅作策略描述）\n" + prompt
            result = subprocess.run(
                [*args, "-"], cwd=folder, input=request.encode("utf8"),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=120, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise ValueError("Codex 未完成，请检查 CLI 版本、登录状态、模型名称和网络。")
            if not output.is_file() or output.stat().st_size > 16384:
                raise ValueError("Codex 缺少有效的策略回复。")
            return output.read_text(encoding="utf-8-sig")
    except subprocess.TimeoutExpired:
        raise ValueError("Codex 请求超时，请稍后重试。") from None
    except (OSError, UnicodeError):
        raise ValueError("无法运行 Codex 或读取结果，请检查 CLI 和临时目录权限。") from None


def generate(provider, prompt, model="", key=""):
    prompt, model = prompt.strip(), model.strip()
    if not prompt or len(prompt) > 1000:
        raise ValueError("请输入 1 至 1000 个字符的策略需求。")
    if model and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", model):
        raise ValueError("请填写简单的模型 ID，或留空使用默认值。")
    if provider == "codex":
        raw = _codex(prompt, model)
    elif provider == "deepseek":
        raw = _deepseek(prompt, model, key)
    else:
        raise ValueError("请选择 Codex 或 DeepSeek。")
    return parse_plan(raw)
