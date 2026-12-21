"""Selected audit functions. Source ranges are in provenance.json."""
import hashlib
import json
from factory.practice_core import require

def count_tokens(total):
    fields = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")
    require("input_tokens" in total and "output_tokens" in total
            and all(type(total.get(k, 0)) is int and total.get(k, 0) >= 0 for k in fields),
            "Invalid token counters")
    cached = total.get("cached_input_tokens", 0)
    require(cached <= total["input_tokens"] and type(total.get("total_tokens")) is int
            and total["total_tokens"] == total["input_tokens"] + total["output_tokens"]
            and type(total.get("reasoning_output_tokens", 0)) is int
            and 0 <= total.get("reasoning_output_tokens", 0) <= total["output_tokens"], "Unbalanced token counts")
    return dict(input=total["input_tokens"] - cached, cache_read=cached,
                cache_write=total.get("cache_write_input_tokens", 0), output=total["output_tokens"])

def fingerprint(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()

def sensitivity(delta):
    """Range of paired means after dropping each case once. Never a pass gate."""
    require(len(delta) >= 2 and all(type(x) is int for x in delta), "Expected paired integer changes")
    total = sum(delta)
    n = len(delta) - 1
    return dict(omit_one_min_bp=round((total - max(delta)) / n, 2),
                omit_one_max_bp=round((total - min(delta)) / n, 2))

def comparison(checks, revision):
    """Compact differences from prior commits, never compare different inputs."""
    paired = [r for r in checks if r.get("by") == "builder" and r.get("passed") is True
              and r.get("development", {}).get("complete") is True]
    current = next((r for r in reversed(paired) if r["revision"] == revision), None)
    if current is None:
        return []
    now = current["development"]
    history = {}
    for row in paired:
        prev = row["development"]
        if row["revision"] == revision or prev["pair"] != now["pair"]:
            continue
        ids = [x["id"] for x in now["cases"]]
        require(ids and len(ids) == len(set(ids)) and ids == [x["id"] for x in prev["cases"]],
                "Unmatched development rows")
        delta = [a["reduction_bp"] - b["reduction_bp"]
                 for a, b in zip(now["cases"], prev["cases"], strict=True)]
        history[row["revision"]] = dict(
            revision=row["revision"], receipt=row["receipt"],
            delta_bp=delta, min_paired_delta_bp=min(delta),
            **sensitivity(delta),
            wins=sum(x > 0 for x in delta), ties=delta.count(0), losses=sum(x < 0 for x in delta),
            decision_peak_delta_ms=round(now["decision_peak_ms"] - prev["decision_peak_ms"], 3),
            mean_delta_bp=now["mean_bp"] - prev["mean_bp"], worst_delta_bp=now["worst_bp"] - prev["worst_bp"],
            peak_delta_ms=round(now["peak_ms"] - prev["peak_ms"], 3))
    return list(history.values())[-5:]
