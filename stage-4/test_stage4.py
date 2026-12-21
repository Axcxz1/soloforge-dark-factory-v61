"""Additional Stage 4 regressions. Run explicitly on disposable services."""

import os
from random import Random
from time import monotonic
import unittest

import test_service as common
from test_stage3 import History, installed, need


SCAN = "/deployments/d000/scans"
CHANGE = "/deployments/d000/changes"
AMEND = "/advisories/A/amendments"
FLAG = "/advisories/A/exploited"
WITHDRAW = "/advisories/A/withdrawal"
ACCEPT = "/acceptances"


def interval(lo=None, hi=None):
    return [dict(introduced=lo, fixed=hi)]


def acceptance(day, until, aid="A"):
    return dict(day=day, until=until, deployment_id="d000", advisory_id=aid)


class Revisions(unittest.TestCase):
    setUp = common.Api.setUp
    new_instance = common.Api.new_instance
    start = common.Api.start
    stop = staticmethod(common.Api.stop)
    call = common.Api.call
    publish = History.publish
    scan = History.scan
    advise = History.advise
    moves = History.moves

    def rows(self, day, known=None):
        suffix = "" if known is None else f"&known={known}"
        return self.call(f"/exposures?as_of={day}{suffix}", token="one")["exposures"]

    def transfer(self):
        self.stop(self.proc)
        self.start()
        backup = self.call("/_test/export")
        self.new_instance()
        self.call("/_test/import", backup, status=204)

    def test_first_scan_cut_and_retroactive_continuity(self):
        # The range changes just BEFORE the scan on day 4. In one history
        # this closes the exposure briefly, in another it never closes.
        self.publish("lib")
        self.publish("lib", "2")
        self.publish("app", "1", need("lib"))
        self.call("/advisories", dict(common.advisory("A", 90, upper="3"),
                  package="lib", ecosystem="heron"), "feed", 201)
        self.scan(0, [installed("lib")])
        self.call(AMEND, dict(day=4, ranges=interval("2", "3")), "feed")
        current = self.scan(4, [installed("lib", "2")])
        self.assertEqual(self.rows(4)[0]["opened_day"], 4)
        self.moves(6, 0)
        older = dict(day=3, packages=[installed("lib", "2.0"), installed("app")])
        self.assertEqual(self.call(SCAN, older, "scanner", key="older"), current)
        self.assertEqual(self.rows(4, 5)[0]["opened_day"], 4)
        self.assertEqual(self.rows(4, 6)[0]["opened_day"], 0)
        self.assertEqual(self.rows(3)[0]["via"], ["app"])
        self.assertEqual(self.rows(3, 4)[0]["via"], ["lib"])
        self.assertEqual(self.rows(3)[0]["version"], "2.0")
        self.assertEqual(self.call("/deployments/d000?as_of=3")["deployment"]["last_scan_day"], 3)
        self.moves(7, 0)
        self.scan(3, [])
        self.scan(3, [installed("lib", "2")])
        self.assertEqual(self.rows(4)[0]["opened_day"], 3)
        self.call(AMEND, dict(day=7, ranges=interval("3")), "feed")
        self.call(AMEND, dict(day=7, ranges=interval()), "feed")
        self.scan(2, [])
        self.assertEqual(self.rows(7)[0]["opened_day"], 7)
        self.transfer()
        self.assertEqual(self.rows(4, 5)[0]["opened_day"], 4)
        self.assertEqual(self.rows(4, 6)[0]["opened_day"], 0)
        self.assertEqual(self.rows(4)[0]["opened_day"], 3)
        self.assertEqual(self.rows(2), [])
        self.assertEqual(self.call("/deployments/d000"), current)
        self.assertEqual(self.call(SCAN, older, "scanner", key="older"), current)
        self.assertEqual(self.rows(7)[0]["opened_day"], 7)

    def test_acceptance_amendment_and_backdated_flag(self):
        self.publish("p")
        self.publish("p", "2")
        self.advise("p", severity=65)
        self.scan(0, [installed("p")])
        for day, expected in [(1, 90), (10, 7)]:
            self.call(AMEND, {"day": day, "severity": 65 if day == 1 else 90}, "feed")
            self.assertEqual(self.rows(day)[0]["fix_by"], expected)
        self.assertEqual(self.call("/summary")["risk"], 2250)
        self.call(ACCEPT, acceptance(10, 12), "two", 404)
        self.call(ACCEPT, acceptance(10, 12, "missing"), "one", 409, error="not_exposed")
        self.call(ACCEPT, acceptance(10, 12), "one", 201)
        self.call(ACCEPT, acceptance(11, 16), status=201)
        self.call(ACCEPT, acceptance(11, 13), "one", 201)
        self.assertEqual(self.moves(11, 5), [])
        self.assertEqual(self.rows(10)[0]["accepted_until"], 12)
        self.scan(12, [])
        refusal = self.call(ACCEPT, acceptance(12, 19), "one", 409, "no", "not_exposed")
        self.scan(12, [installed("p")])
        self.assertEqual(self.rows(12)[0]["accepted_until"], 16)
        self.call(FLAG, {"day": 16, "since": 2}, "feed", key="flag")
        self.assertEqual(self.call("/summary"), dict(day=16, open_exposures=1,
                         overdue=0, risk=0, exploited_open=1))
        self.assertEqual(self.call("/summary?as_of=3&known=15")["risk"], 325)
        self.assertEqual(self.call("/summary?as_of=3")["risk"], 3250)
        self.assertEqual(self.moves(16, 1), [])
        self.assertEqual(len(self.moves(17, 1)), 1)
        self.assertEqual(self.call("/summary")["risk"], 4500)
        self.assertIsNone(self.rows(17)[0]["accepted_until"])
        self.assertEqual(self.rows(17)[0]["fix_by"], 19)
        final = self.call(WITHDRAW, {"day": 20}, "feed")["advisory"]
        self.assertEqual((final["amended_day"], final["withdrawn_day"]), (10, 20))
        self.assertEqual(self.rows(20), [])
        self.assertEqual(self.rows(19)[0]["exploited"], True)
        for path, body in [(WITHDRAW, {}), (FLAG, {}), (AMEND, {"severity": 2})]:
            self.call(path, dict(body, day=20), "feed", 409, error="withdrawn")
        self.transfer()
        again = self.call(ACCEPT, acceptance(12, 19), "one", 409, "no")
        self.assertEqual(again, refusal)
        self.assertIsNone(self.call(FLAG, {"day": 16, "since": 2}, "feed",
                                    key="flag")["advisory"]["withdrawn_day"])
        self.assertEqual(self.call("/summary?as_of=3&known=15")["risk"], 325)
        self.assertEqual(self.call("/summary?as_of=16")["risk"], 0)

    def test_common_destination(self):
        self.call("/_test/reset", common.setup_data(2), status=204)
        for version in ("1", "2", "3"):
            self.publish("lib", version)
        self.publish("app", "1", need("lib", hi="3"))
        for v in (1, 2):
            self.call("/releases", dict(common.release(v), day=0), "feed", 201)
        self.advise("lib", "a", 60)
        self.call("/advisories", dict(common.advisory("b", 10, upper="3"),
                  ecosystem="heron", package="lib"), "feed", 201)
        self.call("/advisories", common.advisory("c", 99, upper="2.0.0"), "feed", 201)
        self.scan(0, [installed("app"), installed("lib"), common.release(1)])
        self.scan(0, [installed("lib")], 1)
        # The two preferred versions save 60 and 70 separately. Both
        # can use version 2, worth 120 together against the plain 99.
        self.assertEqual(self.moves(0, 1), [dict(installed("lib", "2"), deployment_id=name)
                                           for name in ("d000", "d001")])

    def test_unconfirmed_competition(self):
        for p, severity in (("a", 90), ("b", 75)):
            for v in (1, 2):
                self.call("/releases", dict(common.release(v, p), day=0), "feed", 201)
            data = dict(common.advisory(p, severity, upper="2.0.0"), package=p)
            self.call("/advisories", data, "feed", 201)
        self.scan(0, [common.release(1, p) for p in ("a", "b")])
        self.assertEqual(self.moves(0, 1)[0]["package"], "a")
        self.transfer()
        self.assertEqual(self.moves(1, 1)[0]["package"], "b")
        self.assertEqual(self.moves(2, 1)[0]["package"], "a")
        self.scan(2, [common.release(1, "a"), common.release(2, "b")])
        self.assertEqual(self.moves(3, 1)[0]["package"], "a")

    def test_boundaries_and_failures(self):
        self.publish("p")
        self.publish("p", "2")
        self.publish("app", "1", need("p", hi="2"))
        self.publish("app", "2", need("p", "2"))
        self.call("/advisories", dict(common.advisory("A", 92, upper="2"),
                  day=1, ecosystem="heron"), "feed", 201)
        self.call(FLAG, dict(day=2, since=0), "feed", 409, error="before_publication")
        for path, data in [(FLAG, {"since": True}), (FLAG, {"since": 3}), (AMEND, {}),
                           (AMEND, {"ranges": interval("2", "2.0")}), (AMEND, {"severity": -1}),
                           (WITHDRAW, {"severity": 5})]:
            self.call(path, dict(data, day=2), "feed", 422)
        self.call(AMEND, {}, "one", 403)
        self.call("/advisories/no/amendments", {}, "feed", 404)
        self.call(ACCEPT, acceptance(2, 1), "ops", 422)
        self.call(ACCEPT, acceptance(2, 3), "scanner", 403)
        self.call(ACCEPT, acceptance(2, 3), "one", 422, "")
        self.moves(15, 0)
        self.call(SCAN, dict(day=0, packages=[]), "scanner", 409, error="stale_time")
        self.scan(1, [installed("p"), installed("app")])
        self.call(AMEND, dict(day=14, severity=1), "feed", 409, error="stale_time")
        self.assertEqual(self.call("/summary")["day"], 15)
        for q in ("known=1", "as_of=2&known=1", "as_of=0&known=16", "as_of=1&known=",
                  "as_of=1&known=2&known=2", "as_of=1&known=2.0", "as_of=1&known=-3"):
            for route in ("/summary", "/exposures"):
                self.call(route + "?" + q, status=422)
        self.call("/deployments/d000?as_of=1&known=15", status=422)
        self.assertEqual(self.rows(1, 14), [])
        self.assertEqual(len(self.rows(1, 15)), 1)
        self.assertEqual(self.moves(16, 1), [])
        first = self.moves(17, 2)
        self.assertEqual({m["package"] for m in first}, {"app", "p"})
        # Failed work cannot advance the inventory. A partial success
        # removes the dependency from the remaining repair.
        self.assertEqual(self.moves(18, 2), first)
        self.scan(18, [installed("app", "2"), installed("p")])
        self.assertEqual([m["package"] for m in self.moves(19, 1)], ["p"])

    @unittest.skipUnless(os.environ.get("EXPOSURE_STAGE3_PORT"), "needs disposable stage 3")
    def test_migration(self):
        current = self.port
        self.port = int(os.environ["EXPOSURE_STAGE3_PORT"])
        self.call("/_test/reset", common.setup_data(), status=204)
        self.publish("p")
        writes = [("/advisories", dict(common.advisory("A", 90, upper="2"), ecosystem="heron"),
                   "feed", 201, "pub"), (SCAN, dict(day=1, packages=[installed("p")]),
                   "scanner", 200, "scan"), (FLAG, dict(day=2), "feed", 200, "flag"),
                  (CHANGE, dict(day=9, criticality=4), "ops", 200, "change"),
                  (SCAN, dict(day=4, packages=[]), "scanner", 409, "old")]
        replies = [self.call(*args) for args in writes]
        backup = self.call("/_test/export")
        self.port = current
        self.call("/_test/import", backup, status=204)
        self.call(AMEND, {"day": 11, "severity": 55}, "feed")
        self.transfer()
        self.assertEqual([self.call(*args) for args in writes], replies)
        self.assertNotIn("amended_day", replies[0]["advisory"])
        self.assertEqual(self.call("/advisories/A")["advisory"]["amended_day"], 11)
        self.call("/summary?as_of=2&known=8", status=422)
        self.assertEqual(self.call("/summary?as_of=2&known=9")["risk"], 4500)
        self.call(SCAN, dict(day=8, packages=[]), "scanner", 409, error="stale_time")
        self.scan(9, [])
        self.assertEqual(self.rows(9, 9)[0]["fix_by"], 8)
        self.assertEqual(self.rows(9), [])


