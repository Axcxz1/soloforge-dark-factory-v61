"""Regression coverage for simultaneous repairs in independent components."""

from itertools import product
from time import monotonic
import unittest

import test_service as common
from test_stage3 import installed, need


def version(n):
    return f"{n}.0.0"


def exact(pkg, n):
    return need(pkg, version(n), version(n + 1))


def releases(pairs, triangle, feasible, helpers):
    """The triangle agrees on a version only in the feasible variant."""
    move_helpers = helpers == "forced"
    prior = need("core", hi=version(2))
    yield "core", 1, []
    yield "core", 2, []
    for i in range(pairs):
        c, h = f"c{i}", f"h{i}"
        yield c, 1, [prior]
        for k in (2, 3, 4):
            req = exact(h, k) if move_helpers else need(h, hi=version(k))
            yield c, k, [req]
        for k in range(1, 5 if move_helpers else 4):
            # Optional destinations can connect the whole graph even
            # when no remaining move can displace the installed helper.
            reqs = [exact(triangle[0], k)] if helpers == "bridge" and k > 1 else []
            yield h, k, reqs

    sdk, runtime, web = triangle
    for pkg in triangle:
        yield pkg, 1, [prior]
        for k in (2, 3, 4):
            if pkg == sdk:
                reqs = []
            elif pkg == runtime:
                reqs = [exact(sdk, k)]
            else:
                other = k + 1 if k < 4 else (4 if feasible else 2)
                reqs = [exact(runtime, k), exact(sdk, other)]
            yield pkg, k, reqs


class IndependentGroups(unittest.TestCase):
    setUp = common.Api.setUp
    new_instance = common.Api.new_instance
    start = common.Api.start
    stop = staticmethod(common.Api.stop)
    call = common.Api.call

    def check_graph(self, pairs, triangle, reverse, helpers, feasible):
        config = common.setup_data()
        config["teams"] = [dict(team_id="T", token="one")]
        config["deployments"][0].update(team_id="T", deployment_id="D", criticality=3)
        self.call("/_test/reset", config, status=204)
        move_helpers = helpers == "forced"
        items = list(releases(pairs, triangle, feasible, helpers))
        if reverse:
            items.reverse()
        scan = []
        for pkg, v, reqs in items:
            data = dict(common.release(v, pkg), day=0)
            if reqs:
                data["requires"] = reqs
            self.call("/releases", data, "feed", 201)
            if v == 1:
                scan.append(common.release(v, pkg))
        self.call("/deployments/D/scans", dict(day=0, packages=scan), "scanner")
        ad = dict(common.advisory("A", 100, upper=version(2)), package="core", likelihood=100)
        self.call("/advisories", ad, "feed", 201)
        self.assertEqual(self.call("/summary")["risk"], 300)

        start = monotonic()
        result = self.call("/plans", dict(day=0, slots=len(scan)), status=201)
        elapsed = monotonic() - start
        print(dict(packages=len(scan), feasible=feasible, triangle=triangle, seconds=elapsed))
        self.assertLess(elapsed, 1)
        self.assertEqual(self.call("/summary")["risk"], 300)
        moves = result["plan"]["upgrades"]
        if not feasible:
            self.assertEqual(moves, [])
            return

        end = {m["package"]: int(m["version"].split(".")[0]) for m in moves}
        self.assertEqual(len(end), len(moves))
        self.assertEqual(len(end), 4 + pairs * (2 if move_helpers else 1))
        self.assertEqual(end["core"], 2)
        for pkg in triangle:
            self.assertEqual(end[pkg], 4)
        for i in range(pairs):
            c, h = f"c{i}", f"h{i}"
            self.assertIn(end[c], (2, 3, 4))
            if move_helpers:
                self.assertEqual(end[h], end[c])
            else:
                self.assertNotIn(h, end)

    def test_conflict_and_control(self):
        # Vary both publication order and lexical column order. The last
        # case uses all 30 packages with a forced support per client.
        for params in [(10, ("sdk", "runtime", "web"), False, "optional"),
                       (10, ("aa", "ab", "ac"), True, "optional"),
                       (12, ("sdk", "runtime", "web"), True, "bridge"),
                       (13, ("zz", "zy", "zx"), True, "forced")]:
            for feasible in (False, True):
                with self.subTest(params=params, feasible=feasible):
                    self.check_graph(*params, feasible)

    def test_connected_cycle(self):
        """All clients constrain the same package on one of their branches."""
        for feasible in (False, True):
            with self.subTest(feasible=feasible):
                config = common.setup_data(3)
                config["teams"] = [dict(team_id="T", token="one")]
                names = ("D", "D1", "D2")
                for dep, name in zip(config["deployments"], names):
                    dep.update(team_id="T", deployment_id=name, criticality=3)
                self.call("/_test/reset", config, status=204)

                scan = []
                count = 0
                triangle = ("sdk", "runtime", "web")
                for p, v, reqs in releases(13, triangle, feasible, "optional"):
                    if p.startswith("c") and p != "core" and v == 2:
                        reqs = reqs + [need("sdk", hi=version(4))]
                    versions = ("1.0.0", "1.1.0", "1.2.0") if p == "sdk" and v == 1 else (version(v),)
                    for spelling in versions:
                        body = dict(package=p, version=spelling, day=0)
                        if reqs:
                            body["requires"] = reqs
                        self.call("/releases", body, "feed", 201)
                        count += 1
                    if v == 1:
                        scan.append(common.release(v, p))
                self.assertEqual((count, len(scan)), (107, 30))
                for i, name in enumerate(names):
                    items = [dict(p, version=f"1.{i}.0") if p["package"] == "sdk" else p for p in scan]
                    self.call(f"/deployments/{name}/scans", dict(day=0, packages=items), "scanner")
                ad = dict(common.advisory("A", 100, upper=version(2)), package="core", likelihood=100)
                self.call("/advisories", ad, "feed", 201)
                self.assertEqual(self.call("/summary")["risk"], 900)
                start = monotonic()
                moves = self.call("/plans", dict(day=0, slots=90), status=201)["plan"]["upgrades"]
                elapsed = monotonic() - start
                print(dict(connected=True, feasible=feasible, seconds=elapsed))
                self.assertLess(elapsed, 1)
                self.assertEqual(self.call("/summary")["risk"], 900)
                self.assertEqual(len(moves), 51 if feasible else 0)
                if feasible:
                    for name in names:
                        end = {m["package"]: m["version"] for m in moves if m["deployment_id"] == name}
                        self.assertEqual(end["core"], version(2))
                        self.assertTrue(all(end[p] == version(4) for p in triangle))
                        for i in range(13):
                            self.assertIn(end[f"c{i}"], (version(3), version(4)))


