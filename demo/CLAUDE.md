# A股终端沙箱 — 给 Claude Code / Codex 的策略写作规范

在这个目录里协助用户用沙箱回放量化策略。先读 `STRATEGY_API.md`，策略文件需暴露 `generate_positions(df) -> 仓位序列`。

## 写策略的规矩

1. **新建策略文件放 `strategies/` 下**，如 `strategies/my_idea.py`，
   包含 `NAME`、`DESCRIPTION` 和 `generate_positions(df)`。
   不要改 `demo_ashare.py` 和 `verifier_gate.py`（那是沙箱和检查器）。
2. **铁律：`position[t]` 只能用 t 之前的数据。** 信号算完必须 `shift(1)`，
   或用循环时只读 `i` 及以前的行、把仓位写到 `i+1`。
   参考 `strategies/ema_cross.py`（向量式）和 `strategies/breakout.py`（循环式）。
3. **避免以下会触发检查异常的写法**
   - `shift(-1)`、用当日涨跌/当日 high-low 决定当日仓位
   - 全样本统计量：`close.mean()`、`close.std()`、`close.max()` 这类
     对整列求的统计含未来；要用就用 `rolling(...).mean()` 这类只看过去的
   - 用 `len(df)` 决定仓位；用未固定种子的随机数
   - 把价格水平写死（如 `close > 1500`）——策略会被拿到别的股票上验
4. **输出干净**：等长 Series，值在 0~1，预热期 `fillna(0)`，无 NaN。
5. **A股规则不用你写**：T+1、涨跌停、100股一手、佣金/印花税/滑点
   沙箱自动处理。你的仓位序列只是「每天想持有多少」。
6. df 列：`date, open, high, low, close, volume`，日线前复权，约 969 行。
   内置股票：600519 贵州茅台 / 000001 平安银行 / 300750 宁德时代 /
   601318 中国平安 / 000858 五粮液。

## 写完自检（必须做）

```bash
python demo_ashare.py --selftest                    # 全部示例策略 + 作弊哨兵
python demo_ashare.py --strategy strategies/你的策略.py --selftest-one
```

查看未来数据抽查、成本复算、跨股票复现性的结果。出现异常时，按检查结果定位并修正策略。

## 给用户的体验路径

运行 `python demo_ashare.py --strategy strategies/你的策略.py` 可查看回放。终端运行期间，保存策略文件会自动重跑回放。

## 说话方式

说明模拟收益、交易次数、费用和各项检查结果。出现亏损时，结合行情和成交记录说明原因。
