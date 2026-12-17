"""Navigation state is separate from the immutable backtest."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from functools import cached_property
from .indicators import Studies
from .stocks import is_stock

from .tape import Tape

SPEEDS = (1, 2, 4, 8, 16, 32, 64, 128, 256)
FEES = (0, 0.25, 0.5, 1, 2, 5)


@dataclass
class Player:
    tape: Tape
    cursor: int = 0
    playing: bool = True
    page: int = 1
    speed_index: int = 2
    fee_index: int = 3
    zoom: int = 1
    selected: int = 0
    catalog_original: int | None = None
    goto: str | None = None
    jump_error: str = ""

    @cached_property
    def studies(self):
        return Studies(self.tape)

    def study_step(self, step, group=False):
        menu = self.studies.menu
        current = menu[self.selected].group
        self.selected = (self.selected + step) % len(menu)
        if group:
            while menu[self.selected].group == current:
                self.selected = (self.selected + step) % len(menu)
            while self.selected and menu[self.selected - 1].group == menu[self.selected].group:
                self.selected -= 1

    def catalog(self, cancel=False):
        self.playing = False
        if self.catalog_original is None:
            self.catalog_original = self.selected
        else:
            if cancel:
                self.selected = self.catalog_original
            self.catalog_original = None

    def goto_key(self, key, char):
        from datetime import datetime
        self.jump_error = ""
        if key == "escape":
            self.goto = None
        elif key == "backspace":
            self.goto = self.goto[:-1]
        elif key == "enter":
            try:
                if len(self.goto) not in (8, 12):
                    raise ValueError
                fmt = "%Y%m%d" if len(self.goto) == 8 else "%Y%m%d%H%M"
                target = datetime.strptime(self.goto, fmt).replace(tzinfo=self.frame.time.tzinfo)
                if is_stock(self.tape.market):
                    i = bisect_left(self.tape.bars, target, key=lambda b: b.end)
                else:
                    i = bisect_left(self.tape.frames, target, key=lambda f: f.time)
                if i > self.last or target.date() < self.tape.frames[0].time.date():
                    raise ValueError
                self.seek(i)
                self.goto = None
            except ValueError:
                self.jump_error = "超出范围或格式错误"
        elif char.isascii() and char.isdigit() and len(self.goto) < 12:
            self.goto += char

    @property
    def last(self):
        return len(self.tape.frames) - 1

    @property
    def frame(self):
        return self.tape.frames[self.cursor]

    @property
    def speed(self):
        return SPEEDS[self.speed_index]

    @property
    def fee(self):
        return FEES[self.fee_index]

    @property
    def event_count(self):
        return bisect_right(self.tape.events, self.cursor)

    def seek(self, index):
        self.playing = False
        self.cursor = max(0, min(index, self.last))

    def jump(self, direction):
        events = self.tape.events
        if direction < 0:
            i = bisect_left(events, self.cursor) - 1
            self.seek(events[i] if i >= 0 else 0)
        else:
            i = self.event_count
            self.seek(events[i] if i < len(events) else self.last)

    def show(self, page):
        self.catalog_original = None
        self.page = page
        self.playing = False
        if page == 2 and self.event_count:
            self.seek(self.tape.events[self.event_count - 1])

    def toggle(self):
        if self.playing:
            self.playing = False
        else:
            if self.cursor == self.last:
                self.cursor = 0
            if self.page not in (6, 7):
                self.page = 1
            self.playing = True

    def tick(self, steps):
        if self.playing:
            self.cursor = min(self.cursor + steps, self.last)
            if self.cursor == self.last:
                self.playing = False

    def speed_up(self, direction):
        self.speed_index = max(0, min(self.speed_index + direction, len(SPEEDS) - 1))

    def change_fee(self, direction):
        self.show(3)
        self.fee_index = (self.fee_index + direction) % len(FEES)
