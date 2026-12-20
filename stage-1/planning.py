"""Choose the largest independent reductions in today's fleet risk."""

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
        self.cache = {}

    def best(self, version, overdue):
        rank = self.rank[version]
        before = self.masks[rank]
        late = before & overdue
        key = rank, late
        if key not in self.cache:
            self.cache[key] = self._choose(rank, before, late)
        return self.cache[key]

    def _choose(self, rank, before, late):
        # A surviving overdue exposure keeps its deadline. Newly opened
        # ones never start overdue. Charge only the excess 4x here.
        extra = [0] * (len(self.masks) + 1)
        for i in indices(late):
            penalty = 4 * self.weights[i]
            for lo, hi in self.intervals[i]:
                extra[lo] += penalty
                extra[hi] -= penalty
        correction = sum(extra[:rank + 1])
        now = self.cost[rank] + correction
        best = None
        for j in range(rank + 1, len(self.masks)):
            correction += extra[j]
            if before & ~self.masks[j]:
                gain = now - self.cost[j] - correction
                if best is None or gain > best[0]:
                    best = gain, self.versions[j]
                    if gain == now:
                        break
        return best


def plan(fleet, day, slots):
    if not slots:
        return []
    options = {}
    ranked = []
    catalog = fleet.catalog
    for name, dep in fleet.deployments.items():
        if not dep.mask or day % 7 not in dep.record["windows"]:
            continue
        late = dep.overdue_mask(catalog, day)
        for pkg, current in dep.runs.items():
            if not catalog.versions[pkg][current]:
                continue
            if pkg not in options:
                options[pkg] = Targets(catalog, pkg)
            choice = options[pkg].best(current, late)
            if choice is not None:
                gain, version = choice
                ranked.append((-gain * dep.record["criticality"], name, pkg, version))
    # Retain even zero and negative gains for mandatory slot filling.
    ranked.sort()
    return [{"deployment_id": name, "package": pkg, "version": version}
            for _, name, pkg, version in ranked[:slots]]
