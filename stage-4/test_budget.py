"""Tight-budget regressions for simultaneous upgrades, using disposable services."""

from itertools import count
from time import monotonic
import unittest

import test_service as common
from test_stage3 import installed, need


class TightBudget(unittest.TestCase):
    setUp = common.Api.setUp
    new_instance = common.Api.new_instance
    start = common.Api.start
    stop = staticmethod(common.Api.stop)
    call = common.Api.call

    def setup_base(self):
        config = common.setup_data()
        config["teams"] = config["teams"][:1]
        config["deployments"][0].update(deployment_id="d", criticality=3)
        self.call("/_test/reset", config, status=204)
        self.keys = (f"k{n}" for n in count(1))
        self.packages = []
        self.release("base", 1)
        self.release("base", 2)
        q = dict(common.advisory("Q", 90, upper="2"), ecosystem="heron",
                 package="base", likelihood=100)
        self.call("/advisories", q, "feed", 201)

    def release(self, pkg, version, *requirements):
        item = installed(pkg, str(version))
        if version == 1:
            self.packages.append(item)
        data = dict(item, day=0)
        if requirements:
            data["requires"] = list(requirements)
        self.call("/releases", data, "feed", 201)

    def measure(self, slots, expected):
        self.call("/deployments/d/scans", dict(day=0, packages=self.packages), "scanner")
        self.assertEqual(self.call("/summary")["risk"], 270)
        start = monotonic()
        moves = self.call("/plans", dict(day=0, slots=slots), status=201)["plan"]["upgrades"]
        elapsed = monotonic() - start
        versions = {m["package"]: int(m["version"]) for m in moves}
        print({"installed": len(self.packages), "slots": slots, "seconds": elapsed})
        self.assertLess(elapsed, 1)
        self.assertEqual(len(moves), expected)
        self.assertEqual(len(versions), expected)
        if expected:
            self.assertEqual(versions["base"], 2)
        return versions

    def test_fanout(self):
        for n, required in ((11, 23), (14, 30)):
            for slots in (required - 1, required):
                with self.subTest(packages=required, slots=slots):
                    self.setup_base()
                    for i in range(n):
                        self.release(f"client{i}", 1, need("base", hi="2"))
                        for v in range(2, 5):
                            self.release(f"client{i}", v, need(f"lib{i}", str(v), str(v+3)))
                        for v in range(1, 7):
                            self.release(f"lib{i}", v)
                    if required == 30:
                        self.release("zbridge", 1, need("base", hi="2"))
                        for v in range(2, 6):
                            self.release("zbridge", v)
                    self.assertEqual(len(self.packages), required)
                    end = self.measure(slots, required if slots == required else 0)
                    if end:
                        for i in range(n):
                            v = end[f"client{i}"]
                            self.assertIn(end[f"lib{i}"], range(v, v + 3))

    def test_alternative_support(self):
        # No particular library is forced, but each client needs one.
        # Six versions per client leave many distinct support intervals.
        for slots in (18, 19):
            self.setup_base()
            for i in range(9):
                self.release(f"c{i}", 1, need("base", hi="2"))
                for v in range(2, 8):
                    self.release(f"c{i}", v, need(f"lib{i}-{v%2}", str(v), str(v+6)))
                for suffix in range(2):
                    for v in range(1, 13):
                        self.release(f"lib{i}-{suffix}", v)
            end = self.measure(slots, 19 if slots == 19 else 0)
            if end:
                for i in range(9):
                    v = end[f"c{i}"]
                    self.assertIn(end[f"lib{i}-{v%2}"], range(v, v + 6))

    def test_shared_support(self):
        # Twelve clients force a single library. Counting it twelve times
        # would incorrectly reject the exact budget.
        self.setup_base()
        for i in range(12):
            self.release(f"c{i}", 1, need("base", hi="2"))
            for v in range(2, 5):
                self.release(f"c{i}", v, need("lib", str(v), str(v+3)))
        for v in range(1, 7):
            self.release("lib", v)
        self.measure(14, 14)


class PaidSlots(unittest.TestCase):
    def test_only_older_client_fits(self):
        from fleet import Fleet
        from planning import markets
        from versions import code

        fleet = Fleet(common.setup_data())
        for p, v, reqs in (("base", 1, []), ("base", 2, []),
                           ("app", 1, [need("base", hi="2")]),
                           ("app", 2, [need("lib", "2", "3")]),
                           ("app", 3, [need("lib", "3")]),
                           ("lib", 1, []), ("lib", 2, []), ("lib", 3, [])):
            fleet.catalog.release(dict(installed(p, str(v)), requires=reqs))
        fleet.catalog.publish(dict(common.advisory("Q", 90, upper="2"), ecosystem="heron",
                                   package="base", published_day=0, exploited_day=None))
        dep = fleet.deployments["d000"]
        scan = [installed(p) for p in ("app", "base", "lib")]
        dep.scan(fleet.catalog, dict(dep.record, packages=scan, last_scan_day=0))
        world, active = markets(fleet, 0, 2)
        state = active["d000"]
        roots = next(iter(state.roots.values()))

        def choice(p, v):
            return 1 << world.columns["heron", p].index[code("heron", str(v))]

        self.assertEqual(state.bundle(roots, 0, 2), 0)
        expected = choice("base", 2) | choice("app", 2) | choice("lib", 2)
        self.assertEqual(state.bundle(roots, choice("lib", 2), 2), expected)
        self.assertEqual(state.bundle(roots, expected, 0), expected)
