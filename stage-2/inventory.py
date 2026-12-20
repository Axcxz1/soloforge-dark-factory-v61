"""Incremental indexes for version membership and open exposures.

Each advisory gets a stable bit in publication order. A deployment partitions
its open bits by opening day, so replacing a scan preserves exactly the bits
that stayed open, even on a move between disjoint affected intervals.
"""

from bisect import bisect_left
from collections import defaultdict
from itertools import accumulate
from operator import or_

from versions import LOW, HIGH, code, package


def indices(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


def intervals(advisory):
    eco = advisory["ecosystem"]
    spans = sorted((code(eco, r["introduced"]) if r["introduced"] else LOW,
                    code(eco, r["fixed"]) if r["fixed"] else HIGH)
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
        self.releases = defaultdict(dict)  # same key -> original spelling
        self.yanked = defaultdict(set)
        self.by_eco = defaultdict(int)
        self.by_package = defaultdict(list)
        self.index = {}                    # advisory id -> bit position
        self.advisories = []
        self.spans = []
        self.terms = []
        self.by_term = defaultdict(int)
        self.exploited = 0
        self.weight_bits = [0] * 10  # maximum pre-deadline weight is 1000

    def release(self, item):
        pkg = package(item)
        v = code(pkg[0], item["version"])
        self.releases[pkg][v] = item["version"]
        mask = 0
        for i in self.by_package[pkg]:
            if inside(v, self.spans[i]):
                mask |= 1 << i
        self.versions[pkg][v] = mask

    def publish(self, item):
        i = len(self.advisories)
        pkg = package(item)
        self.by_eco[pkg[0]] |= 1 << i
        self.index[item["advisory_id"]] = i
        self.by_package[pkg].append(i)
        self.advisories.append(item)
        self._index_weight(i)
        spans = intervals(item)
        self.spans.append(spans)
        term = grace(item["severity"])
        self.terms.append(term)
        self.by_term[term] |= 1 << i
        versions = self.versions[pkg]
        for v in versions:
            if inside(v, spans):
                versions[v] |= 1 << i
        return 1 << i

    def flag(self, i):
        self.exploited |= 1 << i
        self._index_weight(i)

    def _index_weight(self, i):
        weight = self.weight(i)
        for digit, bits in enumerate(self.weight_bits):
            if weight & (1 << digit):
                self.weight_bits[digit] = bits | (1 << i)
            else:
                self.weight_bits[digit] = bits & ~(1 << i)

    def weight_sum(self, mask):
        return sum((bits & mask).bit_count() << digit
                   for digit, bits in enumerate(self.weight_bits))

    def weight(self, i):
        a = self.advisories[i]
        return a["severity"] * (10 if a["exploited_day"] is not None else 1)


class Deployment:
    def __init__(self, config):
        self.record = dict(config, packages=[], last_scan_day=None)
        self.runs = {}
        self.spelling = {}
        self.freezes = []
        self.mask = 0
        self.opened = {}
        self._ordered = {}
        self.profile = None

    def add(self, day, bits):
        if bits:
            self.opened[day] = self.opened.get(day, 0) | bits
            self.mask |= bits
            self._ordered.clear()
            self.profile = None

    def scan(self, catalog, record):
        self.record = record
        self.spelling = {package(p): p["version"] for p in record["packages"]}
        self.runs = {pkg: code(pkg[0], v) for pkg, v in self.spelling.items()}
        mask = 0
        for pkg, v in self.runs.items():
            mask |= catalog.versions[pkg][v]
        if mask != self.mask:
            if self.mask & ~mask:
                self.opened = {day: old & mask for day, old in self.opened.items() if old & mask}
                self.mask &= mask
                self._ordered.clear()
                self.profile = None
            self.add(record["last_scan_day"], mask & ~self.mask)

    def ordered(self, catalog, eco):
        if eco not in self._ordered:
            mask = self.mask if eco is None else self.mask & catalog.by_eco[eco]
            self._ordered[eco] = sorted(
                (catalog.advisories[i]["advisory_id"], i, day)
                for day, bits in self.opened.items() for i in indices(bits & mask)
            )
        return self._ordered[eco]

    def freeze(self, start, end):
        spans = self.freezes
        left = bisect_left(spans, (start,))
        if left and spans[left - 1][1] >= start - 1:
            left -= 1
            start = spans[left][0]
        right = bisect_left(spans, (end + 2,))
        if right > left:
            end = max(end, spans[right - 1][1])
        spans[left:right] = [(start, end)]

    def available(self, day):
        if day % 7 not in self.record["windows"]:
            return False
        n = bisect_left(self.freezes, (day + 1,))
        return not n or self.freezes[n - 1][1] < day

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
        # Opening days are inserted in clock order. Prefix unions let us
        # query all deadlines using one binary search per severity band.
        if self.profile is None:
            self.profile = (list(self.opened), list(accumulate(self.opened.values(), or_, initial=0)))
        days, prefixes = self.profile
        late = 0
        for term, mask in catalog.by_term.items():
            late |= mask & prefixes[bisect_left(days, day - term)]
        risk = self.record["criticality"] * (catalog.weight_sum(self.mask) + 4 * catalog.weight_sum(late))
        return self.mask.bit_count(), late.bit_count(), (self.mask & catalog.exploited).bit_count(), risk

    def exposure(self, catalog, i, opened, day):
        ad = catalog.advisories[i]
        fix = opened + catalog.terms[i]
        return {"deployment_id": self.record["deployment_id"], "advisory_id": ad["advisory_id"],
                "ecosystem": ad["ecosystem"], "package": ad["package"],
                "version": self.spelling[package(ad)],
                "opened_day": opened, "fix_by": fix,
                "exploited": ad["exploited_day"] is not None, "overdue": day > fix}
