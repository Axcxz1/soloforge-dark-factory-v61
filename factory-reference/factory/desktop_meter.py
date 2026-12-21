"""Token admission at the native app-server boundary. No messages, prompts or scheduling."""

import hashlib
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from factory.exposure.vote_budget import RESERVE, STAGE
from factory.practice_core import ROLES, require, utc


# A single frozen decision can borrow against the next ordinary stage.
HANDOFF = 750_000
EXTENDED_STAGE = 12_000_000
PILOT_TOKENS = 2_500_000
PILOT_SECONDS = 900
EXPOSURE_PILOT_SECONDS = 3600
EXTENDED_RESERVE = RESERVE
EXPOSURE_TOKENS = 4 * EXTENDED_STAGE + EXTENDED_RESERVE


def stage_limits(ordinary, stages):
    """Cumulative admission increments. All tokens still count toward the same ceiling."""
    output = 150_000 if stages == 4 and ordinary == EXTENDED_STAGE else STAGE["output"]
    return dict(STAGE, total=ordinary, output=output)


def final_reserve(ordinary):
    return EXTENDED_RESERVE if ordinary == EXTENDED_STAGE else RESERVE


def room_ceiling(stages, *, single_exposure=False):
    require(type(stages) is int and stages in (1, 2, 4), "Invalid room count")
    if single_exposure:
        require(stages == 1, "Invalid single-stage ceiling")
        return EXTENDED_STAGE
    return EXPOSURE_TOKENS if stages == 4 else PILOT_TOKENS


def ledger_ceiling(c, stages):
    return room_ceiling(stages, single_exposure=stages == 1 and stage_total(c) == EXTENDED_STAGE)


def policy_digest(room, deadline, previous, binding, stage, *, single_exposure=False):
    fields = [room, deadline, previous, binding, stage]
    if single_exposure:
        fields.extend(["exposure", EXTENDED_STAGE])
    encoded = json.dumps(fields, allow_nan=False, sort_keys=True)
    return hashlib.sha256(encoded.encode()).hexdigest()


def room_policy(c):
    """Split-room policy. Keep sealed two-room pilot ledgers readable."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_policy'").fetchone():
        return None
    rows = c.execute("SELECT room,deadline,previous FROM room_policy").fetchall()
    require(len(rows) == 1, "Invalid room policy")
    room, deadline, previous = rows[0]
    previous = json.loads(previous)
    stages, stage = c.execute("SELECT stages,stage FROM plan").fetchone()
    sealed = any(row[1] == "seal" for row in c.execute("PRAGMA table_info(room_policy)"))
    require((stages, sealed) in ((4, True), (2, False), (1, True)), "Invalid room policy profile")
    if stages == 1:
        binding, seal = c.execute("SELECT binding,seal FROM room_policy").fetchone()
        extended = stage_total(c) == EXTENDED_STAGE
        require(stage == 1 and previous == {}
                and seal == policy_digest(room, deadline, previous, binding, stage, single_exposure=extended),
                "Changed single-room policy")
    if stages == 4:
        require(stage_total(c) == EXTENDED_STAGE and 1 <= stage <= stages
                and (stage == 1) == (previous == {}), "Invalid Exposure profile")
        binding, seal = c.execute("SELECT binding,seal FROM room_policy").fetchone()
        require(seal == policy_digest(room, deadline, previous, binding, stage), "Changed room policy")
        if previous:
            require(previous["stage"] == stage - 1 and previous["deadline"] == deadline
                    and len(set(previous["all_sessions"])) == 3 * (stage - 1)
                    and len(previous["totals"]) == 3
                    and all(type(x) is int and x >= 0 for x in previous["totals"]), "Invalid carry")
    return room, deadline, previous


def stage_total(c):
    """Read the same frozen allowance in every participating OS process."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='budget'").fetchone():
        return STAGE["total"]  # Archived meters created before the extended profile.
    rows = c.execute("SELECT ordinary FROM budget").fetchall()
    require(rows in ([(STAGE["total"],)], [(EXTENDED_STAGE,)]), "Invalid stage allowance")
    return rows[0][0]


def handoff_ceiling(stage, ordinary):
    """Leave at least half the next ordinary stage untouched."""
    return (stage + 1) * ordinary - ordinary // 2


