"""Receipt-bound regression checks for the native workshop.

A checker can repeat an earlier probe by id. The original serialized input is
read from the job, never supplied by a seat a second time. Only complete passes
against the reviewed commit discharge required rechecks.
"""
import hashlib
import re

from factory.desktop_behavior import parse
from factory.practice_core import digest, put, read, require, utc


def _ref(record):
    return {k: record[k] for k in ("receipt", "request", "observed", "revision", "sequence")}


def _check_steps(steps, row):
    seen = row["observations"]
    require(row["planned"] == len(steps) and 0 < len(seen) <= len(steps), "Invalid step count")
    for i, (step, obs) in enumerate(zip(steps, seen), 1):
        expected = step["expect"]
        limit = step.get("limit_ms", 1000)
        require(obs["step"] == i and obs["expect"] == expected and obs["on"] == step["on"]
                and obs["limit_ms"] == limit, "Probe inputs changed")
        good = ("error" not in obs and obs.get("actual") == expected
                and obs.get("late") is False and 0 <= obs.get("ms", -1) <= limit
                and ("same_as" not in step or obs.get("same") is True)
                and ("assert_json" not in step or obs.get("failed_fields") == []))
        require(obs["passed"] is good and (good or i == len(seen)), "Unreliable observation")
    require(row["passed"] is (len(seen) == len(steps) and seen[-1]["passed"]), "Incomplete probe")


def load(job, stage):
    require(re.fullmatch(r"probe-[0-9a-f]{12}", job.name), "Expected a probe id")
    ticket = read(job / "ticket.json")
    record = read(job / "summary.json")
    result = read(job / "results.json")
    observed = read(job / "observed.json")
    require(record == dict(**result, by="checker", at=record["at"], receipt=job.name)
            and result["request"] == digest(job / "ticket.json")
            and result["observed"] == digest(job / "observed.json")
            and result["mode"] == "isolated" and ticket["role"] == "checker"
            and result["revision"] == ticket["revision"]
            and result["stage"] == ticket["stage"] == stage
            and result["kind"] == ticket["kind"] == "probe"
            and observed == {k: result[k] for k in ("passed", "transfers", "planned", "observations")},
            "Probe receipts disagree")
    steps = parse(ticket["steps"], stage)
    _check_steps(steps, record)
    record["sequence"] = hashlib.sha256(ticket["steps"].encode("utf8")).hexdigest()
    record["retest"] = ticket.get("retest")
    return record, ticket["steps"]


def original(jobs, stage, receipt):
    require(re.fullmatch(r"probe-[0-9a-f]{12}", receipt) and (jobs / receipt / "summary.json").is_file(),
            "Use an existing probe receipt from this stage")
    return load(jobs / receipt, stage)


def repeat(jobs, stage, revision, receipt):
    source, steps = original(jobs, stage, receipt)
    require(source["revision"] != revision and not source["passed"]
            and not (jobs / receipt / "correction.json").exists(),
            "Repeat an unresolved failure from a different commit")
    return dict(steps=steps, retest=_ref(source))


def _unexpected_success(row):
    last = row["observations"][-1]
    return 400 <= last["expect"] <= 599 and 200 <= last.get("actual", 0) < 300


def _correction(jobs, stage, revision, receipt, replacement, reason):
    """Differentiate a checker input error from a change to the product."""
    first, left = original(jobs, stage, receipt)
    second, right = original(jobs, stage, replacement)
    require(first["revision"] == second["revision"] == revision and first["at"] < second["at"]
            and not first["passed"] and second["passed"] and not first["retest"] and not second["retest"]
            and not _unexpected_success(first) and len(reason.strip()) >= 20 and len(reason) <= 600,
            "A missed refusal or returned defect requires a product fix and retest")
    a, b = parse(left, stage), parse(right, stage)
    k = len(first["observations"]) - 1
    require(len(a) == len(b) and a != b and all(
        all(s[key] == t[key] for key in ("on", "method", "path")) for s, t in zip(a, b))
        and a[:k+1] != b[:k+1] and "error" not in first["observations"][-1]
        and not first["observations"][-1]["late"], "Replace the actual erroneous test on this same commit")
    return dict(source=_ref(first), replacement=_ref(second), reason=reason)


def correct(jobs, stage, revision, receipt, replacement, reason):
    entry = _correction(jobs, stage, revision, receipt, replacement, reason)
    put(jobs / receipt / "correction.json", dict(**entry, at=utc()))
    return dict(corrected=receipt, replacement=replacement, revision=revision)


def checked_probe(job, stage):
    row, _ = load(job, stage)
    if row["retest"] is not None:
        source = row["retest"]
        request = repeat(job.parent, stage, row["revision"], source["receipt"])
        require(source == request["retest"] and source["sequence"] == row["sequence"]
                and read(job / "ticket.json")["at"] >= read(job.parent / source["receipt"] / "summary.json")["at"],
                "Invalid link to the original failed case")
    if (job / "correction.json").exists():
        note = read(job / "correction.json")
        key = note["replacement"]["receipt"]
        expected = _correction(job.parent, stage, row["revision"], row["receipt"], key, note["reason"])
        require(note == dict(**expected, at=note["at"]), "Changed test correction")
        row["corrected_by"] = key
    return row


def pending(rows, revision):
    """Every distinct failed input follows the product to the final reviewed tip."""
    required, passed = {}, set()
    for row in rows:
        if row["kind"] != "probe" or row.get("incomplete"):
            continue
        if row["passed"]:
            if row["revision"] == revision and row.get("retest"):
                source = row["retest"]
                require(row["by"] == "checker" and row["sequence"] == source["sequence"]
                        and len(row["observations"]) == row["planned"]
                        and all(o["passed"] and not o["late"] for o in row["observations"]),
                        "Partial retest")
                passed.add(source["sequence"])
        elif row["revision"] != revision:
            if not row.get("corrected_by"):
                require(row.get("sequence") and row.get("by") == "checker", "Unbound original failure")
                required.setdefault(row["sequence"], row["receipt"])
    return [receipt for seq, receipt in required.items() if seq not in passed]


def enforce(rows, revision):
    require(not any(r.get("incomplete") for r in rows), "Interrupted independent trial")
    for r in rows:
        if r["kind"] == "probe" and r["revision"] == revision and not r["passed"]:
            require(r.get("sequence") and r.get("corrected_by") and not _unexpected_success(r),
                    "Resolve " + r["receipt"] + " with a product fix or document a genuine test correction")
    missing = pending(rows, revision)
    if missing:
        raise ValueError("Use sf_retest on this revision for original receipt " + missing[0])
