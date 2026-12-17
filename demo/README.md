# A股终端沙箱（演示版）

在真实 A 股日线中切换策略、调整参数和查看回放。侧边栏显示未来数据抽查、成本复算和跨股票复现性的检查结果。

## 运行（Windows，在 D:\quant\nautilus-lab\demo 下）

```
..\.venv\Scripts\python.exe demo_ashare.py            # 默认 EMA 模板
..\.venv\Scripts\python.exe demo_ashare.py 300750     # 指定股票
..\.venv\Scripts\python.exe demo_ashare.py --strategy strategies\breakout.py
..\.venv\Scripts\python.exe demo_ashare.py --selftest  # 无头验证
```

## 策略模板与参数

内置六个模板，每个都说明策略的基本假设。模板包括 EMA 均线交叉、新高突破、趋势回踩、RSI 超卖反弹、布林带均值回归和动量。

| 按键 | 作用 |
|---|---|
| `[` `]` | 切换策略模板 |
| `↑` `↓` | 选择要调的参数 |
| `←` `→` | 调小 / 调大参数（立刻重跑回放 + 真实性检查） |
| `1`-`5` | 切换股票（茅台/平安银行/宁德时代/中国平安/五粮液） |
| 空格 | 暂停 / 继续 |
| `+` `-` | 加速 / 减速 |
| `v` | 重跑回测检查 |
| `a` | 打开策略助手 |
| `q` | 退出 |

## 让 agent 写策略

策略是一个包含 `generate_positions(df)` 函数的 Python 文件。接口见 `STRATEGY_API.md`，Claude Code 和 Codex 的说明见 `CLAUDE.md`。
在终端运行期间保存策略文件，沙箱会自动重跑回放。
