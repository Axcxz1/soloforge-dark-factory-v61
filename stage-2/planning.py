"""Score shared slots using known risk today and estimated risk of waiting."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import accumulate

from inventory import indices


class Targets:
    """A package's legal destinations, ordered by normalized version."""

    def __init__(self, catalog, pkg):
        self.catalog = catalog
        # Of targets with the same coverage the newest is reachable by
        # everyone who can use any of them, including users of yanked builds.
        newest = {}
        for v, mask in catalog.versions[pkg].items():
            if v not in catalog.yanked[pkg] and (mask not in newest or v > newest[mask]):
                newest[mask] = v
        self.codes = sorted(newest.values())
        self.masks = [catalog.versions[pkg][v] for v in self.codes]
        self.spelling = [catalog.releases[pkg][v] for v in self.codes]
        self.common = [-1] * (len(self.codes) + 1)
        for j in reversed(range(len(self.codes))):
            self.common[j] = self.common[j + 1] & self.masks[j]

        # Charge all advisory ranges once, including exposures opened by
        # the move. Extra days overdue depend on the current installation.
        self.intervals = {}
        self.weights = {}
        changes = [0] * (len(self.codes) + 1)
        potential = [0] * len(changes)
        self.uplift = {}
        for i in catalog.by_package[pkg]:
            self.weights[i] = weight = 1000 * catalog.weight(i)
            ad = catalog.advisories[i]
            # Today's flag is known. For later days, price one possible
            # transition to 10x weight using the published per-mille prior.
            future = 0 if ad["exploited_day"] is not None else 9 * ad["severity"] * ad["likelihood"]
            self.uplift[i] = future
            self.intervals[i] = spans = []
            for start, stop in catalog.spans[i]:
                lo, hi = bisect_left(self.codes, start), bisect_left(self.codes, stop)
                if lo < hi:
                    spans.append((lo, hi))
                    changes[lo] += weight
                    changes[hi] -= weight
                    potential[lo] += future
                    potential[hi] -= future
        self.cost = list(accumulate(changes))
        self.potential = list(accumulate(potential))
        self.cache = {}

    def choices(self, current, before):
        first = bisect_right(self.codes, current)
        if before & ~self.common[first]:
            return first, before

    def best(self, pair, horizon, late):
        first, before = pair
        penalties = tuple((days, mask & before) for days, mask in late if mask & before)
        key = first, before, horizon, penalties
        if key not in self.cache:
            self.cache[key] = self._choose(*key)
        return self.cache[key]

    def _choose(self, first, before, horizon, penalties):
        # No newly opened exposure can be overdue in a seven-day horizon.
        future = horizon - 1
        now = self.catalog.weight_sum(before) * 1000 * horizon
        if future:
            now += sum(self.uplift[i] for i in indices(before)) * future
        extra = [0] * (len(self.masks) + 1)
        for days, mask in penalties:
            for i in indices(mask):
                penalty = 4 * (days * self.weights[i] + min(days, future) * self.uplift[i])
                now += penalty
                for lo, hi in self.intervals[i]:
                    extra[lo] += penalty
                    extra[hi] -= penalty
        correction = sum(extra[:first])
        best = None
        for j in range(first, len(self.masks)):
            correction += extra[j]
            if before & ~self.masks[j]:
                gain = now - self.cost[j] * horizon - self.potential[j] * future - correction
                if best is None or gain >= best[0]:
                    best = gain, self.spelling[j]
        return best


def candidates(fleet, day, slots):
    markets = {}
    eligible = defaultdict(list)
    plain = 0
    shared = set()
    catalog = fleet.catalog
    for name, dep in fleet.deployments.items():
        if not dep.mask or not dep.available(day):
            continue
        for pkg, current in dep.runs.items():
            before = catalog.versions[pkg][current]
            if not before:
                continue
            if pkg not in markets:
                markets[pkg] = Targets(catalog, pkg)
            pair = markets[pkg].choices(current, before)
            if pair:
                eligible[name].append((pkg, pair))
                if pkg[0] == "plain":
                    plain += 1
                else:
                    shared.add(pkg)

    # Estimate queue delay in units of slots. One shared slot per package
    # is optimistic when the available releases have conflicting coverage.
    wait = min(7, (plain + len(shared) + 2 * slots - 1) // (2 * slots))
    for name, packages in eligible.items():
        dep = fleet.deployments[name]
        gap = next((n for n in range(1, 7) if dep.available(day + n)), 7)
        horizon = max(wait, gap)
        late = dep.late_days(catalog, day, horizon)
        for pkg, pair in packages:
            gain, version = markets[pkg].best(pair, horizon, late)
            yield gain * dep.record["criticality"], name, pkg, version


def plan(fleet, day, slots):
    if not slots:
        return []
    groups = defaultdict(list)
    for gain, name, pkg, version in candidates(fleet, day, slots):
        owner = name if pkg[0] == "plain" else ""
        groups[pkg, version, owner].append((gain, name))

    # If we cannot fill the budget, every closable pair is mandatory.
    # Otherwise omit harmful extras and keep one representative for each
    # nonpositive group that might be necessary to reach the slot count.
    ranked = []
    for (pkg, version, _), members in groups.items():
        if len(groups) >= slots:
            members = [m for m in members if m[0] > 0] or [max(members)]
        score = sum(gain for gain, _ in members)
        names = sorted(name for _, name in members)
        ranked.append((-score, names, pkg, version))
    ranked.sort()
    return [{"deployment_id": name, "ecosystem": pkg[0], "package": pkg[1], "version": version}
            for _, names, pkg, version in ranked[:slots] for name in names]
