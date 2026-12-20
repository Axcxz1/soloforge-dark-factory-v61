"""Price moves by exposure loss avoided through the next likely patch window."""

from bisect import bisect_left
from collections import defaultdict
from fractions import Fraction
from itertools import accumulate

from constraints import Options, Universe, span
from inventory import indices


class Targets:
    """One release domain and its advisory costs in normalized version order."""

    def __init__(self, catalog, pkg, start):
        self.catalog = catalog
        self.pkg = pkg
        self.start = start
        self.codes = sorted(catalog.versions[pkg])
        self.index = {v: start + j for j, v in enumerate(self.codes)}
        self.end = start + len(self.codes)
        self.mask = span(start, self.end)
        self.masks = [catalog.versions[pkg][v] for v in self.codes]
        self.spelling = [catalog.releases[pkg][v] for v in self.codes]

        # Equal advisory profiles can differ in outgoing requirements and
        # in which clients accept them. Merge only on isolated packages.
        self.usable = 0
        seen = set()
        for j in reversed(range(len(self.codes))):
            if self.codes[j] in catalog.yanked[pkg]:
                continue
            if pkg not in catalog.related and self.masks[j] in seen:
                continue
            seen.add(self.masks[j])
            self.usable |= 1 << (start + j)

        self.intervals = {}
        self.unaffected = {}
        self.weights = {}
        changes = [0] * (len(self.codes) + 1)
        for i in catalog.by_package[pkg]:
            self.weights[i] = weight = catalog.weight(i)
            self.intervals[i] = spans = []
            safe = self.usable
            for a, b in catalog.spans[i]:
                lo, hi = self.lower(a), self.lower(b)
                if lo < hi:
                    spans.append((lo - start, hi - start))
                    changes[lo - start] += weight
                    changes[hi - start] -= weight
                    safe &= ~span(lo, hi)
            self.unaffected[i] = safe
        self.cost = list(accumulate(changes))
        self.closing = {}
        self.cache = {}

    def lower(self, v):
        return self.start + bisect_left(self.codes, v)

    def closers(self, pos):
        before = self.masks[pos - self.start]
        if before not in self.closing:
            targets = 0
            for i in indices(before):
                targets |= self.unaffected[i]
            self.closing[before] = targets
        return self.closing[before]

    def gains(self, pos, horizon, late):
        before = self.masks[pos - self.start]
        penalties = tuple((days, mask & before) for days, mask in late if mask & before)
        key = before, horizon, penalties
        if key not in self.cache:
            self.cache[key] = self._price(*key)
        return self.cache[key]

    def _price(self, before, horizon, penalties):
        # New exposures cannot become overdue in a seven-day horizon.
        # A surviving exposure keeps its original deadline at every target.
        now = self.catalog.weight_sum(before) * horizon
        extra = [0] * (len(self.codes) + 1)
        for days, mask in penalties:
            for i in indices(mask):
                charge = 4 * days * self.weights[i]
                now += charge
                for lo, hi in self.intervals[i]:
                    extra[lo] += charge
                    extra[hi] -= charge
        return [now - cost * horizon - charge
                for cost, charge in zip(self.cost, accumulate(extra))]


def markets(fleet, day, slots):
    columns = {}
    offset = 0
    for pkg in sorted(fleet.catalog.releases):
        col = columns[pkg] = Targets(fleet.catalog, pkg, offset)
        offset = col.end
    world = Universe(fleet.catalog, columns)
    active = {}
    plain = 0
    shared = set()
    for name in fleet.names:
        dep = fleet.deployments[name]
        if not dep.mask or not dep.available(day):
            continue
        state = Options(world, dep)
        if state.roots:
            active[name] = state
            for col in state.roots:
                if col.pkg[0] == "plain":
                    plain += 1
                else:
                    shared.add(col)

    # Estimate queue delay in slots, optimistically counting shared
    # packages once even when incompatible releases could split the group.
    wait = min(7, (plain + len(shared) + 2 * slots - 1) // (2 * slots))
    for state in active.values():
        dep = state.dep
        gap = next((n for n in range(1, 7) if dep.available(day + n)), 7)
        state.horizon = max(wait, gap)
        state.late = dep.late_days(fleet.catalog, day, state.horizon)
    return world, active


def offers(active, slots):
    groups = defaultdict(list)
    proposals = {}
    for name, state in active.items():
        covered = 0
        for col, targets in state.roots.items():
            single = targets & ~state.blocked
            if single:
                moves = 1 << state.best(single)
            elif slots > 1 and not targets & covered:
                # Same installed releases, pricing and anchor have the
                # same preferred completion before any credits are spent.
                key = state.live, state.horizon, tuple(state.late), targets
                if key not in proposals:
                    proposals[key] = state.bundle(targets, 0, slots)
                moves = proposals[key]
                covered |= moves
            else:
                continue
            if moves:
                relief = sum(state.gain(i) for i in indices(moves))
                benefit = relief * state.dep.record["criticality"]
                owner = name if col.pkg[0] == "plain" else ""
                groups[moves, owner].append((benefit, name))

    ranked = []
    for (moves, _), members in groups.items():
        # Charge the whole bundle, including any risk on its prerequisites.
        members = [m for m in members if m[0] > 0] or [max(members)]
        score = Fraction(sum(gain for gain, _ in members), moves.bit_count())
        ranked.append((-score, sorted(name for _, name in members), moves))
    return sorted(ranked)


def plan(fleet, day, slots):
    if not slots:
        return []
    world, active = markets(fleet, day, slots)
    paid = 0
    left = slots
    for _, names, moves in offers(active, slots):
        if not left:
            break
        cost = (moves & ~paid).bit_count()
        if cost > left:
            continue
        used = False
        for name in names:
            state = active[name]
            # Overlapping proposals may now need a different completion.
            # Defer those to the search with the actual pinned destinations.
            if moves & state.pool == moves:
                state.accept(moves)
                used = True
        if used:
            left -= cost
            paid |= moves & world.shared

    # Rule 4. Test every remaining anchor while there is room. If an
    # extension were possible later, its union with all intervening moves
    # here was feasible earlier. Other deployments can buy a shared slot
    # only by consuming the corresponding credit, so one pass suffices.
    for state in active.values():
        if not left:
            break
        for roots in state.roots.values():
            if roots & state.pool:
                moves = state.bundle(roots, paid, left)
                if moves:
                    state.accept(moves)
                    left -= (moves & ~paid).bit_count()
                    paid |= moves & world.shared
                    if not left:
                        break

    # A paid shared slot can reach additional deployments for free. Include
    # bundles too, but do not voluntarily open more risk than they close.
    if paid and not left:
        for state in active.values():
            for roots in state.roots.values():
                if roots & state.pool & paid:
                    moves = state.bundle(roots, paid, 0)
                    if sum(state.gain(i) for i in indices(moves)) > 0:
                        state.accept(moves)

    result = []
    for name, state in active.items():
        for i in indices(state.chosen):
            col = world.owner[i]
            result.append({"deployment_id": name, "ecosystem": col.pkg[0],
                           "package": col.pkg[1], "version": col.spelling[i - col.start]})
    return result
