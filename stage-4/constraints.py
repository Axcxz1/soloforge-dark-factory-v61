"""Finite release domains and simultaneous upgrade search.

There is one bit per released version, including yanked and installed
versions. A package owns a contiguous interval. Compatibility is symmetric:
choosing a release removes both the versions it rejects and those rejecting it.
"""

from inventory import indices


def span(start, end):
    return (1 << end) - (1 << start)


class Universe:
    def __init__(self, catalog, columns):
        self.columns = columns
        self.owner = []
        self.needed_by = {}
        self.absent = {}
        self.impossible = set()
        self.common = {}
        self.links = {}
        self.shared = 0
        for col in columns.values():
            self.owner.extend([col] * len(col.codes))
            if col.pkg[0] != "plain":
                self.shared |= col.mask

        self.conflict = [0] * len(self.owner)
        # Reverse all forbidden intervals with XOR events at their endpoints.
        # This avoids a pairwise comparison of every two released versions.
        toggle = [0] * (len(self.owner) + 1)
        for col in columns.values():
            for v, i in col.index.items():
                bit = 1 << i
                for pkg, start, stop in catalog.requires[col.pkg][v]:
                    self.needed_by[pkg] = self.needed_by.get(pkg, 0) | bit
                    target = columns.get(pkg)
                    if target is None:
                        continue
                    lo, hi = target.lower(start), target.lower(stop)
                    self.conflict[i] |= target.mask ^ span(lo, hi)
                    for k in (target.start, lo, hi, target.end):
                        toggle[k] ^= bit
        reverse = 0
        for i in range(len(self.owner)):
            reverse ^= toggle[i]
            self.conflict[i] |= reverse

    def common_conflicts(self, options):
        """Values unsupported by every possible destination in one column."""
        if not (options & (options - 1)):
            return self.conflict[options.bit_length() - 1]
        if options in self.common:
            return self.common[options]
        blocked = -1
        for i in indices(options):
            blocked &= self.conflict[i]
            if not blocked:
                break
        if len(self.common) < 8192:
            self.common[options] = blocked
        return blocked

    def neighbors(self, choices):
        """Values rejected by ANY candidate, for finding possible interactions."""
        if choices in self.links:
            return self.links[choices]
        adjacent = 0
        for i in indices(choices):
            adjacent |= self.conflict[i]
        if len(self.links) < 8192:
            self.links[choices] = adjacent
        return adjacent

    def components(self, domain, live, forced):
        """Partition remaining packages by conflicts between possible values.

        Follow every candidate that could force a change to an installed
        neighbor. Outside this closure, all packages can stay as they are.
        No reachable destination conflicts with an outside current version.
        """
        reachable = 0
        frontier = forced
        while frontier:
            col = self.owner[frontier.bit_length() - 1]
            reachable |= col.mask
            frontier |= self.neighbors(domain & col.mask) & live
            frontier &= ~reachable

        # Keep all possible destinations and every optional current value.
        # Expand through complete columns, even if only one value conflicts.
        possible = (domain | (live & ~forced)) & reachable
        todo = forced
        parts = []
        while todo:
            frontier = todo & -todo
            columns = 0
            while frontier:
                col = self.owner[frontier.bit_length() - 1]
                columns |= col.mask
                frontier |= self.neighbors(possible & col.mask) & possible
                frontier &= ~columns
            parts.append((domain & columns, live & columns, forced & columns))
            todo &= ~columns
        return parts

    def pivot(self, domain, forced):
        """Prefer small supported domains with many constrained neighbors."""
        choices = []
        targets = 0
        for j in indices(forced):
            options = domain & self.owner[j].mask
            if options.bit_count() <= 1:
                return options
            choices.append(options)
            targets |= options

        # Count packages, so a long release history does not by itself
        # make a neighbor important. Compare width/(degree + 1) exactly.
        best = 0
        width, weight = len(self.owner) + 1, 1
        for options in choices:
            adjacent = self.neighbors(options) & targets
            degree = 0
            while adjacent:
                adjacent &= ~self.owner[adjacent.bit_length() - 1].mask
                degree += 1
            n = options.bit_count()
            if n * weight < width * (degree + 1):
                best, width, weight = options, n, degree + 1
        return best

    def combine(self, parts, paid, credit, search):
        """Combine independent assignments without enumerating their product.

        Slots already paid for are fixed. Within a deployment, two different
        packages never share a new slot, so the remaining costs add exactly.
        """
        parts.sort(key=lambda p: p[2].bit_count(), reverse=True)
        floors = [sum(not (domain & self.owner[j].mask & paid) for j in indices(forced))
                  for domain, _, forced in parts]
        slack = credit - sum(floors)
        if slack < 0:
            return None

        # First try each preferred solution, reserving every other minimum.
        moves = 0
        for (domain, live, forced), floor in zip(parts, floors):
            cap = min(live.bit_count(), floor + slack)
            piece = search(domain, live, forced, cap)
            if piece is None:
                return None
            moves |= piece

        # If multiple parts claimed the same slack, reduce one part at a
        # time. Each successful reduction saves at least one slot. Failure
        # at cost - 1 proves this component has reached its minimum cost.
        if (moves & ~paid).bit_count() <= credit:
            return moves
        for (domain, live, forced), floor in zip(parts, floors):
            cost = (moves & domain & ~paid).bit_count()
            while cost > floor:
                piece = search(domain, live, forced, cost - 1)
                if piece is None:
                    break
                moves = (moves & ~domain) | piece
                if (moves & ~paid).bit_count() <= credit:
                    return moves
                cost = (piece & ~paid).bit_count()
        return None

    def supported(self, domain, live, required, paid, credit):
        """Eliminate values lacking support and apply necessary cost bounds."""
        while True:
            forbidden = fixed = charge = cost = 0
            for j in indices(required):
                choices = domain & self.owner[j].mask
                if not choices:
                    return 0
                if not choices & paid:
                    cost += 1
                    if cost > credit:
                        return 0
                    charge |= choices
                forbidden |= self.common_conflicts(choices)

            # An optional package may stay, even if it is inconsistent with
            # another unchanged package. It can only forbid destinations.
            optional = live & ~required
            for j in indices(optional):
                rejects = self.conflict[j] & domain
                if rejects:
                    choices = domain & self.owner[j].mask
                    if choices:
                        rejects &= self.common_conflicts(choices)
                    fixed |= rejects

            # If the mandatory columns consume all credit, only those
            # which have no paid option may use an unpaid destination.
            allowed = domain & ~(forbidden | fixed)
            if cost == credit:
                allowed &= paid | charge
            extra = optional & forbidden
            if not extra and allowed == domain:
                break
            required |= extra
            domain = allowed

        # Different versions may force different supports. Even when no
        # particular support is mandatory, each column must pay at least
        # its cheapest additional cost. Sum only disjoint sets of possible
        # payers, so a shared prerequisite is never charged twice.
        if cost < credit and optional and required.bit_count() > 1:
            unpaid = optional
            if paid:
                for j in indices(optional):
                    if domain & self.owner[j].mask & paid:
                        unpaid ^= 1 << j
            if unpaid:
                for j in indices(required):
                    choices = domain & self.owner[j].mask
                    has_paid = bool(choices & paid)
                    minimum = credit + 1
                    payers = 0
                    for i in indices(choices):
                        support = self.conflict[i] & unpaid
                        premium = has_paid and not ((1 << i) & paid)
                        minimum = min(minimum, support.bit_count() + premium)
                        if not minimum:
                            break
                        payers |= support
                    if minimum:
                        cost += minimum
                        if cost > credit:
                            return 0
                        unpaid &= ~payers
                        if not unpaid:
                            break
        return domain

    def missing(self, installed):
        names = frozenset(installed)
        if names not in self.absent:
            mask = 0
            for pkg, sources in self.needed_by.items():
                if pkg not in names:
                    mask |= sources
            self.absent[names] = mask
        return self.absent[names]


