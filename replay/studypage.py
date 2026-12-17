"""Technical and performance views for the current replay cursor."""
from dataclasses import replace
from math import isfinite

from .charts import (AXIS, ACTIVE, BASE, BOLD, GOLD, GREEN, LINE, MUTED, RED, TAG,
                     WHITE, chart, compact, indices, pair, price, txt)
from .tape import START


NAMES = {
    "RSI": "相对强弱指数", "MACD": "指数平滑异同移动平均线", "KDJ": "随机指标",
    "STOCH": "随机振荡器", "STOCHRSI": "随机相对强弱指数", "CCI": "顺势指标",
    "WILLR": "威廉指标", "ROC": "变动率", "MOM": "动量", "CMO": "钱德动量振荡器",
    "PPO": "价格百分比振荡器", "TRIX": "三重指数平均线变动率", "ULTOSC": "终极振荡器",
    "MA": "移动平均线", "EMA": "指数移动平均线", "WMA": "加权移动平均线",
    "DEMA": "双重指数移动平均线", "TEMA": "三重指数移动平均线", "KAMA": "自适应均线",
    "SAR": "抛物线转向", "DMI": "趋向指标", "ADX": "平均趋向指数", "AROON": "阿隆指标",
    "LINEARREG": "线性回归", "BOLL": "布林带", "ATR": "平均真实波幅", "NATR": "标准化真实波幅",
    "TRANGE": "真实波幅", "STDDEV": "标准差", "DONCHIAN": "唐奇安通道", "VOL": "成交量",
    "OBV": "能量潮", "MFI": "资金流量指数", "AD": "累积派发线", "ADOSC": "佳庆振荡器",
}


