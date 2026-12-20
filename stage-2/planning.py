"""Price a joint patch and the additional relief of more specific targets."""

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
        for i in catalog.by_package[pkg]:
            self.weights[i] = weight = catalog.weight(i)
            self.intervals[i] = spans = []
            for start, stop in catalog.spans[i]:
                lo, hi = bisect_left(self.codes, start), bisect_left(self.codes, stop)
                if lo < hi:
                    spans.append((lo, hi))
                    changes[lo] += weight
                    changes[hi] -= weight
        self.cost = list(accumulate(changes))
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
        now = self.catalog.weight_sum(before) * horizon
        extra = [0] * (len(self.masks) + 1)
        for days, mask in penalties:
            for i in indices(mask):
                penalty = 4 * days * self.weights[i]
                now += penalty
                for lo, hi in self.intervals[i]:
                    extra[lo] += penalty
                    extra[hi] -= penalty
        correction = sum(extra[:first])
        best = None
        gains = [0] * len(self.masks)
        for j in range(first, len(self.masks)):
            correction += extra[j]
            if before & ~self.masks[j]:
                gain = now - self.cost[j] * horizon - correction
                gains[j] = gain
                if best is None or gain >= best[0]:
                    best = gain, j
        return best[0], best[1], gains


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
            market = markets[pkg]
            gain, j, gains = market.best(pair, horizon, late)
            scale = dep.record["criticality"]
            yield pkg, market, j, name, gain * scale, scale, gains


def offers(fleet, day, slots):
    """Each initial group is a distinct slot at individual optima."""
    groups = defaultdict(list)
    markets = {}
    for pkg, market, j, name, gain, scale, gains in candidates(fleet, day, slots):
        markets[pkg] = market
        owner = name if pkg[0] == "plain" else ""
        groups[pkg, j, owner].append((name, gain, scale, gains))

    # When capacity suffices, use individual optima. With spare slots all
    # closable installations must move, even when the net gain is negative.
    if len(groups) <= slots:
        for (pkg, j, _), members in groups.items():
            if len(groups) == slots:
                members = useful(members)
            yield 0, 0, [m[0] for m in members], pkg, markets[pkg].spelling[j]
        return

    shared = defaultdict(dict)
    for (pkg, j, _), members in groups.items():
        chosen = useful(members)
        if pkg[0] == "plain" or chosen[0][1] <= 0:
            name, gain, _, _ = chosen[0]
            yield -gain, 0, [name], pkg, markets[pkg].spelling[j]
        else:
            shared[pkg][j] = chosen

    for pkg, choices in shared.items():
        spelling = markets[pkg].spelling
        # Compare destinations somebody prefers. This guarantees the
        # winning slot keeps a member even if all refinements are funded.
        rows = [row for group in choices.values() for row in group]
        total, winner = max((sum(scale * max(0, gains[j]) for _, _, scale, gains in rows), j)
                            for j in choices)
        names = sorted(name for name, _, _, gains in rows if gains[winner] > 0)
        yield -total, 0, names, pkg, spelling[winner]
        for j, group in choices.items():
            if j == winner:
                continue
            # An extra slot can serve unreached installations and improve
            # covered ones. Count only the value beyond the joint move.
            gain = sum(best - scale * max(0, gains[winner]) for _, best, scale, gains in group)
            yield -gain, 1, sorted(m[0] for m in group), pkg, spelling[j]


def useful(members):
    return [m for m in members if m[1] > 0] or [max(members, key=lambda m: (m[1], m[0]))]


def plan(fleet, day, slots):
    if not slots:
        return []
    # A joint offer dominates every refinement of that package. Sort
    # joint offers first on ties, then overwrite just the refined rows.
    chosen = {}
    for _, _, names, pkg, version in sorted(offers(fleet, day, slots))[:slots]:
        for name in names:
            chosen[name, pkg] = version
    return [{"deployment_id": name, "ecosystem": pkg[0], "package": pkg[1], "version": version}
            for (name, pkg), version in chosen.items()]