class TimelineCases(unittest.TestCase):
    def test_compare_literal_replay(self):
        """Independently fold each accepted prefix in event order."""
        from fleet import Fleet
        from validation import request
        rng = Random(163)
        fleet = Fleet(common.setup_data())
        log = []

        def write(action, name, data):
            request(action, data, "heron")
            _, reply = fleet.prepare("feed" if action != "scan" else "scanner", action, name, data)
            detail = data.get("packages") if action == "scan" else None
            fleet.apply(action, data["day"], reply, detail)
            log.append((data["day"], len(log), fleet.day, action, data))

        for i in range(1, 5):
            write("release", None, dict(installed("p", str(i)), day=0))
        write("publish", None, dict(common.advisory("A", 90, upper="3"), ecosystem="heron"))
        for day in range(1, 42):
            write("amend", "A", dict(day=day, severity=rng.randrange(101)))
            for _ in range(5):
                if rng.randrange(4):
                    when = rng.randint(max(0, day - 14), day)
                    v = rng.randint(0, 4)
                    write("scan", "d000", dict(day=when, packages=[installed("p", str(v))] if v else []))
                else:
                    write("amend", "A", dict(day=day, ranges=interval(None, str(rng.randint(1, 5)))))
        ordered = sorted(log)
        for day in range(42):
            for known in range(day, 42):
                opened = version = None
                limit = 3
                severity = 90
                for date, _, received, action, data in ordered:
                    if date > day or received > known:
                        continue
                    if action == "scan":
                        version = int(data["packages"][0]["version"]) if data["packages"] else None
                    if action == "amend":
                        if "ranges" in data:
                            limit = int(data["ranges"][0]["fixed"])
                        severity = data.get("severity", severity)
                    if version is None or version >= limit:
                        opened = None
                    elif opened is None:
                        opened = date
                query = f"as_of={day}&known={known}"
                rows = fleet.read("ops", "exposures", None, query)["exposures"]
                expected = 0
                if opened is None:
                    self.assertEqual(rows, [], query)
                else:
                    grace = 180 if severity < 40 else 90 if severity < 70 else 30 if severity < 90 else 7
                    row, = rows
                    self.assertEqual((row["opened_day"], row["version"], row["fix_by"]),
                                     (opened, str(version), opened + grace), query)
                    expected = severity * (25 if day > opened + grace else 5)
                self.assertEqual(fleet.read("ops", "summary", None, query)["risk"], expected, query)

    @unittest.skipUnless(os.environ.get("EXPOSURE_RETRO"), "optional long history and corrections")
    def test_full_history(self):
        from fleet import Fleet
        from planning import plan
        fleet = Fleet(common.setup_data(300))
        names = [f"p{i:02}" for i in range(30)]
        for pkg in names:
            for v in range(1, 101):
                fleet.catalog.release(installed(pkg, str(v)))
            for a in range(20):
                ad = dict(common.advisory(f"{pkg}.{a}", 90, upper="99"), package=pkg,
                          ecosystem="heron", published_day=0, exploited_day=None)
                fleet.apply("publish", 0, {"advisory": ad}, None)
        for day in range(180):
            items = [installed(p, str(day % 10 + 1)) for p in names]
            for dep in fleet.deployments.values():
                record = dict(dep.record, packages=items, last_scan_day=day)
                fleet.apply("scan", day, {"deployment": record}, None)
        times = []
        for dep in fleet.deployments.values():
            start = monotonic()
            fleet.apply("scan", 165, {"deployment": dep.record}, [])
            times.append(monotonic() - start)
        latency = {}
        for query, risk in [("as_of=165&known=178", 405000000), ("as_of=165", 0),
                            ("as_of=166", 81000000), ("as_of=179", 405000000)]:
            start = monotonic()
            summary = fleet.read("ops", "summary", None, query)
            latency[query] = monotonic() - start
            self.assertEqual(summary["risk"], risk)
        start = monotonic()
        self.assertEqual(len(plan(fleet, 179, 30)), 9000)
        latency["plan"] = monotonic() - start
        print({"correction_max": max(times), "correction_median": sorted(times)[150], **latency})
        self.assertLess(max(max(times), max(latency.values())), 1)
