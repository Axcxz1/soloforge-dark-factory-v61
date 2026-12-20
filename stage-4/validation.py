"""Validate wire objects before looking at retry records or mutable state."""

import json
import re

from versions import ECOSYSTEMS, code, package

ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class Error(Exception):
    def __init__(self, status=422, code="validation_failed"):
        self.status = status
        self.code = code
        super().__init__(code)

    def response(self):
        return self.status, {"error": {"code": self.code, "message": self.code.replace("_", " ")}}


def require(ok):
    if not ok:
        raise Error()


def found(ok):
    if not ok:
        raise Error(404, "not_found")


def conflict(code):
    raise Error(409, code)


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def invalid_number(_):
    raise Error()


def decode(raw):
    # There are no floating point fields in the protocol.
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                          parse_float=invalid_number, parse_constant=invalid_number)
    except (ValueError, RecursionError):
        raise Error() from None


def encode(value, *, canonical=False):
    return json.dumps(value, separators=(",", ":"), sort_keys=canonical,
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def fields(obj, required, optional=""):
    must = set(required.split())
    require(type(obj) is dict and must <= obj.keys() <= must.union(optional.split()))


def integer(x, lo=0, hi=None):
    require(type(x) is int and x >= lo and (hi is None or x <= hi))


def string(s, pattern=None):
    require(type(s) is str and bool(s))
    if pattern:
        require(pattern.fullmatch(s))
    else:
        try:
            s.encode("utf-8")
        except UnicodeError:
            raise Error() from None


def array(seq, lo, hi):
    require(type(seq) is list and lo <= len(seq) <= hi)


def version(eco, value):
    require(type(value) is str)
    try:
        return code(eco, value)
    except ValueError:
        raise Error() from None


def component(item):
    string(item["package"], PACKAGE)
    eco = item.setdefault("ecosystem", "plain")
    require(eco in ECOSYSTEMS)
    return eco


def deployment_values(data):
    if "criticality" in data:
        integer(data["criticality"], 1, 5)
    if "windows" in data:
        days = data["windows"]
        array(days, 1, 7)
        for day in days:
            integer(day, 0, 6)
        require(len(days) == len(set(days)))


def reset(data):
    fields(data, "teams deployments feed_token scanner_token ops_token")
    array(data["teams"], 0, 20)
    array(data["deployments"], 0, 300)
    tokens = [data[k] for k in ("feed_token", "scanner_token", "ops_token")]
    teams = set()
    for team in data["teams"]:
        fields(team, "team_id token")
        string(team["team_id"], ID)
        require(team["team_id"] not in teams)
        teams.add(team["team_id"])
        tokens.append(team["token"])
    for token in tokens:
        string(token)
    require(len(set(tokens)) == len(tokens))

    deployments = set()
    for dep in data["deployments"]:
        fields(dep, "deployment_id team_id criticality windows")
        string(dep["deployment_id"], ID)
        string(dep["team_id"], ID)
        require(dep["team_id"] in teams and dep["deployment_id"] not in deployments)
        deployments.add(dep["deployment_id"])
        deployment_values(dep)


def bounds(eco, interval):
    fields(interval, "introduced fixed")
    lo, hi = interval["introduced"], interval["fixed"]
    left = version(eco, lo) if lo is not None else None
    right = version(eco, hi) if hi is not None else None
    if lo is not None and hi is not None:
        require(left < right)


def request(action, data, eco=None):
    require(type(data) is dict)
    integer(data.get("day"))
    if action in ("release", "yank"):
        fields(data, "day package version", "ecosystem requires" if action == "release" else "ecosystem")
        eco = component(data)
        version(eco, data["version"])
        if action == "release":
            deps = data.setdefault("requires", [])
            array(deps, 0, 10)
            seen = {data["package"]}
            for dep in deps:
                fields(dep, "package range")
                string(dep["package"], PACKAGE)
                require(dep["package"] not in seen)
                seen.add(dep["package"])
                bounds(eco, dep["range"])
    elif action == "freeze":
        fields(data, "day deployment_id from until")
        string(data["deployment_id"], ID)
        integer(data["from"], data["day"])
        integer(data["until"], data["from"])
    elif action in ("publish", "amend"):
        if action == "publish":
            fields(data, "day advisory_id package ranges severity likelihood", "ecosystem")
            eco = component(data)
            string(data["advisory_id"], ID)
            integer(data["likelihood"], 0, 1000)
        else:
            fields(data, "day", "ranges severity")
            require(len(data) > 1)
        if "severity" in data:
            integer(data["severity"], 0, 100)
        if "ranges" in data:
            array(data["ranges"], 1, 10)
            for interval in data["ranges"]:
                bounds(eco, interval)
    elif action == "flag":
        fields(data, "day", "since")
        if "since" in data:
            integer(data["since"], 0, data["day"])
    elif action == "withdraw":
        fields(data, "day")
    elif action == "accept":
        fields(data, "day deployment_id advisory_id until")
        string(data["deployment_id"], ID)
        string(data["advisory_id"], ID)
        integer(data["until"], data["day"])
    elif action == "scan":
        fields(data, "day packages")
        array(data["packages"], 0, 30)
        seen = set()
        for item in data["packages"]:
            fields(item, "package version", "ecosystem")
            version(component(item), item["version"])
            pkg = package(item)
            require(pkg not in seen)
            seen.add(pkg)
    elif action == "change":
        fields(data, "day", "criticality windows")
        require(len(data) > 1)
        deployment_values(data)
    elif action == "token":
        fields(data, "day token", "team_id role")
        require(len(data) == 3)
        string(data["token"])
        if "role" in data:
            require(data["role"] in ("feed", "scanner"))
        else:
            string(data["team_id"], ID)
    elif action == "plan":
        fields(data, "day slots")
        integer(data["slots"], 0, 1000)
    else:
        raise Error()
