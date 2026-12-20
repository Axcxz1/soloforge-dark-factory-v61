"""Domain transitions. Prepare the exact reply before publishing any change."""

from bisect import bisect_right
import re
from urllib.parse import parse_qsl

from inventory import Catalog, Deployment
from planning import plan
from versions import ECOSYSTEMS, code, package
from validation import ID, Error, conflict, found, require


ROLES = {
    "yank": ("feed",), "freeze": ("team", "ops"),
    "release": ("feed",), "publish": ("feed",), "flag": ("feed",),
    "scan": ("scanner",), "change": ("ops",), "token": ("ops",), "plan": ("ops",),
    "deployment": ("ops", "team"), "exposures": ("ops", "team"),
    "summary": ("ops",), "advisory": ("ops",),
}


def owner(data):
    return data["role"] if "role" in data else "team:" + data["team_id"]


class Fleet:
    def __init__(self, config=None):
        self.day = 0
        self.last_plan = None
        self.catalog = Catalog()
        self.deployments = {}
        self.tokens = {}
        self.callers = {}
        self.used = set()
        if config is not None:
            for role in ("feed", "scanner", "ops"):
                self.rotate(role, config[role + "_token"])
            for item in config["teams"]:
                self.rotate(owner(item), item["token"])
            for item in config["deployments"]:
                self.deployments[item["deployment_id"]] = Deployment(item)
        self.names = sorted(self.deployments)

    def rotate(self, caller, token):
        if caller in self.tokens:
            del self.callers[self.tokens[caller]]
        self.tokens[caller] = token
        self.callers[token] = caller
        self.used.add(token)

    def identify(self, header):
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or token not in self.callers:
            raise Error(401, "unauthenticated")
        return self.callers[token]

    def visible(self, caller, name):
        dep = self.deployments.get(name)
        return dep is not None and (not caller.startswith("team:") or
                                    caller == "team:" + dep.record["team_id"])

    def authorize(self, caller, action, name):
        found(action in ROLES)
        if caller.partition(":")[0] not in ROLES[action]:
            raise Error(403, "forbidden")
        if action in ("deployment", "scan", "change"):
            found(self.visible(caller, name))
        elif action in ("advisory", "flag"):
            found(name in self.catalog.index)

    def page(self, caller, query):
        try:
            pairs = parse_qsl(query, keep_blank_values=True, errors="strict")
        except ValueError:
            raise Error() from None
        args = dict(pairs)
        require(len(args) == len(pairs) and args.keys() <= {"deployment_id", "limit", "after", "ecosystem"})
        names = self.names
        if "deployment_id" in args:
            name = args["deployment_id"]
            found(self.visible(caller, name))
            names = [name]
        eco = args.get("ecosystem")
        require(eco is None or eco in ECOSYSTEMS)
        limit = args.get("limit", "100")
        require(re.fullmatch("[0-9]+", limit))
        limit = int(limit)
        require(1 <= limit <= 500)
        lower = last = ""
        if "after" in args:
            lower, _, last = args["after"].partition("/")
            require(ID.fullmatch(lower) and ID.fullmatch(last))
        rows = []
        for name in names:
            if name < lower or not self.visible(caller, name):
                continue
            dep = self.deployments[name]
            if eco and not (dep.mask & self.catalog.by_eco[eco]):
                continue
            ordered = dep.ordered(self.catalog, eco)
            start = bisect_right(ordered, (last, len(self.catalog.advisories))) if name == lower else 0
            for pos in range(start, len(ordered)):
                if len(rows) == limit:
                    return {"exposures": rows, "has_more": True}
                _, i, day = ordered[pos]
                rows.append(dep.exposure(self.catalog, i, day, self.day))
        return {"exposures": rows, "has_more": False}

    def read(self, caller, action, name, query):
        if action == "deployment":
            return {"deployment": self.deployments[name].record}
        if action == "advisory":
            return {"advisory": self.catalog.advisories[self.catalog.index[name]]}
        if action == "exposures":
            return self.page(caller, query)
        total = overdue = exploited = risk = 0
        for dep in self.deployments.values():
            count, late, flags, weight = dep.totals(self.catalog, self.day)
            total += count
            overdue += late
            exploited += flags
            risk += weight
        return {"day": self.day, "open_exposures": total, "overdue": overdue,
                "exploited_open": exploited, "risk": risk}

    def prepare(self, caller, action, name, data):
        day = data["day"]
        if day < self.day:
            conflict("stale_time")
        catalog = self.catalog
        if action in ("release", "yank"):
            pkg = package(data)
            v = code(pkg[0], data["version"])
            spelling = catalog.releases.get(pkg, {}).get(v)
            if action == "release":
                if spelling is not None:
                    conflict("already_released")
                return 201, {"release": data}
            if spelling is None:
                conflict("unknown_release")
            if v in catalog.yanked.get(pkg, ()):
                conflict("already_yanked")
            return 200, {"yank": dict(data, version=spelling)}
        if action == "freeze":
            found(self.visible(caller, data["deployment_id"]))
            return 201, {"freeze": data}
        if action == "publish":
            if data["advisory_id"] in catalog.index:
                conflict("already_exists")
            result = dict(data, published_day=day, exploited_day=None)
            del result["day"]
            return 201, {"advisory": result}
        if action == "flag":
            old = catalog.advisories[catalog.index[name]]
            if old["exploited_day"] is not None:
                conflict("already_exploited")
            return 200, {"advisory": dict(old, exploited_day=day)}
        if action == "scan":
            for p in data["packages"]:
                if code(p["ecosystem"], p["version"]) not in catalog.versions.get(package(p), {}):
                    conflict("unknown_release")
            packages = sorted(data["packages"], key=package)
            return 200, {"deployment": dict(self.deployments[name].record,
                                            packages=packages, last_scan_day=day)}
        if action == "change":
            result = {**self.deployments[name].record, **data}
            del result["day"]
            return 200, {"deployment": result}
        if action == "token":
            found(owner(data) in self.tokens)
            if data["token"] in self.used:
                conflict("token_taken")
            return 200, {"token": {k: v for k, v in data.items() if k != "token"}}
        if action == "plan":
            if day == self.last_plan:
                conflict("already_planned")
            return 201, {"plan": dict(data, upgrades=plan(self, day, data["slots"]))}
        raise Error()

    def apply(self, action, day, result, token):
        """Install a committed success. Restoration never re-runs the planner."""
        self.day = day
        catalog = self.catalog
        if action == "release":
            catalog.release(result["release"])
        elif action == "yank":
            item = result["yank"]
            catalog.yanked[package(item)].add(code(item["ecosystem"], item["version"]))
        elif action == "freeze":
            item = result["freeze"]
            self.deployments[item["deployment_id"]].freeze(item["from"], item["until"])
        elif action == "publish":
            ad = result["advisory"]
            bit = catalog.publish(ad)
            pkg = package(ad)
            versions = catalog.versions[pkg]
            for dep in self.deployments.values():
                if versions.get(dep.runs.get(pkg), 0) & bit:
                    dep.add(day, bit)
        elif action == "flag":
            ad = result["advisory"]
            i = catalog.index[ad["advisory_id"]]
            catalog.advisories[i] = ad
            catalog.flag(i)
        elif action in ("scan", "change"):
            record = result["deployment"]
            dep = self.deployments[record["deployment_id"]]
            if action == "scan":
                dep.scan(catalog, record)
            else:
                dep.record = record
        elif action == "token":
            self.rotate(owner(result["token"]), token)
        elif action == "plan":
            self.last_plan = day