def decision_limit(c, stage, stages):
    ordinary = stage_total(c)
    if stage == stages:
        return stages * ordinary + final_reserve(ordinary)
    # Bind the cap to the start total after the verifier settles. Using the latest
    # spend here would move the limit on every update.
    event = c.execute(
        "SELECT value FROM events WHERE kind='decision' AND role='planner' ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    require(event, "Missing decision admission")
    number, start, *_ = json.loads(event[0])
    require(number == stage and start >= stage * ordinary, "Invalid decision admission")
    return min(start + HANDOFF, handoff_ceiling(stage, ordinary))


class AdmissionError(ValueError):
    """A specific turn admission failure, independent of the RPC transport."""


# These are per-process lifetime counters, including the provider's cached tokens.
def reading(t):
    data = [t[k] for k in ("totalTokens", "inputTokens", "cachedInputTokens", "outputTokens")]
    require(all(type(x) is int and x >= 0 for x in data), "Invalid counters")
    total, inputs, cache, output = data
    require(
        total == inputs + output and cache <= inputs and t.get("cacheWriteInputTokens", 0) == 0,
        "Unreconciled counters",
    )
    return (inputs - cache, cache, output)


class Meter:
    """One database outside the workspace shared by three independent native clients."""

    def __init__(self, path):
        self.path = Path(path).absolute()

    @contextmanager
    def locked(self):
        conn = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=15)
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()

    def create(self, stages, *, extended=False):
        require(stages in (1, 2, 4) and type(stages) is int, "Unexpected stage count")
        require(type(extended) is bool and (not extended or stages == 4), "Invalid budget profile")
        self.path.touch(exist_ok=False)
        with self.locked() as c:
            c.execute("CREATE TABLE budget(ordinary INTEGER NOT NULL)")
            c.execute("INSERT INTO budget VALUES(?)", (EXTENDED_STAGE if extended else STAGE["total"],))
            c.execute("CREATE TABLE plan(stages, stage, assessment, accepted, votes, halt)")
            c.execute("INSERT INTO plan VALUES(?,1,'','',0,'')", (stages,))
            c.execute(
                "CREATE TABLE clients(role PRIMARY KEY, sid UNIQUE, inputs, cache, outputs, started, busy, ticks)"
            )
            c.execute("CREATE TABLE events(at, kind, role, value)")

    @staticmethod
    def record(c, kind, role, value):
        c.execute("INSERT INTO events VALUES(?,?,?,?)", (utc(), kind, role, json.dumps(value)))

    @staticmethod
    def counters(c):
        values = c.execute(
            "SELECT COALESCE(SUM(inputs),0),COALESCE(SUM(cache),0),"
            "COALESCE(SUM(outputs),0),COALESCE(SUM(started),0) FROM clients"
        ).fetchone()
        policy = room_policy(c)
        if not policy or not policy[2]:
            return values
        # Each native SID starts its counters at zero. Add the previous sealed
        # stage exactly once, while the number of admitted turns is per stage.
        return (*[a + b for a, b in zip(values[:3], policy[2]["totals"], strict=True)], values[3])

    def open(self, role, sid, *, room=None):
        require(role in ROLES and type(sid) is str and sid, "Unknown seat")
        with self.locked() as c:
            policy = room_policy(c)
            if policy:
                expected, deadline, previous = policy
                seen = previous.get("all_sessions", previous.get("sessions", {}).values())
                require(room == expected and sid not in seen and time.time() < deadline,
                        "Unexpected room or reused session")
            else:
                require(room is None, "Split meter required")
            c.execute("INSERT INTO clients VALUES(?,?,0,0,0,0,0,0)", (role, sid))
            self.record(c, "open", role, sid)

    def admit_native(self, role, sid):
        """Wait for a finishing verifier locally. Forward the inbound RPC only once."""
        until = time.monotonic() + 12
        while True:
            try:
                return self.admit(role, sid)
            except AdmissionError as exc:
                if str(exc) == "checker-closing" and time.monotonic() < until:
                    time.sleep(.1)
                    continue
                self.stop(str(exc))
                raise

    def admit(self, role, sid):
        with self.locked() as c:
            stages, n, revision, accepted, votes, halt = c.execute("SELECT * FROM plan").fetchone()
            require(not halt and not accepted, "Practice closed")
            require(
                c.execute("SELECT busy FROM clients WHERE role=? AND sid=?", (role, sid)).fetchone() == (0,),
                "Client missing or busy",
            )
            inputs, cache, outputs, turns = self.counters(c)
            total = inputs + cache + outputs
            policy = room_policy(c)
            if policy:
                if time.time() >= policy[1]:
                    raise AdmissionError("wall-clock-limit")
                if total >= ledger_ceiling(c, stages):
                    raise AdmissionError("total-budget")
            ordinary = stage_total(c)
            limits = stage_limits(ordinary, stages)
            for value, key in ((inputs, "uncached"), (outputs, "output"), (turns, "turns")):
                if value >= limits[key] * (1 if key == "turns" else n):
                    raise AdmissionError("stage-budget-" + key)
            voting = total >= ordinary * n
            if voting:
                if stages != 4 or not revision:
                    raise AdmissionError("stage-budget-total")
                if n < stages:
                    if role != "planner" or votes or total >= handoff_ceiling(n, ordinary):
                        raise AdmissionError("stage-decision-budget")
                elif total >= ordinary * n + final_reserve(ordinary) or (votes, role) not in (
                    (0, "checker"), (0, "planner"), (1, "planner")
                ):
                    raise AdmissionError("final-decision-budget")
                active = {r for r, in c.execute("SELECT role FROM clients WHERE busy!=0")}
                if active == {"checker"} and role == "planner":
                    raise AdmissionError("checker-closing")
                if active:
                    raise AdmissionError("decision-seat-busy")
                c.execute("UPDATE plan SET votes=?", (1 if role == "checker" else 2,))
            c.execute(
                "UPDATE clients SET busy=?,ticks=0,started=started+1 WHERE role=?", (2 if voting else 1, role)
            )
            self.record(c, "decision" if voting else "admit", role, [n, total, inputs, outputs, turns + 1])
            return voting

    def observe(self, role, sid, total):
        counters = reading(total)
        with self.locked() as c:
            prev = c.execute(
                "SELECT inputs,cache,outputs FROM clients WHERE role=? AND sid=? AND busy>0", (role, sid)
            ).fetchone()
            require(prev and all(b >= a for a, b in zip(prev, counters)), "Missing turn or decreased total")
            c.execute(
                "UPDATE clients SET inputs=?,cache=?,outputs=?,ticks=ticks+? WHERE role=?",
                (*counters, int(prev != counters), role),
            )
            if prev != counters:
                self.record(c, "usage", role, counters)
                # A long native turn can span many model calls. Stop at the first
                # observed crossing even if a later admission never occurs.
                stages, stage, votes, halted = c.execute("SELECT stages,stage,votes,halt FROM plan").fetchone()
                spent = sum(self.counters(c)[:3])
                regular = stage_total(c)
                ceiling = stages * regular + (final_reserve(regular) if stages == 4 else 0)
                policy = room_policy(c)
                if policy:
                    ceiling = min(ceiling, ledger_ceiling(c, stages))
                if policy and time.time() >= policy[1] and not halted:
                    c.execute("UPDATE plan SET halt='wall-clock-limit'")
                    self.record(c, "stop", role, "wall-clock-limit")
                elif spent >= ceiling and not halted:
                    c.execute("UPDATE plan SET halt='total-budget'")
                    self.record(c, "stop", role, ["total-budget", spent, ceiling])
                elif stages == 4 and stage < stages and votes and not halted:
                    bound = decision_limit(c, stage, stages)
                    if spent >= bound:
                        c.execute("UPDATE plan SET halt='stage-decision-budget'")
                        self.record(c, "stop", role, ["stage-decision-budget", spent, bound])

    def complete(self, role, sid):
        with self.locked() as c:
            require(
                c.execute(
                    "UPDATE clients SET busy=0 WHERE role=? AND sid=? AND busy>0 AND ticks>0", (role, sid)
                ).rowcount
                == 1,
                "Incomplete turn",
            )
            self.record(c, "complete", role, self.counters(c))
            policy = room_policy(c)
            if policy and time.time() >= policy[1]:
                c.execute("UPDATE plan SET halt='wall-clock-limit' WHERE halt=''")

    def job(self, role, *, write=False):
        with self.locked() as c:
            n, revision, accepted, halt = c.execute(
                "SELECT stage,assessment,accepted,halt FROM plan"
            ).fetchone()
            require(
                not halt
                and not accepted
                and c.execute("SELECT busy FROM clients WHERE role=?", (role,)).fetchone() == (1,),
                "Jobs unavailable",
            )
            policy = room_policy(c)
            require(not policy or time.time() < policy[1], "Room deadline passed")
            if write:
                require(role == "builder", "Wrong writer")
                c.execute("UPDATE plan SET assessment=''")
            return n

    def freeze(self, role, n, revision):
        with self.locked() as c:
            require(
                role == "checker"
                and re.fullmatch("[0-9a-f]{40}", revision)
                and c.execute("SELECT busy FROM clients WHERE role='checker'").fetchone() == (1,)
                and c.execute(
                    "UPDATE plan SET assessment=? WHERE stage=? AND votes=0 AND accepted='' AND halt=''",
                    (revision, n),
                ).rowcount
                == 1,
                "Invalid frozen check",
            )
            self.record(c, "tested", role, [n, revision])

    def advance(self, role, n, revision):
        with self.locked() as c:
            stages, stage, frozen, accepted, votes, halt = c.execute("SELECT * FROM plan").fetchone()
            require(
                not halt
                and not accepted
                and role == "planner"
                and revision
                and frozen == revision
                and n == stage
                and c.execute("SELECT 1 FROM clients WHERE role=? AND busy>0", (role,)).fetchone(),
                "Missing reviewed revision",
            )
            policy = room_policy(c)
            if policy:
                require(time.time() < policy[1] and sum(self.counters(c)[:3]) < ledger_ceiling(c, stages),
                        "Room budget exhausted")
            if n == stages or policy:
                c.execute("UPDATE plan SET accepted=?", (revision,))
            else:
                c.execute("UPDATE plan SET stage=stage+1,assessment='',votes=0")
                # Only the exact accepted revision unlocks the next assignment.
                c.execute("UPDATE clients SET busy=1 WHERE role='planner' AND busy=2")
                c.execute("UPDATE clients SET started=0")
            self.record(c, "advance", role, [n, revision])

    def stop(self, why):
        with self.locked() as c:
            if c.execute("UPDATE plan SET halt=? WHERE halt=''", (why,)).rowcount:
                self.record(c, "stop", None, why)
