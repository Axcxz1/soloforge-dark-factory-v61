"""Stage 3 HTTP examples. Use only disposable services for migration tests."""

from concurrent.futures import ThreadPoolExecutor
from itertools import product
import os
from random import Random
from threading import Barrier
from time import monotonic
import unittest

import test_service as common


def need(pkg, lo=None, hi=None):
    return {"package": pkg, "range": {"introduced": lo, "fixed": hi}}


def installed(pkg, version="1"):
    return dict(package=pkg, ecosystem="heron", version=version)


class Exhaustive(unittest.TestCase):
    def test_small_graphs(self):
        """Compare final extensions with every simultaneous assignment."""
        from fleet import Fleet
        from planning import plan

        rng = Random(7041)
        names = ["app", "core", "node", "queue"]
        for case in range(80):
            fleet = Fleet(common.setup_data(2))
            graph = {}
            for p in names:
                for v in (1, 2, 3):
                    edges = graph[p, v] = {}
                    for q in names:
                        if p != q and rng.randrange(4) == 0:
                            lo = rng.randint(1, 3)
                            edges[q] = lo, rng.randint(lo + 1, 4)
                    reqs = [need(q, str(lo), str(hi)) for q, (lo, hi) in edges.items()]
                    fleet.catalog.release(dict(installed(p, str(v)), requires=reqs))
                ad = dict(common.advisory(p, rng.randrange(101), upper="2"), ecosystem="heron",
                          package=p, published_day=0, exploited_day=None)
                fleet.catalog.publish(ad)

            runs = {}
            for name, dep in fleet.deployments.items():
                live = runs[name] = {p: rng.choice([1, 1, 2]) for p in names}
                scan = [installed(p, str(v)) for p, v in live.items()]
                dep.scan(fleet.catalog, dict(dep.record, packages=scan, last_scan_day=0))
            for slots in (1, 2, 3, 5, 8):
                moves = plan(fleet, 0, slots)
                used = {(m["package"], int(m["version"])) for m in moves}
                self.assertLessEqual(len(used), slots)
                for name, live in runs.items():
                    fixed = {m["package"]: int(m["version"]) for m in moves if m["deployment_id"] == name}
                    self.assertEqual(len(fixed), sum(m["deployment_id"] == name for m in moves))
                    self.assertTrue(all(v > live[p] for p, v in fixed.items()))

                    def legal(changes):
                        end = {**live, **changes}
                        return all(lo <= end[q] < hi for p, v in end.items()
                                   for q, (lo, hi) in graph[p, v].items()
                                   if p in changes or q in changes)

                    self.assertTrue(legal(fixed), (case, slots, name, moves))
                    if len(used) == slots:
                        continue
                    free = [p for p in live if p not in fixed]
                    for chosen in product(*(range(live[p], 4) for p in free)):
                        extra = {p: v for p, v in zip(free, chosen) if v != live[p]}
                        if any(live[p] == 1 for p in extra) and len(used.union(extra.items())) <= slots:
                            self.assertFalse(legal({**fixed, **extra}), (case, slots, name, moves, extra))


