"""Price moves by exposure loss avoided through the next likely patch window."""

from bisect import bisect_left
from collections import defaultdict
from fractions import Fraction
from heapq import heappop, heappush
from itertools import accumulate
from math import lcm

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

        self.advisories = 0
        self.intervals = {}
        self.unaffected = {}
        self.weights = {}
        changes = [0] * (len(self.codes) + 1)
        for i in catalog.by_package[pkg]:
            self.advisories |= 1 << i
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

    def closers(self, pos, accepted):
        before = self.masks[pos - self.start] & ~accepted
        if before not in self.closing:
            targets = 0
            for i in indices(before):
                targets |= self.unaffected[i]
            self.closing[before] = targets
        return self.closing[before]

    def gains(self, pos, horizon, adjustments):
        before = self.masks[pos - self.start]
        penalties = tuple((days, mask & self.advisories) for days, mask in adjustments
                          if mask & self.advisories)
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
                charge = days * self.weights[i]
                if before & (1 << i):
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
        accepted = dep.acceptances.mask(day)
        if not dep.mask & ~accepted:
            continue
        state = Options(world, dep, accepted)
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
        state.adjustments = tuple(dep.adjustments(fleet.catalog.rates, day, state.horizon))
    return world, active


def joint_targets(groups, ballots, active):
    """Also offer the single release giving the most total positive relief.

    When individual favorites disagree, a common destination may beat
    every smaller group. Keep only one extra offer per shared package.
    """
    for col, votes in ballots.items():
        if len({move for _, _, move in votes}) == 1:
            continue
        scores = [0] * len(col.codes)
        # Compare the retry-adjusted gains as integers in the same units.
        divisors = [2 + active[name].dep.attempts.get(col.pkg, 0) for name, _, _ in votes]
        scale = lcm(*divisors)
        for (name, eligible, _), divisor in zip(votes, divisors):
            state = active[name]
            prices = state.value(col)
            factor = state.dep.record["criticality"] * (scale // divisor)
            for j in indices(eligible >> col.start):
                if prices[j] > 0:
                    scores[j] += factor * prices[j]
        best = max(range(len(scores)), key=lambda j: (scores[j], j))
        if scores[best] > 0:
            move = 1 << (col.start + best)
            groups[move, ""] = [name for name, eligible, _ in votes if eligible & move]


def offers(active, slots):
    groups = defaultdict(list)
    proposals = {}
    ballots = defaultdict(list)
    for name, state in active.items():
        covered = 0
        for col, targets in state.roots.items():
            single = targets & ~state.blocked
            if single:
                moves = 1 << state.best(single)
                if col.pkg[0] != "plain":
                    ballots[col].append((name, single, moves))
            elif slots > 1 and not targets & covered:
                # Same installed releases, pricing and anchor have the
                # same preferred completion before any credits are spent.
                key = state.live, state.horizon, state.adjustments, targets
                if key not in proposals:
                    proposals[key] = state.bundle(targets, 0, slots)
                moves = proposals[key]
                covered |= moves
            else:
                continue
            if moves:
                owner = name if col.pkg[0] == "plain" else ""
                groups[moves, owner].append(name)
    joint_targets(groups, ballots, active)
    return groups


def expected_gain(state, i):
    """Relative completion estimate with one prior success and one failure.

    Treat a still-unchanged version as weak evidence against another
    attempt. This affects competition only, never the legal move set.
    """
    gain = state.gain(i)
    n = state.dep.attempts.get(state.world.owner[i].pkg, 0)
    return Fraction(2 * gain, 2 + n) if n else gain


def allocate(world, active, slots):
    """Reprice bundles when another choice changes their cost or members."""
    groups = offers(active, slots)
    local = defaultdict(list)
    shared = defaultdict(list)
    heap = []
    generation = {}
    paid = 0
    left = slots

    def refresh(key):
        moves, owner = key
        credit = active[owner].chosen if owner else paid
        cost = (moves & ~credit).bit_count()
        if not cost or cost > left:
            generation.pop(key, None)
            return
        members = []
        for name in groups[key]:
            state = active[name]
            extra = moves & ~state.chosen
            if not extra or extra & ~state.pool:
                continue
            # Prior paid targets on this installation earn no second gain.
            gain = sum(expected_gain(state, i) for i in indices(extra))
            members.append((gain * state.dep.record["criticality"], name))
        if not members:
            generation.pop(key, None)
            return
        members = [m for m in members if m[0] > 0] or [max(members)]
        score = Fraction(sum(gain for gain, _ in members), cost)
        revision = generation[key] = generation.get(key, 0) + 1
        heappush(heap, (-score, sorted(name for _, name in members), key, revision, cost))

    for key, names in groups.items():
        moves, owner = key
        for name in names:
            local[name].append(key)
        if not owner:
            for i in indices(moves):
                shared[i].append(key)
        refresh(key)

    while left and heap:
        _, names, key, revision, cost = heappop(heap)
        if generation.get(key) != revision:
            continue
        del generation[key]
        if cost > left:
            continue
        moves, _ = key
        affected = set()
        for name in names:
            state = active[name]
            old = state.pool
            state.accept(moves & ~state.chosen)
            removed = old ^ state.pool
            affected.update(k for k in local[name] if k[0] & removed)
        for i in indices(moves & world.shared & ~paid):
            affected.update(shared[i])
        paid |= moves & world.shared
        left -= cost
        if left:
            for other in affected:
                if other in generation:
                    refresh(other)
    return paid, left


def plan(fleet, day, slots):
    if not slots:
        return []
    world, active = markets(fleet, day, slots)
    paid, left = allocate(world, active, slots)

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
