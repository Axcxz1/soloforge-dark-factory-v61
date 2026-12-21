"""Declarative HTTP checks. This file also runs inside a disposable offline client."""
import http.client
import json
import re
import time

HOSTS = {"a": "service", "b": "fresh", "prior": "prior"}
LIMIT = 2 * 1024 * 1024


def check(test, reason):
    if not test:
        raise ValueError(reason)


def unique(items):
    check(len(items) == len(dict(items)), "Duplicate JSON key")
    return dict(items)


def reply_sources(steps):
    return {row[key] for row in steps for key in ("same_as", "body_from") if key in row}


def parse(text, stage):
    check(type(text) is str and len(text.encode()) <= 36000, "Use a compact JSON array up to 36000 bytes")
    try:
        steps = json.loads(text, object_pairs_hook=unique)
        json.dumps(steps, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, RecursionError):
        raise ValueError("Expected finite JSON without duplicate keys") from None
    check(type(steps) is list and 1 <= len(steps) <= 128, "Use one to 128 steps")
    for i, row in enumerate(steps, 1):
        check(type(row) is dict and {"on", "method", "path", "expect"} <= row.keys()
              <= {"on", "method", "path", "expect", "headers", "body", "body_from", "same_as", "limit_ms",
                  "assert_json"},
              f"Check field names at step {i}")
        check(row["on"] in ("a", "b", "prior") and (row["on"] != "prior" or stage > 1),
              "Use a or b, prior requires a previous stage")
        check(row["method"] in ("GET", "POST", "PUT", "PATCH", "DELETE"), "Unsupported method")
        path = row["path"]
        check(type(path) is str and re.fullmatch(r"/(?!/)[a-zA-Z0-9._~!$&'()*+,;=:@%/?-]{0,1023}", path),
              "Expected a local absolute path")
        h = row.get("headers", {})
        check(type(h) is dict and len(h) <= 10
              and len({k.lower() for k in h}) == len(h)
              and all(re.fullmatch(r"[A-Za-z0-9-]{1,64}", k) and
                      k.lower() not in {"host", "content-length", "transfer-encoding", "upgrade",
                                        "connection", "expect", "proxy-authorization", "te", "trailer"}
                      and type(v) is str and re.fullmatch(r"[ -~]{0,1024}", v) for k, v in h.items()),
              "Use simple application headers and synthetic values")
        check(type(row["expect"]) is int and 200 <= row["expect"] <= 599, "Expect one status code")
        limit = row.get("limit_ms", 1000)
        check(type(limit) is int and 1 <= limit <= 10000, "Deadline out of range")
        check(not ("body" in row and "body_from" in row), "Choose body or body_from")
        if "assert_json" in row:
            claims = row["assert_json"]
            check(type(claims) is list and 1 <= len(claims) <= 12, "Use one to twelve field checks")
            paths = set()
            for claim in claims:
                check(type(claim) is dict and set(claim) == {"at", "equals"}
                      and type(claim["at"]) is list and 1 <= len(claim["at"]) <= 12
                      and all((type(x) is str and 1 <= len(x) <= 128)
                              or (type(x) is int and 0 <= x < LIMIT) for x in claim["at"])
                      and type(claim["equals"]) in (str, int, float, bool, type(None))
                      and tuple(claim["at"]) not in paths, "Use unique key or index paths and scalar values")
                paths.add(tuple(claim["at"]))
        for key in ("same_as", "body_from"):
            if key in row:
                check(type(row[key]) is int and 1 <= row[key] < i, "Reference an earlier step starting at 1")
    check(sum(s.get("limit_ms", 1000) for s in steps) <= 135000, "Shorten the scenario")
    check(len(reply_sources(steps)) <= 32, "Reference at most 32 distinct earlier replies")
    return steps


def exchange(row, body):
    conn = http.client.HTTPConnection(HOSTS[row["on"]], 8080, timeout=row.get("limit_ms", 1000) / 1000)
    try:
        headers = dict(row.get("headers", {}))
        if body is not None and not any(k.lower() == "content-type" for k in headers):
            headers["Content-Type"] = "application/json"
        conn.request(row["method"], row["path"], body=body, headers=headers)
        response = conn.getresponse()
        data = response.read(LIMIT + 1)
        check(len(data) <= LIMIT, "Large response")
        return response.status, data
    finally:
        conn.close()


def normalized(raw):
    try:
        return json.dumps(json.loads(raw, object_pairs_hook=unique), sort_keys=True, allow_nan=False)
    except (ValueError, RecursionError):
        return raw


def mismatches(raw, claims):
    """Only assertion numbers leave the client. A missing field is distinct from null."""
    try:
        data = json.loads(raw, object_pairs_hook=unique)
        json.dumps(data, allow_nan=False)
    except (RecursionError, ValueError):
        return list(range(1, len(claims) + 1))
    failed = []
    for index, rule in enumerate(claims, 1):
        node = data
        for key in rule["at"]:
            if type(node) is dict and key in node:
                node = node[key]
            elif type(node) is list and type(key) is int and key < len(node):
                node = node[key]
            else:
                failed.append(index)
                break
        else:
            if type(node) is not type(rule["equals"]) or node != rule["equals"]:
                failed.append(index)
    return failed


def exercise(steps, send=exchange, clock=time.monotonic_ns):
    replies, rows, transfers = [], [], []
    # Keep the same bound on retained response bytes even for longer initial setups.
    keep = reply_sources(steps)
    for i, step in enumerate(steps, 1):
        src = step.get("body_from")
        body = json.dumps(step["body"], allow_nan=False).encode() if "body" in step else None
        if src:
            body = replies[src - 1][1]
        row = dict(step=i, on=step["on"], expect=step["expect"], limit_ms=step.get("limit_ms", 1000))
        before = clock()
        try:
            code, raw = send(step, body)
            elapsed = clock() - before
        except (OSError, ValueError, http.client.HTTPException) as exc:
            row.update(error=type(exc).__name__, late=isinstance(exc, TimeoutError), passed=False)
            rows.append(row)
            break
        row.update(actual=code, ms=round(elapsed / 1e6, 3), late=elapsed > row["limit_ms"] * 1_000_000)
        if "same_as" in step:
            other, previous = replies[step["same_as"] - 1]
            row["same"] = code == other and normalized(raw) == normalized(previous)
        if "assert_json" in step:
            row["failed_fields"] = mismatches(raw, step["assert_json"])
        if src:
            row["nonempty_source"] = bool(body)
        row["passed"] = (code == row["expect"] and not row["late"] and row.get("same", True)
                         and not row.get("failed_fields"))
        rows.append(row)
        replies.append((code, raw if i in keep else None))
        if not row["passed"]:
            break
        if src and body and 200 <= code < 300 and 200 <= replies[src - 1][0] < 300:
            a, b = steps[src - 1]["on"], step["on"]
            if a != b:
                transfers.append([a, b])
    return dict(passed=bool(rows) and len(rows) == len(steps) and all(r["passed"] for r in rows),
                transfers=transfers, planned=len(steps), observations=rows)


def ready(names):
    expires = time.monotonic() + 60
    for name in sorted(names):
        while time.monotonic() < expires:
            try:
                if exchange(dict(on=name, method="GET", path="/health"), None)[0] == 200:
                    break
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(.15)
        else:
            raise RuntimeError("Service not ready")