def catalog_rows(menu, width):
    columns = min(7, width // 11)
    for name in dict.fromkeys(item.group for item in menu):
        group = [i for i, item in enumerate(menu) if item.group == name]
        for offset in range(0, len(group), columns):
            yield group[offset:offset + columns]


def catalog_page(view):
    p, w = view.p, view.w
    menu = p.studies.menu
    item = menu[p.selected]
    lines = [pair(txt((f"指标目录   {len(menu)}", BOLD)), txt(("方向键选择   Enter 查看", MUTED)), w)]
    size = w // min(7, w // 11)
    previous = None

    def select(i):
        p.selected = i
        p.catalog()

    for row in catalog_rows(menu, w):
        group = menu[row[0]].group
        if group != previous:
            if view.rows >= 22:
                lines.append(txt())
            previous = group
            lines.append(txt((group + "  ", GOLD if group == item.group else BASE), ("─" * (w-6), LINE)))
        line = txt()
        for i in row:
            x, y = view.left + line.cell_len, 2 + len(lines)
            line.append(menu[i].name.center(size-1), ACTIVE if i == p.selected else f"{BASE} on {TAG}")
            line.append(" ")
            view.hits.append((x, x+size-1, y, y+1, lambda _, n=i: select(n)))
        lines.append(line)
    if len(lines) + 3 <= view.rows:
        lines.append(txt())
    lines.append(txt((item.name + "   " + NAMES[item.name], BOLD)))
    lines.append(txt((item.hint, MUTED)))
    return lines


def candles(bars, height, scale):
    lo = min(b.low for b in bars if b is not None)
    hi = max(b.high for b in bars if b is not None)
    def y(value):
        return round((hi - value) * (2 * height - 1) / (hi - lo)) if hi != lo else height
    lines = [txt() for _ in range(height)]
    for bar in bars:
        if bar is None:
            for line in lines:
                line.append(" ")
            continue
        color = GREEN if bar.close >= bar.open else RED
        a, b = sorted((y(bar.open), y(bar.close)))
        top, bottom = y(bar.high), y(bar.low)
        for j, line in enumerate(lines):
            upper, lower = j * 2, j * 2 + 1
            if a <= upper and lower <= b:
                line.append("█", color)
            elif a <= upper <= b:
                line.append("▀", color)
            elif a <= lower <= b:
                line.append("▄", color)
            elif top <= upper and lower <= bottom:
                line.append("│", color)
            elif top <= upper <= bottom:
                line.append("╵", color)
            elif top <= lower <= bottom:
                line.append("╷", color)
            else:
                line.append("·" if j in (0, height - 1) else " ", LINE)
    for j, v in [(0, hi), (height-1, lo)]:
        lines[j].append(f"{price(v, scale):>10}", MUTED)
    return lines


def study_page(view):
    p, w = view.p, view.w
    if p.catalog_original is not None:
        return catalog_page(view)
    bank = p.studies
    item = bank.menu[p.selected]
    series = bank.get(item)
    lines = []
    groups = list(dict.fromkeys(s.group for s in bank.menu))
    line = txt()
    for name in groups:
        idx = next(i for i, s in enumerate(bank.menu) if s.group == name)
        start = view.left + line.cell_len
        line.append(f" {name} ", ACTIVE if name == item.group else MUTED)
        view.hits.append((start, start + 6, 2, 3, lambda _, i=idx: setattr(p, "selected", i)))
        line.append(" ")
    zoom = f" ×{p.zoom}" if p.zoom > 1 else ""
    lines.append(pair(line, txt((f"{p.selected+1}/{len(bank.menu)}  {p.tape.span.period}{zoom}", MUTED)), w))
    args = ",".join(str(x) for x in item.params)
    label = item.name + (f"({args})" if args else "")
    hint = txt((f"{view.cap('m')} 目录   Tab 分组   ↑ ↓ 指标", MUTED))
    left = txt((label, BOLD))
    if left.cell_len + hint.cell_len + 4 + len(NAMES[item.name])*2 <= w:
        left.append("  " + NAMES[item.name], BASE)
    lines.append(pair(left, hint, w))
    view.hits.append((view.left+w-hint.cell_len, view.left+w-hint.cell_len+6, 3, 4, lambda _: p.catalog()))
    lines.append(txt((item.hint, MUTED)))
    lines.append(txt(("─" * w, LINE)))
    cols = w - AXIS
    bars = p.tape.bars
    count = (cols + 1) // 2 if bars else cols
    ends = indices(max(0, p.cursor - (count - 1) * p.zoom), p.cursor, count)
    xs = [i for i in ends for _ in range(2)][-cols:] if bars else ends
    height = view.rows - 10
    top = max(4, height // 2)
    if bars:
        bar = bars[p.cursor]
        info = txt()
        for key, n in zip("开高低收", (bar.open,bar.high,bar.low,bar.close)):
            info.append(key, MUTED).append(" " + price(n, view.units) + " ", WHITE)
        lines.append(info)
        # Leave a cell between candles. Zoom buckets include every high and low.
        buckets = []
        start = xs[0]
        for x, end in enumerate(xs):
            if x + 1 < cols and end == xs[x+1]:
                buckets.append(None)
                continue
            part = bars[start:end+1]
            buckets.append(replace(part[-1], open=part[0].open, high=max(b.high for b in part),
                                   low=min(b.low for b in part)))
            start = end + 1
        lines += candles(buckets, top, view.units)
    else:
        lines.append(txt(("旧回放仅保存收盘价", MUTED)))
        lines += chart([p.tape.frames[i].close for i in xs], top, prices=True, scale_by=view.units)
    lines.append(view.scale(xs, True))
    lines.append(txt(("─" * w, LINE)))
    colors = (WHITE, "#6eb8ef", GOLD)
    readings = txt()
    digits = 2 if view.stock and item.digits == 5 else item.digits
    for label, values, color in zip(item.labels.split(), series, colors):
        n = values[p.cursor]
        value = compact(n, digits) if isfinite(n) else "预热"
        readings.append(f"{label} {value}  ", color)
    lines.append(readings)
    ys = [[float(a[i]) if isfinite(a[i]) else None for i in xs] for a in series]
    # Draw the connecting segment in the gap between candle centers.
    if bars:
        for path in ys:
            for x in range(cols-2, 0, -2):
                if path[x-1] is not None and path[x+1] is not None:
                    path[x] = (path[x-1] + path[x+1]) / 2
                else:
                    path[x] = None
    ys += [None] * (3 - len(ys))
    lines += chart(ys[0], height - top, secondary=ys[1], third=ys[2], study_digits=digits)
    lines.append(txt(("绿涨 / 红跌   指标只读，不改变交易信号", MUTED)))
    if view.stock:
        lines.append(txt((f"{view.symbol}  {bar.time:%Y-%m-%d %H:%M} → {bar.end:%m-%d %H:%M}  北京", BASE)))
    else:
        lines.append(txt((f"{view.symbol}  {p.frame.time:%Y-%m-%d %H:%M}  {view.zone}", BASE)))
    for start_y, rows in ((7, top), (10 + top, height-top)):
        view.hits.append((view.left, view.left+cols, start_y, start_y+rows,
                          lambda x: p.seek(xs[x])))
    return lines


def stats_page(view):
    p, f, w = view.p, view.f, view.w
    frames = view.frames[:p.cursor+1]
    outcomes = [fill.profit for j in p.tape.events[:p.event_count]
                for fill in frames[j].fills if fill.closing]
    wins = [v for v in outcomes if v > 0]
    losses = [v for v in outcomes if v < 0]
    n = len(outcomes)
    def avg(values):
        return f"{sum(values)/len(values):+,.2f}" if values else "—"
    drawdown = min(x.drawdown for x in frames)
    pct = min(x.drawdown/(START+x.pnl-x.drawdown) for x in frames)
    exposure = sum(x.position != 0 for x in frames) / len(frames)
    stats = [
        ("当前权益", f"{START+f.pnl:,.2f}"),
        ("累计盈亏", f"{f.pnl:+,.2f}"),
        ("累计收益率", f"{f.pnl/START:+.3%}"),
        ("最大回撤", f"{drawdown:,.2f}"),
        ("最大回撤率", f"{pct:.3%}"),
        ("持仓 K 线占比", f"{exposure:.1%}"),
        ("平仓次数", f"{n}"),
        ("盈利 / 亏损 / 持平", f"{len(wins)} / {len(losses)} / {n-len(wins)-len(losses)}"),
        ("胜率", f"{len(wins)/n:.1%}" if n else "—"),
        ("总盈利 / 总亏损绝对值", f"{sum(wins)/-sum(losses):.2f}" if losses else "—"),
        ("平均每笔平仓盈亏", avg(outcomes)), ("平均盈利", avg(wins)), ("平均亏损", avg(losses)),
        ("最大单笔盈利", f"{max(wins):+,}" if wins else "—"),
        ("最大单笔亏损", f"{min(losses):+,}" if losses else "—"),
    ]
    lines = [pair(txt(("截至当前 K 线", BOLD)), txt((view.cash, BASE)), w), txt(("─"*w, LINE))]
    for label, value in stats:
        lines.append(pair(txt((label, MUTED)), txt((value, WHITE)), w))
    lines.append(txt(("胜率按已平仓交易统计。按 End 看全程。", MUTED)))
    return lines
