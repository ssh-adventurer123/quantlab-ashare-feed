"""Keyboard and mouse editing for a local, inclusive date range."""
from datetime import date, timedelta

from .series import Span, limits, periods


class Timeline:
    def __init__(self, store):
        self.market = store.market
        self.root = store.root
        self.periods = periods(self.market, self.root)
        self.period = store.span.period
        self.fields = [v.replace("-", "") for v in store.span.dates(self.market, self.root)]
        self.focus = 0
        self.fresh = True

    def select(self, i):
        self.focus = i % 3
        self.fresh = True

    def interval(self, period):
        old = limits(self.market, self.period, self.root)
        self.period = period
        if limits(self.market, period, self.root) != old:
            self.preset(0)
        self.select(0)

    def preset(self, days):
        lo, hi = limits(self.market, self.period, self.root)
        if days:
            lo = max(lo, (date.fromisoformat(hi) - timedelta(days=days - 1)).isoformat())
        self.fields = [v.replace("-", "") for v in (lo, hi)]
        self.fresh = True

    def type_date(self, text):
        text = text.strip().replace("-", "").replace("/", "")
        if self.focus and text.isascii() and text.isdigit():
            i = self.focus - 1
            self.fields[i] = (("" if self.fresh else self.fields[i]) + text)[:8]
            self.fresh = False

    def span(self):
        try:
            a, b = [date.fromisoformat(v).isoformat() for v in self.fields]
        except ValueError:
            raise ValueError("日期应为 8 位数字，例如 20261215") from None
        lo, hi = limits(self.market, self.period, self.root)
        return Span(self.period, "" if a == lo else a, "" if b == hi else b).validate(self.market, self.root)

    def command(self, key, value):
        if key == "interval":
            self.interval(value)
        elif key == "preset":
            self.preset(value)
        elif key == "timefield":
            self.select(value)
        elif key in ("down", "tab", "up", "shift+tab"):
            self.select(self.focus + (1 if key in ("down", "tab") else -1))
        elif key in ("right", "left"):
            step = 1 if key == "right" else -1
            if not self.focus:
                i = self.periods.index(self.period)
                self.interval(self.periods[(i + step) % len(self.periods)])
            else:
                i = self.focus - 1
                lo, hi = limits(self.market, self.period, self.root)
                try:
                    d = date.fromisoformat(self.fields[i]) + timedelta(days=step)
                    self.fields[i] = min(hi, max(lo, d.isoformat())).replace("-", "")
                except (ValueError, OverflowError):
                    self.fields[i] = (lo, hi)[i].replace("-", "")
                self.fresh = True
        elif key in ("backspace", "delete", "ctrl+u") and self.focus:
            i = self.focus - 1
            self.fields[i] = self.fields[i][:-1] if key == "backspace" else ""
            self.fresh = False
        elif key == "x":
            self.preset(0)
        elif value:
            self.type_date(value)
