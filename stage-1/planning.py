"""Rank net exposure loss avoided until another maintenance opportunity."""

from bisect import bisect_left
from itertools import accumulate

from inventory import indices
from validation import number


class Targets:
    """One row per distinct consecutive release profile for this package."""

    def __init__(self, catalog, pkg):
        self.rank = {}
        self.masks = []
        self.versions = []
        for v in sorted(catalog.versions[pkg], key=number):
            mask = catalog.versions[pkg][v]
            if not self.masks or mask != self.masks[-1]:
                self.masks.append(mask)
                self.versions.append(v)
            else:
                self.versions[-1] = v  # Equally affected, take the newest.
            self.rank[v] = len(self.masks) - 1

        # Difference arrays charge overlapping advisories independently.
        # Each advisory's own ranges have already been unioned.
        codes = list(map(number, self.versions))
        self.intervals = {}
        self.weights = {}
        changes = [0] * (len(codes) + 1)
        for i in catalog.by_package[pkg]:
            self.weights[i] = weight = catalog.weight(i)
            self.intervals[i] = spans = []
            for start, stop in catalog.spans[i]:
                lo, hi = bisect_left(codes, start), bisect_left(codes, stop)
                if lo < hi:
                    spans.append((lo, hi))
                    changes[lo] += weight
                    changes[hi] -= weight
        self.cost = list(accumulate(changes))
        # The intersection tells us exactly which current exposures
        # survive every subsequent release, including the current one.
        self.closable = [False] * len(self.masks)
        common = -1
        for j in range(len(self.masks) - 1, -1, -1):
            common &= self.masks[j]
            self.closable[j] = common != self.masks[j]
        self.cache = {}

    def best(self, rank, horizon, late):
        before = self.masks[rank]
        penalties = tuple((days, mask & before) for days, mask in late if mask & before)
        key = rank, horizon, penalties
        if key not in self.cache:
            self.cache[key] = self._choose(rank, before, horizon, penalties)
        return self.cache[key]

    def _choose(self, rank, before, horizon, penalties):
        # New exposures cannot be overdue within a seven-day horizon.
        # Surviving exposures pay the excess 4x for their late days only.
        extra = [0] * (len(self.masks) + 1)
        for days, mask in penalties:
            for i in indices(mask):
                penalty = 4 * days * self.weights[i]
                for lo, hi in self.intervals[i]:
                    extra[lo] += penalty
                    extra[hi] -= penalty
        correction = sum(extra[:rank + 1])
        now = self.cost[rank] * horizon + correction
        best = None
        for j in range(rank + 1, len(self.masks)):
            correction += extra[j]
            if before & ~self.masks[j]:
                gain = now - self.cost[j] * horizon - correction
                if best is None or gain >= best[0]:
                    best = gain, self.versions[j]
        return best


def plan(fleet, day, slots):
    if not slots:
        return []
    options = {}
    eligible = {}
    catalog = fleet.catalog
    count = 0
    for name, dep in fleet.deployments.items():
        if not dep.mask or day % 7 not in dep.record["windows"]:
            continue
        for pkg, current in dep.runs.items():
            if not catalog.versions[pkg][current]:
                continue
            if pkg not in options:
                options[pkg] = Targets(catalog, pkg)
            market = options[pkg]
            rank = market.rank[current]
            if market.closable[rank]:
                eligible.setdefault(name, []).append((pkg, rank))
                count += 1

    # If today's eligible work lasted and capacity stayed constant, a
    # midpoint in the queue would wait roughly half its drain time. Use
    # this as a floor so daily windows do not starve in a crowded fleet.
    wait = min(7, (count + 2 * slots - 1) // (2 * slots))
    ranked = []
    for name, packages in eligible.items():
        dep = fleet.deployments[name]
        windows = dep.record["windows"]
        gap = min((w - day - 1) % 7 + 1 for w in windows)
        horizon = max(gap, wait)
        late = dep.late_days(catalog, day, horizon)
        for pkg, rank in packages:
            gain, version = options[pkg].best(rank, horizon, late)
            ranked.append((-gain * dep.record["criticality"], name, pkg, version))
    # Retain even zero and negative gains for mandatory slot filling.
    ranked.sort()
    return [{"deployment_id": name, "package": pkg, "version": version}
            for _, name, pkg, version in ranked[:slots]]