class SharedBudget(unittest.TestCase):
    def test_competing_independent_supports(self):
        """Each side prefers three moves but can manage with two.

        Check every credit level, including paid targets in either part.
        The minimum can require abandoning both preferred solutions.
        """
        from fleet import Fleet
        from planning import markets
        from versions import code

        fleet = Fleet(common.setup_data())
        scan = []

        def release(p, v, *reqs):
            item = installed(p, str(v))
            fleet.catalog.release(dict(item, requires=reqs))
            if v == 1:
                scan.append(item)

        release("core", 1)
        release("core", 2)
        for c in ("a", "b"):
            h, aux = c + "lib", c + "ext"
            release(c, 1, need("core", hi="2"))
            release(c, 2, need(h, "2", "3"))
            release(c, 3, need(h, "3", "4"))
            release(h, 1)
            release(h, 2)
            release(h, 3, need(aux, "2"))
            release(aux, 1)
            release(aux, 2)
        fleet.catalog.publish(dict(common.advisory("A", 90, upper="2"), ecosystem="heron",
                                   package="core", published_day=0, exploited_day=None))
        dep = fleet.deployments["d000"]
        dep.scan(fleet.catalog, dict(dep.record, packages=scan, last_scan_day=0))
        world, active = markets(fleet, 0, 7)
        state = active["d000"]
        roots, = state.roots.values()

        def choice(pkg, n):
            return 1 << world.columns["heron", pkg].index[code("heron", str(n))]

        def side(c, v):
            bits = choice(c, v) | choice(c + "lib", v)
            if v == 3:
                bits |= choice(c + "ext", 2)
            return bits

        solutions = {choice("core", 2) | side("a", x) | side("b", y)
                     for x, y in product((2, 3), repeat=2)}
        for paid in [0, choice("a", 3), choice("alib", 2) | choice("bext", 2),
                     choice("core", 2) | side("a", 3), max(solutions)]:
            for left in range(8):
                fits = {moves for moves in solutions if (moves & ~paid).bit_count() <= left}
                actual = state.bundle(roots, paid, left)
                self.assertIn(actual, fits or {0}, (paid, left))
