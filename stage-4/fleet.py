"""Domain transitions. Prepare the exact reply before publishing any change."""

from bisect import bisect_right
import re
from urllib.parse import parse_qsl

from inventory import Catalog, Deployment
from planning import plan
from versions import ECOSYSTEMS, code, package
from validation import ID, Error, conflict, found, require


ROLES = {
    "accept": ("team", "ops"), "amend": ("feed",), "withdraw": ("feed",),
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
        self.floor = 0
        self.knowledge_floor = 0
        self.summaries = {}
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
        elif action in ("advisory", "flag", "amend", "withdraw"):
            found(name in self.catalog.index)

    def advisory(self, name):
        return self.catalog.advisories[self.catalog.index[name]]

    def arguments(self, query):
        try:
            pairs = parse_qsl(query, keep_blank_values=True, errors="strict")
        except ValueError:
            raise Error() from None
        args = dict(pairs)
        require(len(args) == len(pairs))
        return args

    def as_of(self, args):
        if "as_of" not in args:
            return self.day
        value = args["as_of"]
        require(re.fullmatch("[0-9]+", value))
        day = int(value)
        require(self.floor <= day <= self.day)
        return day

    def known(self, args, day):
        if "known" not in args:
            return self.day
        value = args["known"]
        require("as_of" in args and re.fullmatch("[0-9]+", value))
        known = int(value)
        require(max(self.knowledge_floor, day) <= known <= self.day)
        return known

    def page(self, caller, args):
        require(args.keys() <= {"deployment_id", "limit", "after", "ecosystem", "as_of", "known"})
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
        as_of = self.as_of(args)
        known = self.known(args, as_of)
        rates, flags = self.catalog.risk_at(as_of, known)
        rows = []
        for name in names:
            if name < lower or not self.visible(caller, name):
                continue
            dep = self.deployments[name].at(as_of, known)
            if eco and not (dep.mask & self.catalog.by_eco[eco]):
                continue
            ordered = dep.ordered(self.catalog, eco)
            start = bisect_right(ordered, (last, len(self.catalog.advisories))) if name == lower else 0
            for pos in range(start, len(ordered)):
                if len(rows) == limit:
                    return {"exposures": rows, "has_more": True}
                _, i, day = ordered[pos]
                rows.append(dep.exposure(self.catalog, i, day, as_of, rates, flags))
        return {"exposures": rows, "has_more": False}

    def read(self, caller, action, name, query):
        if action == "advisory":
            return {"advisory": self.advisory(name)}
        args = self.arguments(query)
        if action == "exposures":
            return self.page(caller, args)
        if action == "deployment":
            require(args.keys() <= {"as_of"})
            dep = self.deployments[name].at(self.as_of(args), self.day, packages=True)
            return {"deployment": dep.record}
        require(args.keys() <= {"as_of", "known"})
        day = self.as_of(args)
        known = self.known(args, day)
        key = day, known
        if key in self.summaries:
            return self.summaries[key]
        total = overdue = exploited = risk = 0
        rates, flagged = self.catalog.risk_at(day, known)
        for dep in self.deployments.values():
            count, late, flags, weight = dep.at(day, known).totals(rates, day, flagged)
            total += count
            overdue += late
            exploited += flags
            risk += weight
        result = {"day": day, "open_exposures": total, "overdue": overdue,
                  "exploited_open": exploited, "risk": risk}
        if len(self.summaries) >= 180:
            del self.summaries[next(iter(self.summaries))]
        self.summaries[key] = result
        return result

    def prepare(self, caller, action, name, data):
        day = data["day"]
        floor = max(self.knowledge_floor, self.day - 14) if action == "scan" else self.day
        if day < floor:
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
        if action == "accept":
            target = data["deployment_id"]
            found(self.visible(caller, target))
            i = catalog.index.get(data["advisory_id"])
            if i is None or not self.deployments[target].mask & (1 << i):
                conflict("not_exposed")
            item = dict(data)
            item["from"] = item.pop("day")
            return 201, {"acceptance": item}
        if action == "publish":
            if data["advisory_id"] in catalog.index:
                conflict("already_exists")
            result = dict(data, published_day=day, exploited_day=None,
                          amended_day=None, withdrawn_day=None)
            del result["day"]
            return 201, {"advisory": result}
        if action in ("flag", "amend", "withdraw"):
            old = self.advisory(name)
            if old["withdrawn_day"] is not None:
                conflict("withdrawn")
            if action == "withdraw":
                return 200, {"advisory": dict(old, withdrawn_day=day)}
            if action == "amend":
                item = {**old, **data}
                item["amended_day"] = item.pop("day")
                return 200, {"advisory": item}
            if old["exploited_day"] is not None:
                conflict("already_exploited")
            since = data.get("since", day)
            if since < old["published_day"]:
                conflict("before_publication")
            return 200, {"advisory": dict(old, exploited_day=since)}
        if action == "scan":
            for p in data["packages"]:
                if code(p["ecosystem"], p["version"]) not in catalog.versions.get(package(p), {}):
                    conflict("unknown_release")
            record = self.deployments[name].record
            if record["last_scan_day"] is None or record["last_scan_day"] <= day:
                record = dict(record, packages=sorted(data["packages"], key=package), last_scan_day=day)
            return 200, {"deployment": record}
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

    def apply(self, action, day, result, detail):
        """Install a committed success. Restoration never re-runs the planner."""
        self.day = max(self.day, day)
        # A correction can propagate for the entire remaining history.
        # Previously closed knowledge days cannot receive any new facts.
        if self.summaries and action in ("publish", "amend", "withdraw", "flag",
                                         "scan", "change", "accept"):
            self.summaries = {k: v for k, v in self.summaries.items() if k[1] < self.day}
        catalog = self.catalog
        if action == "release":
            catalog.release(result["release"])
        elif action == "yank":
            item = result["yank"]
            catalog.yanked[package(item)].add(code(item["ecosystem"], item["version"]))
        elif action == "freeze":
            item = result["freeze"]
            self.deployments[item["deployment_id"]].freeze(item["from"], item["until"])
        elif action == "accept":
            item = result["acceptance"]
            dep = self.deployments[item["deployment_id"]]
            dep.acceptances.add(catalog.index[item["advisory_id"]], day, item["until"])
        elif action in ("publish", "amend", "withdraw"):
            ad = result["advisory"]
            if action == "publish":
                bit = catalog.publish(ad)
            else:
                i = catalog.index[ad["advisory_id"]]
                if not catalog.revise(i, ad, day):
                    return
                bit = 1 << i
            pkg = package(ad)
            versions = catalog.versions[pkg]
            for dep in self.deployments.values():
                dep.coverage(day, bit, versions.get(dep.runs.get(pkg), 0) & bit)
        elif action == "flag":
            ad = result["advisory"]
            i = catalog.index[ad["advisory_id"]]
            catalog.advisories[i] = ad
            catalog.flag(i, day)
        elif action in ("scan", "change"):
            record = result["deployment"]
            dep = self.deployments[record["deployment_id"]]
            if action == "scan":
                dep.scan(catalog, record, day, self.day, detail)
            else:
                dep.change(day, record)
        elif action == "token":
            self.rotate(owner(result["token"]), detail)
        elif action == "plan":
            self.last_plan = day
            # A subsequent plan can only run on a later day. Until a
            # different version is observed, these attempts are unresolved.
            for move in result["plan"]["upgrades"]:
                dep = self.deployments[move["deployment_id"]]
                pkg = move.get("ecosystem", "plain"), move["package"]
                dep.attempts[pkg] = dep.attempts.get(pkg, 0) + 1