class Options:
    """One deployment. Existing inconsistencies matter only at a moved endpoint."""

    def __init__(self, world, dep, accepted=0):
        self.world = world
        self.dep = dep
        self.live = self.pool = self.chosen = 0
        self.current = {}
        self.roots = {}
        self.profiles = {}
        for pkg, code in dep.runs.items():
            col = world.columns[pkg]
            pos = col.index[code]
            self.current[col] = pos
            self.live |= 1 << pos
            self.pool |= col.usable & span(pos + 1, col.end)
        self.pool &= ~world.missing(dep.runs)
        for col, pos in self.current.items():
            if col.mask & self.pool:
                candidates = col.closers(pos, accepted) & self.pool
                if candidates:
                    self.roots[col] = candidates
        self.blocked = self.blockers()

    def blockers(self):
        blocked = 0
        for i in indices(self.live):
            blocked |= self.world.conflict[i]
        return blocked

    def accept(self, moves):
        # Only remove domains. Pinned destinations are never reconsidered.
        for i in indices(moves):
            col = self.world.owner[i]
            self.pool &= ~(col.mask | self.world.conflict[i])
            self.live &= ~col.mask
        self.chosen |= moves

    def value(self, col):
        if col not in self.profiles:
            self.profiles[col] = col.gains(self.current[col], self.horizon, self.adjustments)
        return self.profiles[col]

    def gain(self, i):
        col = self.world.owner[i]
        return self.value(col)[i - col.start]

    def best(self, choices):
        col = self.world.owner[choices.bit_length() - 1]
        scores = self.value(col)
        local = choices >> col.start
        best = local.bit_length() - 1
        local ^= 1 << best
        while local:
            i = local.bit_length() - 1
            local ^= 1 << i
            if scores[i] > scores[best]:
                best = i
        return col.start + best

    def bundle(self, roots, paid, left):
        """Find a legal extension closing something in the anchor package.

        An unpaid choice consumes one unit. Within one deployment every
        package has its own slot identity, so choices cannot discount each
        other. Branch only when a current value can no longer be retained.
        """
        pool = self.pool if left else self.pool & paid
        roots &= pool
        if not roots:
            return 0
        single = roots & ~self.blockers()
        if single:
            return 1 << self.best(single)
        if left <= 1 and not pool & paid:
            return 0
        world = self.world
        anchor = world.owner[roots.bit_length() - 1]
        pool &= ~anchor.mask | roots
        mandatory = 1 << self.current[anchor]

        def search(domain, live, forced, credit):
            if not forced:
                return 0
            if not credit:
                domain &= paid
            key = (domain, live, forced, domain & paid, credit)
            if key in world.impossible:
                return None
            # Lower bound and fail-first ordering. A forced package unable
            # to reach a paid slot must consume one of the remaining slots.
            bound = 0
            width = len(world.owner) + 1
            for j in indices(forced):
                options = domain & world.owner[j].mask
                if not options:
                    return None
                if not options & paid:
                    bound += 1
                    if bound > credit:
                        return None
                if options.bit_count() < width:
                    width, branch = options.bit_count(), options
            if credit == bound and branch & paid:
                branch &= paid

            def priority(i):
                extra = (world.conflict[i] & live & ~forced).bit_count()
                return (extra + int(not (1 << i) & paid), -self.gain(i), -i)

            if width > 1:
                # Preserve every deduction in the descendants. Choose a
                # branch only after pruning, keeping the initial anchor's
                # price order when it is the only explicit obligation.
                domain = world.supported(domain, live, forced, paid, credit)
                branch &= domain
                if branch and forced.bit_count() > 1:
                    parts = world.components(domain, live, forced)
                    if len(parts) > 1:
                        result = world.combine(parts, paid, credit, search)
                        if result is not None:
                            return result
                        branch = 0
                    else:
                        # Even one component can exclude untouched helpers.
                        # Drop them so irrelevant choices share a cache key.
                        domain, live, forced = parts[0]
                        branch = world.pivot(domain, forced)
                order = sorted(indices(branch), key=priority)
            else:
                order = indices(branch)
            for i in order:
                bit = 1 << i
                mask = world.owner[i].mask
                rest = live & ~mask
                blocked = world.conflict[i]
                must = rest & (forced | blocked)
                result = search(domain & ~(mask | blocked), rest, must, credit - (not bit & paid))
                if result is not None:
                    return bit | result
            # This cache is a speedup only. Exhaustion never cuts off search.
            if len(world.impossible) < 8192:
                world.impossible.add(key)
            return None

        return search(pool, self.live, mandatory, min(left, self.live.bit_count())) or 0
