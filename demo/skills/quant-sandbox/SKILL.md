---
name: quant-sandbox
description: 在 A 股终端沙箱中编写、调整和回测量化策略。策略文件暴露 generate_positions(df)，沙箱支持历史行情回放、未来数据抽查、成本复算和跨股票复现性检查。
---

# A股终端沙箱策略写作

沙箱目录里有 `demo_ashare.py`（回放+TUI）、`STRATEGY_API.md`（接口规范）、
`strategies/`（示例策略）、`data/`（5 只 A股真实日线 CSV）。
动手前先读 `STRATEGY_API.md`。

## 接口

策略文件放 `strategies/` 下，暴露一个纯函数：

```python
import pandas as pd

NAME = "策略名"
DESCRIPTION = "一句话说明"

def generate_positions(df: pd.DataFrame) -> pd.Series:
    # df 列: date, open, high, low, close, volume (日线前复权, ~969 行)
    # 返回等长仓位序列: 0=空仓, 1=满仓, 只允许 0~1 (A股不能做空)
    fast = df["close"].ewm(span=10, adjust=False).mean()
    slow = df["close"].ewm(span=20, adjust=False).mean()
    return (fast > slow).astype(float).shift(1).fillna(0)
```

## 铁律

`position[t]` 只能用第 t 天之前的数据决定（最晚 t-1 收盘）。
信号算完必须 `shift(1)`；循环写法只读 `i` 及以前的行、仓位写到 `i+1`。

以下写法会触发回测检查异常。
- `shift(-1)`、用当日涨跌决定当日仓位、信号同根成交
- 全样本统计量 `close.mean()/std()/max()`（含未来）；改用 `rolling(...)`
- 用 `len(df)` 决定仓位；未固定种子的随机数；把价格水平写死
- 输出留 NaN（预热期 `fillna(0)`）、仓位超出 0~1

A股规则（T+1、涨跌停、100股一手、佣金万2.5、印花税万5、滑点0.1%）
沙箱自动处理，策略里不要写。

## 流程

1. 在 `strategies/` 新建策略文件（参考 ema_cross.py 向量式 /
   breakout.py、pullback.py 循环式）。不要改 demo_ashare.py / verifier_gate.py。
2. 用 `python demo_ashare.py --strategy strategies/<文件> --selftest-one` 运行检查。出现异常时，按结果定位并修正策略。
3. 告诉用户运行 `python demo_ashare.py --strategy strategies/<文件>` 看回放。
   TUI 开着时改文件保存会自动重新加载重跑，迭代直接改文件即可。
4. 汇报模拟收益、成交次数、费用和各项回测检查结果。
