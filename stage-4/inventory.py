"""Incremental indexes for version membership and open exposures.

Each advisory gets a stable bit in publication order. A deployment partitions
its open bits by opening day, so replacing a scan preserves exactly the bits
that stayed open, even on a move between disjoint affected intervals.
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from copy import copy
from functools import lru_cache
from itertools import accumulate
from operator import or_

from timeline import Acceptances, Timeline
from versions import LOW, HIGH, code, package


def indices(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


def bounds(eco, interval):
    lo, hi = interval["introduced"], interval["fixed"]
    return code(eco, lo) if lo else LOW, code(eco, hi) if hi else HIGH


def intervals(advisory):
    eco = advisory["ecosystem"]
    spans = sorted(bounds(eco, r) for r in advisory["ranges"])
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


class Rates:
    """A severity snapshot, shared by all deployments at the end of a day."""

    def __init__(self, prev=None):
        self.terms = prev.terms.copy() if prev else []
        self.by_term = prev.by_term.copy() if prev else defaultdict(int)
        self.bits = prev.bits.copy() if prev else [0] * 7

    def set(self, i, severity):
        bit = 1 << i
        term = grace(severity)
        if i < len(self.terms):
            self.by_term[self.terms[i]] &= ~bit
            self.terms[i] = term
        else:
            self.terms.append(term)
        self.by_term[term] |= bit
        for digit, mask in enumerate(self.bits):
            self.bits[digit] = mask | bit if severity & (1 << digit) else mask & ~bit

    def weight_sum(self, mask, flags):
        if not mask:
            return 0
        flagged = mask & flags
        return sum(((bits & mask).bit_count() + 9 * (bits & flagged).bit_count()) << digit
                   for digit, bits in enumerate(self.bits))


class Catalog:
    def __init__(self):
        self.versions = defaultdict(dict)  # package -> version -> affected bits
        self.releases = defaultdict(dict)  # same key -> original spelling
        self.requires = defaultdict(dict)
        self.related = set()
        self.yanked = defaultdict(set)
        self.by_eco = defaultdict(int)
        self.by_package = defaultdict(list)
        self.index = {}                    # advisory id -> bit position
        self.advisories = []
        self.spans = []
        self.rates = Rates()
        self.rates_history = [(0, self.rates)]
        self.exploited = 0
        self.flags = []
        self.edits = []  # (day, package, bit, prior ranges, new ranges)
        self.edits_by_pkg = defaultdict(list)

    def release(self, item):
        pkg = package(item)
        v = code(pkg[0], item["version"])
        self.releases[pkg][v] = item["version"]
        dependencies = self.requires[pkg][v] = tuple(
            ((pkg[0], req["package"]), *bounds(pkg[0], req["range"]))
            for req in item.get("requires", ())
        )
        for target, _, _ in dependencies:
            self.related.update((pkg, target))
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
        self.spans.append([])
        self.set_severity(i, item["published_day"])
        self.cover(i, item["published_day"], intervals(item))
        return 1 << i

    def revise(self, i, item, day):
        old = self.advisories[i]
        self.advisories[i] = item
        if item["severity"] != old["severity"]:
            self.set_severity(i, day)
        spans = [] if item["withdrawn_day"] is not None else intervals(item)
        if spans != self.spans[i]:
            self.cover(i, day, spans)
            return True
        return False

    def set_severity(self, i, day):
        if self.rates_history[-1][0] != day:
            self.rates = Rates(self.rates)
            self.rates_history.append((day, self.rates))
        self.rates.set(i, self.advisories[i]["severity"])

    def cover(self, i, day, spans):
        pkg = package(self.advisories[i])
        bit = 1 << i
        self.edits_by_pkg[pkg].append(len(self.edits))
        self.edits.append((day, pkg, bit, self.spans[i], spans))
        self.spans[i] = spans
        versions = self.versions[pkg]
        for v, mask in versions.items():
            versions[v] = mask | bit if inside(v, spans) else mask & ~bit

    def cut(self, day):
        return bisect_left(self.edits, (day + 1,))

    def rewind(self, cut, runs, mask):
        if cut < len(self.edits):
            for pkg, version in runs.items():
                for n in reversed(self.edits_by_pkg[pkg]):
                    if n < cut:
                        break
                    _, _, bit, old, _ = self.edits[n]
                    mask = mask | bit if inside(version, old) else mask & ~bit
        return mask

    def advance(self, start, stop, runs, mask):
        continuous = mask
        for n in range(start, stop):
            _, pkg, bit, _, spans = self.edits[n]
            version = runs.get(pkg)
            if version is not None:
                if inside(version, spans):
                    mask |= bit
                else:
                    mask &= ~bit
                    continuous &= ~bit
        return mask, continuous

    def flag(self, i, day):
        self.exploited |= 1 << i
        self.flags.append((day, self.advisories[i]["exploited_day"], 1 << i))

    def risk_at(self, day, known):
        pos = bisect_left(self.rates_history, (day + 1,))
        flags = self.exploited
        if self.flags and day < self.flags[-1][0]:
            flags = sum(bit for reported, since, bit in self.flags
                        if reported <= known and since <= day)
        return self.rates_history[pos - 1][1], flags

    def weight_sum(self, mask):
        return self.rates.weight_sum(mask, self.exploited)

    def weight(self, i):
        a = self.advisories[i]
        return a["severity"] * (10 if a["exploited_day"] is not None else 1)


@lru_cache(maxsize=32768)
def spelling(eco, name, version):
    # A scan's spelling may differ from the release and from other scans.
    return (eco, name), version


class Deployment:
    def __init__(self, config):
        self.record = dict(config, packages=[], last_scan_day=None)
        self.runs = {}
        self.attempts = {}
        self.pending = {}
        self.proposed = self.confirmed = 0
        self.spelling = {}
        self.roots = None
        self.timeline = Timeline()
        self.settings = [(0, config["criticality"], config["windows"])]
        self.acceptances = Acceptances()
        self.freezes = []
        self.mask = 0
        self.opened = {}
        self._ordered = {}
        self.profile = None

    def change(self, day, record):
        self.record = record
        if self.settings[-1][0] == day:
            self.settings.pop()
        self.settings.append((day, record["criticality"], record["windows"]))

    def at(self, day, known, *, packages=False):
        if (day >= self.timeline.days[-1] and day >= self.settings[-1][0]
                and known >= self.timeline.corrected):
            return self
        end, groups = self.timeline.read(day, known, packages=packages)
        pos = bisect_left(self.settings, (day + 1,))
        _, criticality, windows = self.settings[pos - 1]
        view = copy(self)
        view.record = dict(self.record, criticality=criticality, windows=windows,
                           last_scan_day=end.last_scan)
        view.spelling = end.spelling
        if packages:
            view.record["packages"] = [dict(ecosystem=eco, package=name, version=v)
                                       for (eco, name), v in end.spelling.items()]
        view.mask = end.mask
        view.opened = groups
        view._ordered = {}
        view.roots = view.profile = None
        return view

    def via(self, catalog, pkg):
        if self.roots is None:
            edges = {}
            incoming = set()
            for p, version in self.spelling.items():
                reqs = catalog.requires[p][code(p[0], version)]
                edges[p] = [q for q, _, _ in reqs if q in self.spelling]
                incoming.update(edges[p])
            paths = {p: [] for p in edges}
            for root in sorted(edges.keys() - incoming):
                visited = set()
                stack = [root]
                while stack:
                    p = stack.pop()
                    if p not in visited:
                        paths[p].append(root[1])
                        visited.add(p)
                        stack.extend(edges[p])
            self.roots = paths
        return self.roots[pkg]

    def replace_mask(self, day, mask):
        if self.mask == mask:
            return
        if self.mask & ~mask:
            self.opened = {d: old & mask for d, old in self.opened.items() if old & mask}
        new = mask & ~self.mask
        if new:
            self.opened[day] = self.opened.get(day, 0) | new
        self.mask = mask
        self._ordered.clear()
        self.profile = None

    def coverage(self, day, bit, affected):
        mask = self.mask | bit if affected else self.mask & ~bit
        if self.mask != mask:
            self.timeline.edit(day, day).observe(mask)
            self.replace_mask(day, mask)

    def propose(self, day, pkg, version):
        self.proposed += 1
        self.attempts[pkg] = self.attempts.get(pkg, 0) + 1
        self.pending[pkg] = (day, version)

    def observe_results(self, day, runs):
        # Count at most one confirmation per installation change. An
        # unobserved retry supersedes the previous destination.
        for pkg in list(self.pending):
            if runs.get(pkg) == self.runs[pkg]:
                continue
            issued, version = self.pending.pop(pkg)
            del self.attempts[pkg]
            if day >= issued and runs.get(pkg) == code(pkg[0], version):
                self.confirmed += 1

    def scan(self, catalog, record, day=None, known=None, reported=None):
        day = record["last_scan_day"] if day is None else day
        known = day if known is None else known
        packages = record["packages"] if reported is None else sorted(reported, key=package)
        names = dict(spelling(p["ecosystem"], p["package"], p["version"]) for p in packages)
        runs = {pkg: code(pkg[0], v) for pkg, v in names.items()}
        mask = 0
        for pkg, v in runs.items():
            mask |= catalog.versions[pkg][v]

        self.record = record
        if day == known:
            self.timeline.edit(day, known).scan(names, mask, len(catalog.edits))
            self.replace_mask(day, mask)
        else:
            end, self.opened = self.timeline.correct(catalog, day, known, names, runs, mask)
            self.mask = end.mask
            self._ordered.clear()
            self.profile = None
        if day == record["last_scan_day"]:
            if self.pending:
                self.observe_results(day, runs)
            self.spelling, self.runs = names, runs
            self.roots = None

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

    def past_due(self, rates, day):
        # Opening dates are ordered. Binary search one prefix per grace period.
        if self.profile is None:
            self.profile = (list(self.opened), list(accumulate(self.opened.values(), or_, initial=0)))
        days, prefixes = self.profile
        late = 0
        for term, mask in rates.by_term.items():
            late |= mask & prefixes[bisect_left(days, day - term)]
        return late

    def adjustments(self, rates, day, horizon):
        """Changes to full-price days, assuming no new events in the forecast.

        A waiver covers a prefix. A payable late penalty covers a suffix.
        A waiver may also apply to a currently closed advisory on a target.
        """
        late = waived = 0
        for offset in range(horizon):
            accepted = self.acceptances.mask(day + offset)
            if waived & ~accepted:
                yield -offset, waived & ~accepted
            waived = accepted
            current = self.past_due(rates, day + offset) & ~accepted
            if current & ~late:
                yield 4 * (horizon - offset), current & ~late
            late = current
        if waived:
            yield -horizon, waived

    def totals(self, rates, day, flags):
        active = self.mask & ~self.acceptances.mask(day)
        late = self.past_due(rates, day) & active
        risk = self.record["criticality"] * (rates.weight_sum(active, flags)
                                              + 4 * rates.weight_sum(late, flags))
        return self.mask.bit_count(), late.bit_count(), (self.mask & flags).bit_count(), risk

    def exposure(self, catalog, i, opened, day, rates, flags):
        ad = catalog.advisories[i]
        fix = opened + rates.terms[i]
        until = self.acceptances.until(i, day)
        return {"deployment_id": self.record["deployment_id"], "advisory_id": ad["advisory_id"],
                "ecosystem": ad["ecosystem"], "package": ad["package"],
                "version": self.spelling[package(ad)], "via": self.via(catalog, package(ad)),
                "opened_day": opened, "fix_by": fix, "accepted_until": until,
                "exploited": bool(flags & (1 << i)), "overdue": until is None and day > fix}
