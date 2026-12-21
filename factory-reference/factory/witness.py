"""A synthetic illustration from the offline test. No service or room is contacted."""
import json
from factory import analysis as builder_bench, desktop_behavior as behavior, desktop_retest as replay
from factory.practice_core import put, digest, require


def exercise(home):
    jobs = home / "offline-only"
    first, second = "1"*40, "2"*40
    original = json.dumps([dict(on="a", method="GET", path="/item", expect=200),
                           dict(on="a", method="GET", path="/item", same_as=1, expect=200)])

    def fixture(index, revision, values, steps, **links):
        folder = jobs / f"probe-{index:012x}"
        values = iter(values)
        body = behavior.exercise(json.loads(steps), lambda *_: (200, next(values)))
        put(folder / "observed.json", body)
        put(folder / "ticket.json", dict(role="checker", stage=1, revision=revision, kind="probe",
                                         at=f"{index}a", steps=steps, **links))
        # The verifier expects its normal wire format. These transient fixtures
        # never enter a room, a meter, a real workspace or an acceptance record.
        data = dict(stage=1, revision=revision, kind="probe", mode="isolated",
                    request=digest(folder / "ticket.json"), observed=digest(folder / "observed.json"), **body)
        put(folder / "results.json", data)
        put(folder / "summary.json", dict(**data, by="checker", at=f"{index}b", receipt=folder.name))
        return replay.checked_probe(folder, 1)

    failure = fixture(1, first, [b'{"value":1}', b'{"value":2}'], original)
    fixed = [b'{"value":1}'] * 2
    independent = fixture(2, second, fixed, original)
    require(not failure["passed"] and independent["passed"], "Bad replay fixture")
    try:
        replay.enforce([failure, independent], second)
    except ValueError as e:
        require(failure["receipt"] in str(e), "Wrong reason for blocking approval")
    else:
        raise ValueError("An unlinked pass cleared a failure")
    request = replay.repeat(jobs, 1, second, failure["receipt"])
    require(request["steps"] == original, "Changed test input")
    after = fixture(3, second, fixed, **request)
    replay.enforce([failure, independent, after], second)
    require(replay.pending([failure, after], "3"*40) == [failure["receipt"]], "Approval crossed commits")

    def record(rev, pair, a, b):
        return dict(revision=rev, by="builder", passed=True, receipt="demo-" + rev[:2],
                    development=dict(complete=True, pair=pair, mean_bp=(a+b)//2, worst_bp=min(a, b),
                                     peak_ms=100, decision_peak_ms=90,
                                     cases=[dict(id=f"trial{i}", reduction_bp=g)
                                            for i, g in enumerate((a, b), 1)]))
    left = record(first, "matched", 100, 200)
    right = record(second, "matched", 90, 250)
    delta = builder_bench.comparison([left, right], second)
    require(len(delta) == 1 and delta[0]["mean_delta_bp"] == 20 and delta[0]["worst_delta_bp"] == -10
            and delta[0]["omit_one_min_bp"] == -10 and delta[0]["omit_one_max_bp"] == 50
            and not builder_bench.comparison([record(first, "different", 1, 2), right], second),
            "Incomparable trials or wrong units")
    return dict(unlinked_pass_blocked=True, original_steps_replayed=True, unmatched_pair_blocked=True,
                mean_delta_bp=20, worst_delta_bp=-10, input="synthetic", network_calls=0)
