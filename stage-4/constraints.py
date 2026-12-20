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

    def supported(self, domain, live, required, paid, credit):
        """Necessary conditions only. Keep original branch order in search."""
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
                # Prune using implied moves as well as explicit ones. Keep
                # preference and search order unchanged for surviving choices.
                branch &= world.supported(domain, live, forced, paid, credit)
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
