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
        self.assertEqual(choice, [dict(release(10), deployment_id="d000")])
        self.assertEqual(self.call("/summary")["open_exposures"], 2)
        self.call(path, {"day": 8, "packages": []}, "scanner")
        self.call(path, {"day": 8, "packages": [release(1)]}, "scanner")
        self.assertEqual(self.call("/exposures")["exposures"][0]["fix_by"], 15)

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
