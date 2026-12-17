# 策略接口 (STRATEGY_API)

沙箱里跑的每个策略就是一个 Python 文件，只需要暴露一个函数：

```python
import pandas as pd

NAME = "我的策略"            # 可选: 显示在 TUI 侧边栏
DESCRIPTION = "一句话说明"   # 可选

def generate_positions(df: pd.DataFrame) -> pd.Series:
    ...
```

## 输入 df

真实 A股日线（前复权），列：`date, open, high, low, close, volume`，
按日期升序，一行一天。内置 5 只股票各约 969 行（2022-12 ~ 2026-12）。

## 输出仓位序列

返回与 df 等长的 `pd.Series`（或等长 list / numpy 数组），每个值是
**当天要持有的仓位比例**：`0` = 空仓，`1` = 满仓，`0.5` = 半仓。
A股不能做空，只允许 0~1。

## 铁律：position[t] 只能用 t 之前的数据

`position[t]` 是第 t 天开盘时沙箱要调到的目标仓位，
它必须只由第 t 天**之前**的数据决定（最晚用到 t-1 收盘价）。
沙箱会在第 t 天开盘按这个目标下单（次日开盘成交、含滑点）。

实操就是一句话：**信号算出来后 `shift(1)`**。

```python
def generate_positions(df):
    fast = df["close"].ewm(span=10, adjust=False).mean()
    slow = df["close"].ewm(span=20, adjust=False).mean()
    signal = (fast > slow).astype(float)   # t 收盘才知道
    return signal.shift(1).fillna(0)       # t+1 才持有
```

## 回测检查会查什么

沙箱执行三项检查，并在侧边栏显示各项结果。

1. **未偷看未来**：随机抽 5 个切点，把切点及之后的价格 ×3 / ×0.3 扰动、
   或把数据截断到切点，历史仓位必须纹丝不动。以下写法都会被抓：
   - `shift(-1)`、用今天的涨跌决定今天的仓位、信号没 `shift(1)` 同根成交
   - 全样本归一化：`(close - close.mean()) / close.std()` 的 mean/std 含未来
   - 用 `len(df)` 或全样本统计量决定仓位大小
2. **已扣真实手续费**：申报净值必须与含强制成本的独立重算一致（沙箱自动申报，
   你不用管；但别指望高频换仓不花钱，成本在回放里逐笔真实扣除）。
3. **跨股票复现性**：沙箱会用另一只股票的行情重跑策略，
   要求结果可复现、仓位在 0~1、无 NaN。所以：
   - 不要用随机数（要用就固定种子）
   - 预热期算不出的指标用 `fillna(0)`，别留 NaN
   - 不要把某只股票的价格水平写死（如 `close > 1500`），换只股票就失效

## A股规则沙箱自动处理（你不用写）

- T+1：今天买的股票明天才能卖（卖单会被挡并在日志显示）
- 涨跌停：主板 ±10%、创业板（300 开头）±20%，涨停买不进、跌停卖不出
- 100 股一手；佣金万 2.5（最低 5 元）；卖出印花税万 5；滑点 0.1%
- 目标仓位变化太小（<2% 权益）不调仓，避免无谓换手吃费用

## 怎么跑

```bash
python demo_ashare.py                              # 默认 EMA 示例策略
python demo_ashare.py --strategy strategies/breakout.py
python demo_ashare.py 300750 --strategy my_strategy.py
python demo_ashare.py --selftest                   # 无头验证全部示例策略
```

在终端运行期间保存策略文件，沙箱会自动重载并重跑回放。策略发生错误时可查看日志。
