"""Incremental indexes for version membership and open exposures.

Each advisory gets a stable bit in publication order. A deployment partitions
its open bits by opening day, so replacing a scan preserves exactly the bits
that stayed open, even on a move between disjoint affected intervals.
"""

from bisect import bisect_left
from collections import defaultdict
from itertools import accumulate

from validation import number


def indices(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


def intervals(advisory):
    spans = sorted((number(r["introduced"]) if r["introduced"] else 0,
                    number(r["fixed"]) if r["fixed"] else 10**27)
                   for r in advisory["ranges"])
    merged = []
    for start, stop in spans:
        if start == stop:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(stop, merged[-1][1]))
        else:
            merged.append((start, stop))
    return merged


def inside(v, spans):
    for start, stop in spans:
        if v < stop:
            return start <= v
    return False


def grace(severity):
    return 7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180


class Catalog:
    def __init__(self):
        self.versions = defaultdict(dict)  # package -> version -> affected bits
        self.by_package = defaultdict(list)
        self.index = {}                    # advisory id -> bit position
        self.advisories = []
        self.spans = []
        self.terms = []
        self.by_term = defaultdict(int)

    def release(self, item):
        pkg, v = item["package"], item["version"]
        code = number(v)
        mask = 0
        for i in self.by_package[pkg]:
            if inside(code, self.spans[i]):
                mask |= 1 << i
        self.versions[pkg][v] = mask

    def publish(self, item):
        i = len(self.advisories)
        pkg = item["package"]
        self.index[item["advisory_id"]] = i
        self.by_package[pkg].append(i)
        self.advisories.append(item)
        spans = intervals(item)
        self.spans.append(spans)
        term = grace(item["severity"])
        self.terms.append(term)
        self.by_term[term] |= 1 << i
        versions = self.versions[pkg]
        for v in versions:
            if inside(number(v), spans):
                versions[v] |= 1 << i
        return 1 << i

    def weight(self, i):
        a = self.advisories[i]
        return a["severity"] * (10 if a["exploited_day"] is not None else 1)


class Deployment:
    def __init__(self, config):
        self.record = dict(config, packages=[], last_scan_day=None)
        self.runs = {}
        self.mask = 0
        self.opened = {}
        self._ordered = None
        self.profile = None

    def add(self, day, bits):
        if bits:
            self.opened[day] = self.opened.get(day, 0) | bits
            self.mask |= bits
            self._ordered = self.profile = None

    def scan(self, catalog, record):
        self.record = record
        self.runs = {p["package"]: p["version"] for p in record["packages"]}
        mask = 0
        for pkg, v in self.runs.items():
            mask |= catalog.versions[pkg][v]
        if mask != self.mask:
            if self.mask & ~mask:
                self.opened = {day: old & mask for day, old in self.opened.items() if old & mask}
                self.mask &= mask
                self._ordered = self.profile = None
            self.add(record["last_scan_day"], mask & ~self.mask)

    def entries(self):
        for day, group in self.opened.items():
            for i in indices(group):
                yield i, day

    def ordered(self, catalog):
        if self._ordered is None:
            self._ordered = sorted((catalog.advisories[i]["advisory_id"], i, day)
                                   for i, day in self.entries())
        return self._ordered

    def late_days(self, catalog, day, horizon):
        """Group exposures by how many days they are late on [day, day+horizon)."""
        groups = [0] * (horizon + 1)
        for opened, group in self.opened.items():
            for term, mask in catalog.by_term.items():
                late = day + horizon - (opened + term + 1)
                if late > 0:
                    groups[min(horizon, late)] |= group & mask
        return [(n, bits) for n, bits in enumerate(groups) if bits]

    def totals(self, catalog, day):
        # Cache the step function of risk against day. Only a membership
        # change or a new exploitation flag can invalidate this projection.
        if self.profile is None:
            exploited = 0
            due = []
            for i, opened in self.entries():
                exploited += catalog.advisories[i]["exploited_day"] is not None
                due.append((opened + catalog.terms[i], catalog.weight(i)))
            due.sort()
            self.profile = (exploited, [d for d, w in due],
                            list(accumulate((w for d, w in due), initial=0)))
        exploited, deadlines, weights = self.profile
        late = bisect_left(deadlines, day)
        risk = self.record["criticality"] * (weights[-1] + 4 * weights[late])
        return len(deadlines), late, exploited, risk

    def exposure(self, catalog, i, opened, day):
        ad = catalog.advisories[i]
        fix = opened + catalog.terms[i]
        return {"deployment_id": self.record["deployment_id"], "advisory_id": ad["advisory_id"],
                "package": ad["package"], "version": self.runs[ad["package"]],
                "opened_day": opened, "fix_by": fix,
                "exploited": ad["exploited_day"] is not None, "overdue": day > fix}
