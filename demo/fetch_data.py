"""拉取 A股日线 (前复权) 存 CSV。数据源: 东方财富 push2his 公开接口, 免凭证。
运行: python3 fetch_data.py  (在 demo/ 目录下, 输出到 data/)
"""
import csv
import json
import os
import time
import urllib.request
from datetime import date

STOCKS = [  # (代码, 名称, 东财 secid: 1=沪市 0=深市)
    ("600519", "贵州茅台", "1.600519"),
    ("000001", "平安银行", "0.000001"),
    ("300750", "宁德时代", "0.300750"),
    ("601318", "中国平安", "1.601318"),
    ("000858", "五粮液", "0.000858"),
]
BEG, END = "20221216", "20261216"  # 近 3 年 (含未来日期上限, 接口只回已有数据)


def fetch(secid: str) -> list[list[str]]:
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get"
           f"?secid={secid}&fields1=f1,f2,f3,f4,f5,f6"
           "&fields2=f51,f52,f53,f54,f55,f56"
           f"&klt=101&fqt=1&beg={BEG}&end={END}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(5):  # 接口偶尔断连, 退避重试
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            break
        except Exception:
            if attempt == 4:
                raise
            time.sleep(2 * (attempt + 1))
    klines = payload["data"]["klines"]  # "日期,开,收,高,低,成交量"
    rows = []
    for line in klines:
        d, o, c, h, l, v = line.split(",")
        rows.append([d, o, h, l, c, v])
    return rows


if __name__ == "__main__":
    os.makedirs("data", exist_ok=True)
    for code, name, secid in STOCKS:
        rows = fetch(secid)
        path = f"data/{code}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["date", "open", "high", "low", "close", "volume"])
            w.writerows(rows)
        print(f"{code} {name}: {len(rows)} 行  {rows[0][0]} ~ {rows[-1][0]} -> {path}")
        time.sleep(1.5)
    print(f"来源: 东方财富 push2his 公开接口, 前复权日线, 拉取日期 {date.today()}")
