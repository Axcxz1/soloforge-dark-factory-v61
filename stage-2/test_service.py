"""Optional isolated HTTP regressions. No production database is used."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from itertools import count
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest


def setup_data(n=1):
    return {"feed_token": "feed", "scanner_token": "scanner", "ops_token": "ops",
            "teams": [{"team_id": "t", "token": "one"}, {"team_id": "s", "token": "two"}],
            "deployments": [{"deployment_id": f"d{i:03}", "team_id": "t",
                             "criticality": 5, "windows": list(range(7))} for i in range(n)]}


def release(v, pkg="p"):
    return {"package": pkg, "version": f"{v}.0.0"}


def advisory(aid, severity, lower=None, upper=None):
    return {"advisory_id": aid, "package": "p", "severity": severity,
            "likelihood": 0, "ranges": [{"introduced": lower, "fixed": upper}], "day": 0}


class Api(unittest.TestCase):
    def setUp(self):
        self.keys = count()
        self.new_instance()
        self.call("/_test/reset", setup_data(), status=204)

    def new_instance(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = tmp.name
        self.start()

    def start(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        app = Path(__file__).resolve().with_name("app.py")
        self.proc = subprocess.Popen([sys.executable, "-B", "-u", str(app)],
                                     cwd=self.directory, env=dict(os.environ, PORT=str(self.port)))
        self.addCleanup(self.stop, self.proc)
        for _ in range(600):
            try:
                self.call("/health")
                return
            except ConnectionRefusedError:
                time.sleep(0.1)
        self.fail("startup timeout")

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait()

    def call(self, path, body=None, token="ops", status=200, key=None, error=None):
        headers = {"Authorization": "Bearer " + token}
        if key is None:
            key = str(next(self.keys))
        if key:
            headers["Idempotency-Key"] = key
        conn = HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            data = None if body is None else json.dumps(body).encode()
            conn.request("POST" if data is not None else "GET", path, data, headers)
            response = conn.getresponse()
            raw = response.read()
            self.assertIn(response.status, status if isinstance(status, tuple) else (status,), path)
            value = json.loads(raw) if raw else None
            if error:
                self.assertEqual(value["error"]["code"], error)
            return value
        finally:
            conn.close()

    def test_order_retry_recovery_and_transfer(self):
        path = "/deployments/d000/scans"
        scan = {"packages": [release(1)], "day": 2}
        self.call(path, scan, "scanner", 409, "rejected", "unknown_release")
        self.call("/releases", dict(release(1), day=1), "feed", 201)
        first = self.call(path, scan, "scanner", 200, "saved")
        self.call("/tokens", {"role": "scanner", "token": "new", "day": 3})
        self.call(path, {}, "scanner", 401)
        self.call("/deployments/z/scans", {}, "one", 403)
        self.call("/deployments/z/scans", {}, "new", 404)
        self.call(path, {}, "new", 422, "saved")
        self.call(path, dict(scan, day=1), "new", 409, "saved", "idempotency_key_reuse")
        self.call(path, dict(scan, day=1), "new", 409, "old", "stale_time")
        self.call(path, {"day": 3, "packages": []}, "new")
        self.stop(self.proc)
        self.start()
        backup = self.call("/_test/export")
        for restored in (False, True):
            if restored:
                self.new_instance()
                self.call("/_test/import", backup, status=204)
            self.assertEqual(first, self.call(path, scan, "new", key="saved"))
            self.call(path, scan, "new", 409, "rejected", "unknown_release")
            self.call("/tokens", {"role": "feed", "token": "scanner", "day": 3},
                      "ops", 409, error="token_taken")
            self.call("/_test/import", dict(backup, data=backup["data"] + "A"), status=422)
            self.assertEqual(self.call("/summary")["day"], 3)
            self.assertEqual(self.call("/deployments/d000")["deployment"]["packages"], [])

    def test_boundaries(self):
        self.call("/deployments/d000", token="two", status=404)
        self.call("/exposures?deployment_id=d000", token="two", status=404)
        self.call("/exposures?after=x/y/z", status=422)
        for v in ("01.0.0", "1.2", "1.2.3\n", "1000000000.0.0"):
            self.call("/releases", {"day": 0, "package": "p", "version": v}, "feed", 422)
        for v in (1, 2, 10):
            self.call("/releases", dict(release(v), day=0), "feed", 201)
        path = "/deployments/d000/scans"
        self.call(path, {"day": 0, "packages": [release(1)]}, "scanner")
        for aid in ("b", "a"):
            self.call("/advisories", advisory(aid, 90, upper="10.0.0"), "feed", 201)
        self.call("/advisories/a/exploited", {"day": 0}, "feed")
        self.call(path, {"day": 7, "packages": [release(2)]}, "scanner")
        self.assertEqual(self.call("/summary")["risk"], 5 * 90 * 11)
        self.call("/deployments/d000/changes", {"day": 8, "criticality": 2})
        self.assertEqual(self.call("/summary")["risk"], 2 * 90 * 11 * 5)
        page = self.call("/exposures?limit=1", token="one")
        self.assertTrue(page["has_more"])
        self.assertEqual(page["exposures"][0]["fix_by"], 7)
        self.assertEqual(self.call("/exposures?after=d000%2Fa")["exposures"][0]["advisory_id"], "b")
        choice = self.call("/plans", {"day": 8, "slots": 2}, status=201)["plan"]["upgrades"]
        self.assertEqual(choice, [dict(release(10), deployment_id="d000", ecosystem="plain")])
        self.assertEqual(self.call("/summary")["open_exposures"], 2)
        self.call(path, {"day": 8, "packages": []}, "scanner")
        self.call(path, {"day": 8, "packages": [release(1)]}, "scanner")
        self.assertEqual(self.call("/exposures")["exposures"][0]["fix_by"], 15)

    def test_versions(self):
        from versions import code
        ordered = {
            "plain": ["1.9.1", "1.10.0", "999999999.9.9"],
            "wren": ["1.0.0-A", "1.0.0-a", "1.0.0-a.a", "1.0.0-a.1",
                     "1.0.0-z", "1.0.0-0", "1.0.0-10", "1.0.0"],
            "heron": ["1.dev99", "1.0a1", "1b0", "1rc2", "1rc12", "1",
                      "1.0.post0", "1.0.0.0.1", "1!0"],
            "crane": ["0~~", "0~", "0", "0-A", "0-a", "0A", "0a", "0a9",
                      "0a10", "0.", "0+", "1-~", "1", "1-1", "1-2", "1-10", "1:0"],
        }
        for eco, seq in ordered.items():
            keys = [code(eco, s) for s in seq]
            self.assertEqual(keys, sorted(set(keys)), eco)
        for eco, a, b in (("crane", "1a-01~rc", "0:001a0-1~rc0"),
                          ("crane", "1.0002", "01.2-00"),
                          ("heron", "1", "0!1.0.0.0.0"),
                          ("wren", "1.0.0-a+001", "1.0.0-a+one")):
            self.assertEqual(code(eco, a), code(eco, b))
            ad = dict(advisory(eco, 40, a, b), ecosystem=eco)
            self.call("/advisories", ad, "feed", 422)
        invalid = {"plain": ["1", "1.2.0+x", "1.0.0\n"],
                   "heron": ["1.01", "1.2.3.4.5.6", "1post3", "1a1.post1", "01!1", "1rc"],
                   "wren": ["1.2.3-01", "1.2.3-1234567890", "1.2.3+", "1.2.3+..", "1.2.3-" + "a"*59],
                   "crane": ["a", "1-", "1--2", "1-0123456789", "00:1", "1_0", "1:1:1"],
                   "other": ["1.2.3"]}
        for eco, values in invalid.items():
            for v in values:
                self.call("/releases", dict(ecosystem=eco, package="p", version=v, day=0), "feed", 422)
        self.call("/releases", dict(ecosystem="wren", package="p", version="1.2.3-"+"a"*58,
                                    day=0), "feed", 201)

    def test_alias_yank_freeze_and_restart(self):
        self.call("/_test/reset", setup_data(4), status=204)
        run = dict(package="p", ecosystem="heron", version="1.0")
        new = dict(run, version="2.0")
        yank = dict(new, day=0, version="0!2")
        self.call("/yanks", yank, "feed", 409, "before", "unknown_release")
        for v in ("1", "2.0", "3"):
            self.call("/releases", dict(run, version=v, day=0), "feed", 201)
        self.call("/releases", yank, "feed", 409, error="already_released")
        self.assertEqual(self.call("/yanks", yank, "feed", key="done")["yank"], dict(new, day=0))
        self.call("/yanks", dict(new, day=0), "feed", 409, error="already_yanked")
        self.call("/advisories", dict(advisory("A", 93, upper="3"), ecosystem="heron"), "feed", 201)
        for i in range(4):
            self.call(f"/deployments/d{i:03}/scans", {"day": 0, "packages": [run]}, "scanner")
        self.call("/deployments/d000/scans", {"day": 1, "packages": [dict(new, version="2")]}, "scanner")
        freeze = {"deployment_id": "d003", "from": 3, "until": 4, "day": 1}
        self.call("/freezes", freeze, "two", 404)
        self.call("/freezes", freeze, "feed", 403)
        self.call("/freezes", dict(freeze, until=2), "one", 422)
        self.call("/freezes", freeze, "one", 201, "block")
        self.call("/freezes", dict(freeze, **{"from": 1, "until": 2}), "ops", 201)
        self.call("/tokens", {"day": 1, "team_id": "t", "token": "changed"})
        self.stop(self.proc)
        self.start()
        backup = self.call("/_test/export")
        self.new_instance()
        self.call("/_test/import", backup, status=204)
        self.call("/yanks", yank, "feed", 409, "before", "unknown_release")
        self.call("/yanks", yank, "feed", 200, "done")
        self.call("/freezes", freeze, "changed", 201, "block")
        exposure = self.call("/exposures")["exposures"][0]
        self.assertEqual((exposure["version"], exposure["opened_day"]), ("2", 0))
        for day, expected in [(1, 3), (3, 3), (4, 3), (5, 4)]:
            moves = self.call("/plans", {"day": day, "slots": 1}, status=201)["plan"]["upgrades"]
            self.assertEqual({m["deployment_id"] for m in moves}, {f"d{i:03}" for i in range(expected)})
            self.assertTrue(all(m["version"] == "3" and m["ecosystem"] == "heron" for m in moves))
            self.assertEqual(len(moves), expected)
        self.assertEqual(self.call("/summary")["open_exposures"], 4)

    def test_mixed_packages_and_filtered_page(self):
        items = []
        for eco, v, alias, hi in (("wren", "1.0.0+build", "1.0.0+scan", "1.0.1"),
                                  ("plain", "1.0.0", "1.0.0", "1.0.1"),
                                  ("crane", "1.00", "1.0-000", "1.0+"),
                                  ("heron", "1.0", "1", "1.post0")):
            p = dict(package="p", ecosystem=eco, version=v)
            for version in (v, hi):
                self.call("/releases", dict(p, version=version, day=0), "feed", 201)
            items.append(dict(p, version=alias))
            for n in range(2):
                self.call("/advisories", dict(advisory(f"{n}.{eco}", 82, lower=v, upper=hi),
                                               ecosystem=eco), "feed", 201)
        path = "/deployments/d000/scans"
        self.call(path, {"packages": items + [release(1)], "day": 0}, "scanner", 422)
        data = self.call(path, {"packages": items, "day": 0}, "scanner")
        self.assertEqual(data["deployment"]["packages"], sorted(items, key=lambda p: p["ecosystem"]))
        self.call("/exposures?ecosystem=", status=422)
        self.call("/exposures?ecosystem=other", status=422)
        query = "/exposures?ecosystem=wren&limit=1"
        first = self.call(query)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["exposures"][0]["version"], "1.0.0+scan")
        last = self.call(query + "&after=d000/0.wren", token="one")
        self.assertEqual([r["advisory_id"] for r in last["exposures"]], ["1.wren"])
        self.assertFalse(last["has_more"])
        self.assertEqual(self.call("/exposures?ecosystem=wren", token="two")["exposures"], [])
        moves = self.call("/plans", dict(day=0, slots=40), status=201)["plan"]["upgrades"]
        self.assertEqual(len(moves), 4)
        self.assertEqual({m["ecosystem"] for m in moves}, {"heron", "crane", "wren", "plain"})

    def test_dashboard_document(self):
        conn = HTTPConnection("127.0.0.1", self.port)
        try:
            conn.request("GET", "/dashboard")
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn("text/html", response.getheader("Content-Type"))
            html = response.read().decode()
        finally:
            conn.close()
        for name in ("dashboard-token", "dashboard-open", "dashboard-error", "dashboard-refresh",
                     "summary-day", "summary-open-exposures", "summary-overdue",
                     "summary-exploited-open", "summary-risk", "exposures-ecosystem", "exposures"):
            self.assertIn(f'data-testid="{name}"', html)
        self.assertNotIn("https://", html)
        self.assertNotIn("http://", html)

    @unittest.skipUnless(os.environ.get("EXPOSURE_STAGE1_PORT"), "needs disposable stage 1")
    def test_stage1_transfer(self):
        # This port must point to an isolated, expendable earlier service.
        target = self.port
        self.port = int(os.environ["EXPOSURE_STAGE1_PORT"])
        self.call("/_test/reset", setup_data(), status=204)
        scan = {"packages": [release(1)], "day": 1}
        writes = [
            ("/deployments/d000/scans", scan, "scanner", 409, "refused"),
            ("/releases", dict(release(1), day=0), "feed", 201, "r1"),
            ("/releases", dict(release(2), day=0), "feed", 201, "r2"),
            ("/advisories", advisory("A", 98, upper="2.0.0"), "feed", 201, "published"),
            ("/deployments/d000/scans", scan, "scanner", 200, "saved"),
            ("/advisories/A/exploited", {"day": 2}, "feed", 200, "flag"),
            ("/deployments/d000/changes", {"day": 3, "criticality": 2}, "ops", 200, "change"),
            ("/tokens", {"day": 3, "role": "feed", "token": "rotated"}, "ops", 200, "rotate"),
            ("/plans", {"day": 10, "slots": 1}, "ops", 201, "plan"),
        ]
        replies = [self.call(*args) for args in writes]
        backup = self.call("/_test/export")
        self.port = target
        self.call("/_test/import", backup, status=204)
        self.stop(self.proc)
        self.start()
        again = self.call("/_test/export")
        self.new_instance()
        self.call("/_test/import", again, status=204)
        for args, reply in zip(writes, replies):
            path, data, token, status, key = args
            caller = "rotated" if token == "feed" else token
            self.assertEqual(self.call(path, data, caller, status, key), reply)
        self.assertEqual(self.call("/summary"), dict(day=10, risk=9800, open_exposures=1,
                                                     exploited_open=1, overdue=1))
        self.assertEqual(self.call("/advisories/A")["advisory"]["ecosystem"], "plain")
        live = self.call("/deployments/d000")["deployment"]["packages"]
        self.assertEqual(live, [dict(release(1), ecosystem="plain")])
        self.call("/plans", dict(day=10, slots=1), status=409, error="already_planned")
        self.call("/yanks", dict(release(2), day=11), "rotated")
        self.assertEqual(self.call("/plans", dict(day=11, slots=1), status=201)["plan"]["upgrades"], [])

    def test_slot_value_and_avoidance(self):
        # Three smaller fixes buy more relief in a single shared slot.
        self.call("/_test/reset", setup_data(3), status=204)
        shared = dict(ecosystem="heron", package="p", version="1")
        for v in range(1, 4):
            self.call("/releases", dict(release(v), day=0), "feed", 201)
            self.call("/releases", dict(shared, version=str(v), day=0), "feed", 201)
        self.call("/advisories", advisory("single", 90, upper="2.0.0"), "feed", 201)
        self.call("/advisories", dict(advisory("group", 40, upper="2"), ecosystem="heron"), "feed", 201)
        self.call("/advisories", dict(advisory("trap", 99, lower="3"), ecosystem="heron"), "feed", 201)
        for i in range(3):
            packages = [shared] if i else [shared, release(1)]
            self.call(f"/deployments/d{i:03}/scans", dict(day=0, packages=packages), "scanner")
        moves = self.call("/plans", dict(day=0, slots=1), status=201)["plan"]["upgrades"]
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(m["version"] == "2" and m["ecosystem"] == "heron" for m in moves))

    def test_newest_safe_release_and_mandatory_harmful_move(self):
        for v in (1, 2, 3, 4):
            self.call("/releases", dict(release(v), day=0), "feed", 201)
        self.call("/advisories", advisory("present", 40, upper="2.0.0"), "feed", 201)
        self.call("/advisories", advisory("new", 99, lower="4.0.0"), "feed", 201)
        self.call("/deployments/d000/scans", dict(day=0, packages=[release(1)]), "scanner")
        for day, v in enumerate((3, 2, 4)):
            if day:
                self.call("/yanks", dict(release(4 - day), day=day), "feed")
            moves = self.call("/plans", dict(day=day, slots=5), status=201)["plan"]["upgrades"]
            self.assertEqual([item["version"] for item in moves], [f"{v}.0.0"])
        self.assertEqual(self.call("/exposures")["exposures"][0]["version"], "1.0.0")

    def test_concurrent(self):
        def duplicate(_):
            return self.call("/releases", dict(release(1), day=0), "feed", 201, "same")

        def compete(i):
            answer = self.call("/plans", {"day": 1, "slots": 1}, "ops", (201, 409), str(i))
            if "error" in answer:
                self.assertEqual(answer["error"]["code"], "already_planned")
            return answer

        with ThreadPoolExecutor(50) as pool:
            answers = list(pool.map(duplicate, range(50)))
            self.assertTrue(all(v == answers[0] for v in answers))
            plans = list(pool.map(compete, range(50)))
            self.assertEqual(sum("plan" in v for v in plans), 1)

    @unittest.skipUnless(os.environ.get("EXPOSURE_DENSE"), "optional distinct-profile run")
    def test_dense(self):
        from threading import Barrier

        self.call("/_test/reset", setup_data(300), status=204)
        p = dict(ecosystem="heron", package="dense")
        for i in range(3000):
            self.call("/releases", dict(p, version=str(i), day=0), "feed", 201)
        for i in range(600):
            start = i % 300
            pairs = [(start, start + 300)]
            for k in range(9):
                left = 600 + 260 * k + (i * 37) % 170
                pairs.append((left, left + 90))
            ranges = [{"introduced": str(a), "fixed": str(b)} for a, b in pairs]
            self.call("/advisories", dict(p, advisory_id=f"a{i}", ranges=ranges, day=0,
                                          severity=90, likelihood=500), "feed", 201)
        for i in range(300):
            scan = dict(day=0, packages=[dict(p, version=f"{i}.0")])
            self.call(f"/deployments/d{i:03}/scans", scan, "scanner")
        self.call("/yanks", dict(p, version="2999.0", day=9), "feed")
        gate = Barrier(50)

        def compete(i):
            gate.wait(timeout=15)
            start = time.monotonic()
            if i == 0:
                moves = self.call("/plans", dict(day=9, slots=1), status=201)["plan"]["upgrades"]
                self.assertEqual(len(moves), 300)
                self.assertEqual({m["version"] for m in moves}, {"2998"})
            elif i % 2:
                self.assertEqual(self.call("/summary")["open_exposures"], 90300)
            else:
                page = self.call("/exposures?ecosystem=heron&limit=500")
                self.assertEqual(len(page["exposures"]), 500)
            return time.monotonic() - start

        with ThreadPoolExecutor(50) as pool:
            elapsed = list(pool.map(compete, range(50)))
        print("seconds", {"plan": elapsed[0], "median": sorted(elapsed)[25], "max": max(elapsed)})
        self.assertLess(max(elapsed), 1)

    @unittest.skipUnless(os.environ.get("EXPOSURE_STRESS"), "optional full-volume run")
    def test_volume(self):
        self.call("/_test/reset", setup_data(300), status=204)
        for v in range(2901):
            self.call("/releases", dict(release(v), day=0), "feed", 201)
        for v in range(99):
            self.call("/releases", dict(release(1, "q" + str(v)), day=0), "feed", 201)
        for i in range(600):
            ad = advisory(str(i), 100, upper=f"{2300 + i}.0.0")
            self.call("/advisories", ad, "feed", 201)
            self.call(f"/advisories/{i}/exploited", {"day": 0}, "feed")
        times = []
        for day in range(180):
            packages = [release(day)] + [release(1, "q" + str(i)) for i in range(29)]
            for i in range(300):
                self.call(f"/deployments/d{i:03}/scans", {"day": day, "packages": packages}, "scanner")
            start = time.monotonic()
            self.call("/plans", {"day": day, "slots": 1000}, status=201)
            times.append(time.monotonic() - start)
        self.assertEqual(self.call("/summary")["risk"], 4_500_000_000)
        start = time.monotonic()
        backup = self.call("/_test/export")
        exported = time.monotonic()
        self.call("/_test/import", backup, status=204)
        print("seconds", {"plan_median": sorted(times)[90], "plan_max": max(times),
                          "export": exported - start, "import": time.monotonic() - exported})
        self.assertEqual(self.call("/summary")["risk"], 4_500_000_000)


if __name__ == "__main__":
    unittest.main()
