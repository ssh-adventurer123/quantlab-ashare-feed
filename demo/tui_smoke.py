"""TUI 无头冒烟: 启动 -> 切股票 -> 切模板/调参 -> 改策略文件自动重跑 -> 退出。"""
import asyncio
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo_ashare
from demo_ashare import SandboxTUI

STRAT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "strategies", "ema_cross.py")
BACKUP = STRAT + ".bak"


async def main():
    shutil.copy(STRAT, BACKUP)
    app = SandboxTUI("600519", STRAT)
    async with app.run_test() as pilot:
        await pilot.pause(1.5)
        assert app.fn is not None, "strategy not loaded"
        gen1 = demo_ashare.CONTROL["gen"]
        await pilot.press("3")
        await pilot.pause(0.8)
        assert app.code == "300750"
        with open(STRAT, "a", encoding="utf-8") as f:
            f.write("\n# smoke touch\n")
        await pilot.pause(1.5)
        gen2 = demo_ashare.CONTROL["gen"]
        assert gen2 > gen1, "file change did not trigger rerun"
        # 无 AI 新手模式: [ ] 切模板, 上下选参数, 左右调参
        await pilot.press("right_square_bracket")
        await pilot.pause(1.0)
        assert app.template_idx == 1, f"template switch failed {app.template_idx}"
        assert app.param_defs, "template has no params"
        await pilot.press("down")
        await pilot.pause(0.3)
        assert app.param_idx == 1, "param select failed"
        before = dict(app.params)
        gen_before = demo_ashare.CONTROL["gen"]
        await pilot.press("right")
        await pilot.pause(1.0)
        assert app.params != before, "param adjust did not change value"
        assert demo_ashare.CONTROL["gen"] > gen_before, "param adjust did not rerun"
        await pilot.press("c")  # 已移除的按键, 应无反应不崩
        await pilot.pause(0.5)
        assert app.template_idx == 1, "c key should do nothing"
        await pilot.press("left_square_bracket")
        await pilot.pause(1.0)
        assert app.template_idx == 0
        await pilot.press("space")
        await pilot.press("v")
        await pilot.pause(1.0)
        await pilot.press("q")
    shutil.move(BACKUP, STRAT)
    print("TUI SMOKE OK")


asyncio.run(main())
