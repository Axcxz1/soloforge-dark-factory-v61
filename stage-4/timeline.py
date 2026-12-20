"""Compact histories indexed by both the event day and the observation day.

Only a scan can arrive behind the clock. Inserting one changes the installed
packages up to the next scan, but a changed opening can last much longer.
Frames therefore store which exposures opened on that day, not absolute
deadlines. A backwards pass recovers even the long-lived opening dates.
"""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import accumulate
from operator import xor


@dataclass(slots=True)
class Frame:
    day: int
    known: int
    last_scan: int | None
    spelling: dict
    mask: int
    opened: int = 0
    first: int | None = None
    survived: int = 0

    def observe(self, mask):
        # Preserve an opening iff coverage never stopped, even briefly.
        self.opened = mask & (self.opened | ~self.mask)
        self.mask = mask
        if self.first is not None:
            self.survived &= mask

    def scan(self, spelling, mask, cut):
        self.last_scan = self.day
        self.spelling = spelling
        if self.first is None:
            # Number of catalog changes preceding the day's first scan.
            self.first = cut
            self.survived = mask
        self.observe(mask)


class Timeline:
    def __init__(self):
        self.days = [0]
        self.frames = {0: [Frame(0, 0, None, {}, 0)]}
        self.corrected = 0

    def edit(self, day, known):
        """Copy only when a previously observable end of day would change."""
        bucket = self.frames.get(day)
        if bucket is None:
            pos = bisect_right(self.days, day)
            prev = self.frames[self.days[pos - 1]][-1]
            frame = Frame(day, known, prev.last_scan, prev.spelling, prev.mask)
            self.days.insert(pos, day)
            self.frames[day] = [frame]
        else:
            frame = bucket[-1]
            if frame.known < known:
                frame = replace(frame, known=known)
                bucket.append(frame)
        return frame

    def frames_at(self, day, known):
        for pos in range(bisect_right(self.days, day) - 1, -1, -1):
            bucket = self.frames[self.days[pos]]
            if bucket[-1].known <= known:
                yield bucket[-1]
            else:
                for frame in reversed(bucket):
                    if frame.known <= known:
                        yield frame
                        break

    def read(self, day, known, *, packages=False):
        frames = self.frames_at(day, known)
        end = next(frames)
        if packages or not end.mask:
            return end, {}
        pending = end.mask
        frame = end
        groups = []
        while pending:
            bits = pending & frame.opened
            if bits:
                groups.append((frame.day, bits))
                pending ^= bits
            if pending:
                frame = next(frames)
        return end, dict(reversed(groups))

    def correct(self, catalog, day, known, spelling, runs, mask):
        """Insert after all earlier reports of that day. Repair at most 14 days.

        Start with coverage under today's rules. Undo later range edits
        for these versions, then apply them forwards until the first later
        scan. Its end state is fixed, but its continuity must be recomputed.
        """
        self.corrected = known
        cut = catalog.cut(day)
        mask = catalog.rewind(cut, runs, mask)
        self.edit(day, known).scan(spelling, mask, cut)
        for date in range(day + 1, known + 1):
            end = catalog.cut(date)
            if date not in self.frames and cut == end:
                continue
            frame = self.edit(date, known)
            stop = frame.first if frame.first is not None else end
            mask, continuous = catalog.advance(cut, stop, runs, mask)
            if frame.first is not None:
                frame.opened = frame.mask & ~(continuous & frame.survived)
                break
            frame.last_scan = day
            frame.spelling = spelling
            frame.mask = mask
            frame.opened = mask & ~continuous
            cut = end
        return self.read(known, known)


class Acceptances:
    """Per-pair record highs for display, interval toggles for aggregation."""

    def __init__(self):
        self.history = defaultdict(list)
        self.events = {}
        self.index = None

    def add(self, i, day, until):
        seq = self.history[i]
        if seq and seq[-1][1] >= until:
            return
        start = max(day, seq[-1][1] + 1) if seq else day
        if seq and seq[-1][0] == day:
            seq.pop()
        seq.append((day, until))
        for boundary in (start, until + 1):
            mask = self.events.get(boundary, 0) ^ (1 << i)
            if mask:
                self.events[boundary] = mask
            else:
                self.events.pop(boundary, None)
        self.index = None

    def until(self, i, day):
        seq = self.history.get(i, ())
        pos = bisect_right(seq, (day + 1,))
        if pos and seq[pos - 1][1] >= day:
            return seq[pos - 1][1]
        return None

    def mask(self, day):
        if not self.events:
            return 0
        if self.index is None:
            days = sorted(self.events)
            self.index = days, list(accumulate((self.events[d] for d in days), xor, initial=0))
        days, masks = self.index
        return masks[bisect_right(days, day)]