class History(unittest.TestCase):
    setUp = common.Api.setUp
    new_instance = common.Api.new_instance
    start = common.Api.start
    stop = staticmethod(common.Api.stop)
    call = common.Api.call

    def publish(self, p, v="1", *reqs):
        data = dict(installed(p, v), day=0, requires=list(reqs))
        self.assertEqual(self.call("/releases", data, "feed", 201)["release"], data)

    def scan(self, day, packages, n=0):
        return self.call(f"/deployments/d{n:03}/scans", dict(day=day, packages=packages), "scanner")

    def advise(self, pkg, aid="A", severity=90):
        data = dict(common.advisory(aid, severity, upper="2"), ecosystem="heron", package=pkg)
        self.call("/advisories", data, "feed", 201)

    def moves(self, day, slots):
        return self.call("/plans", dict(day=day, slots=slots), status=201)["plan"]["upgrades"]

    def test_requirements(self):
        r = dict(installed("p"), day=0)
        other = need("a", "1", "2")
        for invalid in (None, {}, [need("p")], [other, other], [need("x", "1", "1.0")],
                        [need("x", "2", "1")], [need("x", "1.0.0+build")], [need("Bad")],
                        [dict(other, ecosystem="heron")], [dict(other, range={"fixed": None})],
                        [need("a" + str(i)) for i in range(11)]):
            self.call("/releases", dict(r, requires=invalid), "feed", 422)
        self.assertEqual(self.call("/releases", r, "feed", 201)["release"]["requires"], [])
        self.call("/yanks", dict(r, requires=[]), "feed", 422)
        self.publish("p", "2", need("absent"))
        self.advise("p")
        self.scan(0, [installed("p")])
        self.assertEqual(self.moves(0, 10), [])

    def test_paths_reopen_and_skipped_days(self):
        # The cycle has two roots, one with a diamond. A broken edge is
        # still followed for via, and an absent dependency is not a root.
        self.publish("app", "1", need("a", "2"), need("b"))
        self.publish("worker", "1", need("a"), need("missing"))
        self.publish("a", "1", need("b"))
        self.publish("b", "1", need("a"))
        self.publish("a", "2")
        self.advise("a")
        cycle = [installed("a", "1.0"), installed("b")]
        old = self.scan(1, cycle + [installed("worker"), installed("app")])["deployment"]
        self.assertEqual(self.call("/exposures")["exposures"][0]["via"], ["app", "worker"])
        self.call("/deployments/d000/changes", dict(day=7, criticality=2, windows=[3]))
        self.scan(7, [installed("b"), installed("a", "0!1")])
        self.assertEqual(self.call("/summary?as_of=7")["risk"], 180)
        self.call("/advisories/A/exploited", {"day": 9}, "feed")
        self.assertEqual(self.call("/summary?as_of=9")["risk"], 9000)
        self.scan(9, [installed("a", "2")])
        self.assertEqual(self.call("/summary?as_of=9")["risk"], 0)
        self.scan(9, [installed("a")])
        self.assertEqual(self.call("/summary?as_of=9")["risk"], 1800)
        self.scan(12, [])
        backup = self.call("/_test/export")
        self.new_instance()
        self.call("/_test/import", backup, status=204)
        self.stop(self.proc)
        self.start()
        self.assertIsNone(self.call("/deployments/d000?as_of=0")["deployment"]["last_scan_day"])
        self.assertEqual(self.call("/deployments/d000?as_of=6")["deployment"], old)
        for day, paths, spelling, due, risk in [
                (1, ["app", "worker"], "1.0", 8, 450),
                (7, [], "0!1", 8, 180), (8, [], "0!1", 8, 180),
                (9, ["a"], "1", 16, 1800), (11, ["a"], "1", 16, 1800)]:
            q = f"?as_of={day}"
            self.assertEqual(self.call("/summary" + q)["risk"], risk)
            row = self.call("/exposures" + q + "&limit=1&ecosystem=heron", token="one")["exposures"][0]
            self.assertEqual((row["via"], row["version"], row["fix_by"]), (paths, spelling, due))
            self.assertEqual(row["exploited"], day >= 9)
            self.assertEqual(self.call("/exposures" + q, token="two")["exposures"], [])
        self.assertEqual(self.call("/summary")["risk"], 0)
        for endpoint in ("/deployments/d000", "/exposures", "/summary"):
            for bad in ("13", "", "-1", "1.0", "1&as_of=2", "%201"):
                self.call(endpoint + "?as_of=" + bad, status=422)
        self.call("/deployments/d000?as_of=13", token="two", status=404)

    def test_reverse_edges_equal_coverage_and_shared_credit(self):
        self.call("/_test/reset", common.setup_data(3), status=204)
        self.publish("api", "1", need("lib", hi="2"))
        self.publish("api", "2", need("lib", "2"))
        self.publish("worker", "1", need("lib", hi="2"))
        self.publish("worker", "2", need("lib", "2", "3"))
        for v in ("1", "2", "3"):
            self.publish("lib", v)
        self.publish("unrelated", "1", need("absent"))
        self.advise("lib")
        for i in range(3):
            self.scan(0, [installed(p) for p in ("lib", "api", "worker", "unrelated")], i)
        self.assertEqual(self.moves(0, 2), [])
        moves = self.moves(1, 3)
        self.assertEqual(len(moves), 9)
        self.assertEqual({(m["deployment_id"], m["package"], m["version"]) for m in moves},
                         {(f"d{i:03}", p, "2") for i in range(3) for p in ("lib", "api", "worker")})
        self.call("/yanks", dict(installed("worker", "2.0"), day=2), "feed")
        self.assertEqual(self.moves(2, 9), [])

    def test_joint_cycle(self):
        self.publish("p")
        self.publish("q")
        self.publish("p", "2", need("q", "2"))
        self.publish("q", "2", need("p", "2"))
        self.advise("p")
        self.scan(0, [installed("p"), installed("q")])
        self.assertEqual(self.moves(0, 1), [])
        self.assertEqual({v["package"] for v in self.moves(1, 2)}, {"p", "q"})

    @unittest.skipUnless(os.environ.get("EXPOSURE_STAGE2_PORT"), "needs disposable stage 2")
    def test_stage2(self):
        target = self.port
        self.port = int(os.environ["EXPOSURE_STAGE2_PORT"])
        self.call("/_test/reset", common.setup_data(), status=204)
        writes = [
            ("/releases", dict(installed("p"), day=0), "feed", 201, "old"),
            ("/yanks", dict(installed("q"), day=1), "feed", 409, "no"),
            ("/deployments/d000/scans", {"packages": [installed("p", "1.0")], "day": 4},
             "scanner", 200, "scan"),
            ("/plans", {"day": 7, "slots": 1}, "ops", 201, "plan"),
        ]
        replies = [self.call(*args) for args in writes]
        self.assertNotIn("requires", replies[0]["release"])
        backup = self.call("/_test/export")
        self.port = target
        self.call("/_test/import", backup, status=204)
        self.scan(9, [])
        self.stop(self.proc)
        self.start()
        backup = self.call("/_test/export")
        self.new_instance()
        self.call("/_test/import", backup, status=204)
        for endpoint in ("/summary", "/exposures", "/deployments/d000"):
            self.call(endpoint + "?as_of=6", status=422)
            self.call(endpoint + "?as_of=7")
        self.assertEqual(self.call("/deployments/d000?as_of=8"), replies[2])
        self.assertEqual(self.call("/deployments/d000")["deployment"]["packages"], [])
        self.assertEqual([self.call(*args) for args in writes], replies)

    @unittest.skipUnless(os.environ.get("EXPOSURE_CHAIN"), "optional chain and history run")
    def test_chain(self):
        # Every destination requires a newer neighbor. Every old client
        # forbids that neighbor moving. The graph is one 30-package cycle.
        self.call("/_test/reset", common.setup_data(300), status=204)
        names = [f"p{i:02}" for i in range(30)]
        for i, pkg in enumerate(names):
            target = names[(i + 1) % len(names)]
            self.publish(pkg, "1", need(target, hi="2"))
            for v in range(2, 101):
                self.publish(pkg, str(v), need(target, "2"))
            for a in range(20):
                self.advise(pkg, f"{pkg}.{a:02}")
        for i in range(300):
            self.scan(0, [installed(p) for p in names], i)
        gate = Barrier(50)

        def task(n):
            gate.wait(timeout=15)
            start = monotonic()
            if n == 0:
                self.assertEqual(self.moves(1, 29), [])
            elif n % 2:
                self.assertEqual(self.call("/summary?as_of=0")["open_exposures"], 180000)
            else:
                page = self.call("/exposures?as_of=0&limit=500")
                self.assertEqual(len(page["exposures"]), 500)
                self.assertEqual(page["exposures"][0]["via"], [])
            return monotonic() - start

        with ThreadPoolExecutor(50) as workers:
            elapsed = list(workers.map(task, range(50)))
        start = monotonic()
        self.assertEqual(len(self.moves(2, 30)), 9000)
        success = monotonic() - start
        print({"under_budget": elapsed[0], "median": sorted(elapsed)[25],
               "burst_max": max(elapsed), "full_bundle": success})
        self.assertLess(max(success, max(elapsed)), 1)
