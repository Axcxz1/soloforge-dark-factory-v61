# Exposure · Stage 4

Run these commands from this directory with Docker.

```sh
docker build -t exposure-4 .
docker run --name exposure-4 -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-4
```

Readiness is `GET /health`. The image uses Python 3.12 and its standard
library. No network access is needed by the running service. For a direct
local launch in a writable directory use `python -B -u app.py`. The port
defaults to 8080.

Initialize the service locally, for example with this synthetic fleet.

```sh
curl -i -H 'Content-Type: application/json' -d '{"teams":[{"team_id":"blue","token":"example-team"}],"deployments":[{"deployment_id":"web","team_id":"blue","criticality":4,"windows":[0,3]}],"feed_token":"example-feed","scanner_token":"example-scanner","ops_token":"example-ops"}' http://127.0.0.1:8080/_test/reset
curl -H 'Authorization: Bearer example-ops' http://127.0.0.1:8080/summary
```

Normal writes also take an `Idempotency-Key` header. A caller keeps its
keys across token changes. Use a fresh key to change a request or to try
an operation again after a refusal. Body object member order is ignored.
Team and deployment identifiers have separate namespaces.

## Persistence and transfer

Use one process per working directory. A lock serializes decisions, writes
and reads of the live projection. Socket I/O occurs outside that lock.
SQLite uses WAL and FULL synchronization. Each acknowledged operation and
its retry result share one committed row. Successes carry the information
needed to reconstruct all changes from the reset, including exact plan
outputs. Refusals have no effect on the fleet or its clock. Restart the same
container with `docker start exposure-4` to retain the database. Removing
the container also removes its writable layer.

The test endpoints are unauthenticated and exports contain all tokens.
Keep the service isolated and protect backups like credentials. To transfer
between two running instances on ports 8080 and 8081, run

```sh
curl -fsS http://127.0.0.1:8080/_test/export | curl -fsS -H 'Content-Type: application/json' --data-binary @- http://127.0.0.1:8081/_test/import
```

The importer accepts original stage 1, stage 2 and stage 3 exports. It reconstructs
missing ecosystems as plain, treats legacy releases as having no requirements
and preserves the exact original reply records, including refusals and plans.
After a stage 2 import, historical reads cannot precede its last accepted
day. A private journal entry preserves this floor through restarts and onward
transfers. Direct stage 1 imports retain their full available history.
Stage 3 imports add a separate floor for scan dates and explicit knowledge
dates at the source clock. Earlier as-of days are still readable unless
the source already carried the stage 2 floor. The service preserves both
markers when exporting again. New exports authenticate the stage 4 format
identifier along with the data.

The versioned envelope carries a base64 stream of length-prefixed compressed
records and a SHA-256 HMAC. The default format key is common to independently
built instances. It detects changes during transfer but is public to readers
of the source. To authenticate transfers across a private group of instances,
set the same private `EXPOSURE_TRANSFER_KEY` on all of them. A failed import
leaves the current database and in-memory view intact. Export size, fresh
export time, import and startup replay grow with recorded history. An
unchanged export is cached. Base64 encoding and authentication are updated
incrementally on writes. Ordinary requests use indexed retry lookups.

## Dashboard

Open [the dashboard](http://127.0.0.1:8080/dashboard) and enter the ops
token. In the example above use `example-ops`. Refresh keeps the current
filter. All four totals describe the entire fleet. The list shows the
first 50 matching rows in deployment and advisory order. Exploitation takes
precedence over overdue status. The page makes only same-origin requests
and stores no token in browser storage. An edit to the token clears the
view. A failed refresh keeps the most recent successful view unless access
was denied. The summary and page are successive reads. A concurrent write
can land between them.

## Reading the past

Use `?as_of=3` on `/deployments/web`, `/summary` or `/exposures` to see the
end of day 3. Valid days run from the import floor (otherwise zero) through
the last accepted day, including days without requests. Normal access rules,
filters and cursors still apply. Today's answers reflect all writes so far.

Scans can arrive up to fourteen days behind the clock. The current
deployment in the response reflects its highest scan day, with the last
report winning ties. A scan can name a release known when the report is
received, even a yanked one. The service retains the exact report separately
when a later scan already supplies the response. A correction changes
neither the service clock nor any past response stored for retry.

Use `?as_of=3&known=7` on `/summary` or `/exposures` to exclude information
received after the first jump past day 7. Omitting `known` uses all
information so far. A late scan's observation day is the accepted clock
at ingestion. Exploit flags use both their report day and their effective
`since` day. Severity snapshots select the grace periods and weights for
the day read. A withdrawal ends coverage only from its own moment onward.

Each deployment keeps an ordered set of daily frames with versions visible
at different observation days. A frame holds the spelling map, final
exposure bits and which of those opened today. It also retains the first
scan's position in the feed and the intersection of all exposure masks from
that scan to day end. A late report arrives after all earlier events of
its day. Reverse newer range edits on the reported packages to price the
report at that moment. Apply edits forward through the first subsequent
scan, intersecting coverage before and after that scan. This detects even
a same-day close and reopen. Only the corrected deployment changes. Frame
repairs cover at most fourteen following days and depend on the number of
range edits in that period. A backwards pass through changed days resolves
openings that may have persisted much longer. Summaries cache pairs of
effective and observation days. No historical read replays the journal.

An acceptance covers its deployment and advisory through the last accepted
day inclusive, including a reopening. Each pair keeps a history of increasing
end dates. A separate index toggles bits at interval boundaries to obtain
all active acceptances on a date. Accepted exposures count as open and
can be exploited, but contribute neither overdue count nor risk.

A release can include up to ten same-ecosystem requirements in `requires`.
An exposure's `via` lists installed top-level ancestors in name order. Each
root traverses installed edges once regardless of whether ranges hold. A
visited set per root avoids duplicates and terminates on cycles.

## Records and planning

The catalog indexes each release by ecosystem, name and an immutable
version ordering key. The requested spelling stays on the wire. Scans can
name equivalent or yanked builds. An upgrade always names an available
release as published. Freeze intervals include both endpoints.

Each advisory occupies one bit. Each deployment groups open bits by day
opened. Replacing a scan retains the intersection and assigns today's date
only to new bits. For summaries, prefix unions of opening days and one
binary search per grace period identify overdue bits. Seven bit masks encode
severity, with a separate mask for flags effective and reported by the
requested dates. Risk includes the day's criticality and a fivefold charge
strictly after a deadline, except during an acceptance.

For each affected installation, take the best legal single or, if none
is possible, search for a simultaneous repair. Price the entire bundle,
charging retained overdue penalties as well as risk introduced by any
target. Prefer newer versions on equal relief. This can prevent a repeated
patch but leaves fewer options later. Group identical non-plain bundles
across deployments. If the best individual single upgrades of a shared
package differ, also offer the one legal destination that maximizes the
sum of positive retry-adjusted relief across its eligible installations.
This compares at most one release domain per installation and adds at most
one group per package. A compromise can leave some exposures for later,
even when each deployment could close more on its own.
Rank total relief divided by distinct slots. A plain
upgrade always takes its own slot. Reprice affected offers as slots are
bought or incompatible destinations removed. Give overlapping support
moves credit only once on a deployment. Complete any remaining mandatory
work and use already paid slots for additional beneficial moves. A legal plan can still introduce risk when no better
closing move fits. This greedy ranking does not optimize over all possible
combinations of intersecting bundles.

Estimate the wait for another patch from the next available window, with
a floor of half the time to drain today's work at current capacity, rounded
up. Count a shared package once in that estimate. Cap the horizon at seven
days and hold the feed fixed. Newly exposed advisories cannot become
overdue within this horizon. A future freeze, release, exploitation flag,
capacity change or independent installation can change the true value.
Only unaccepted exposures can anchor a proposal. Subtract accepted days
from charges even on newly introduced exposures, then add any payable
overdue days for retained exposures. A plan does not change what runs.
Failed upgrades can be proposed again without requiring a new scan first.
In competition for slots, multiply relief by 2/(2+n), where n counts
earlier proposals on the same installation since the last observed
version change. This compares the completion estimate from a uniform
prior and n apparent failures with that for a new decision. A delayed
scan or independent reinstallation can make this estimate inaccurate.
No amount of uncertainty removes an otherwise mandatory repair.

Each release is one bit. Merged advisory intervals give costs by prefix
sum. Requirement ranges and a reverse sweep build symmetric conflict masks.
Exclude yanked targets and releases needing absent packages. A selected
release removes incompatible choices, including those that reject it. Two
untouched installations are allowed to remain inconsistent. A conflicting
installed neighbor must also move, so search its remaining domain, taking
a forced package with a single remaining version first. Otherwise
propagate support pruning into the remaining search. Inside a connected
group, minimize the number of supported choices divided by one plus the
number of other forced packages those choices constrain. This favors
resolving a bottleneck before exploring many loosely constrained clients.
The ratio changes branch order only.

Before branching, intersect the conflict masks of each forced package's
remaining versions. Every version they all reject is unavailable. A
rejected current version forces that package to move as well. Repeat until
no more domains shrink and no more moves become necessary. Only a forced
package without an already paid destination must spend a slot. If these
use up the budget, other upgrades must be free. When multiple alternatives
force different packages, count the cheapest additional support cost using
only disjoint sets of unpaid packages. This avoids charging a common
prerequisite more than once.

Before branching on multiple forced packages, follow all remaining choices
that could force a change to a neighbor's installed release. Everything
outside that set can stay unchanged. Among the remaining packages, join
any two that could conflict, including via optional helpers. Solve each
connected component separately, starting with those with the most forced
moves. This avoids repeating an unrelated contradiction for every possible
combination of client releases.

Within one deployment, different packages have distinct slot identities.
Reserve a lower bound on every other component's unpaid slots. If the
preferred solutions collectively exceed the budget, search for cheaper
solutions one component at a time. Each successful reduction saves at
least one slot. Failure to save another proves that component's minimum.
A failed set of domains can be reused with identical live versions,
required moves, paid choices and credit. No retry count or timeout
truncates a feasibility proof.

Once a root has no extension, later choices cannot make one affordable.
Additional slots bought elsewhere consume at least as much as they save.
Additional moves here would themselves have been part of the extension.
Thus one final pass over unplanned anchors suffices. The plan installs
nothing. Worst-case pricing work scales with deployments times releases
and advisory intervals. General simultaneous feasibility is exponential
in the number of coupled packages, even with bit masks and caching. A
one-second bound on all adversarial constraint graphs is unverified.

## Extra checks

With Python 3.12, run `python -B -m unittest -v test_service test_stage3 test_budget test_stage4 test_components`. Tests start
temporary instances on loopback, exercise hard-stop recovery, an independent
restore, concurrent writes, version aliases, yanks, freezes, filtered pages
and exposure transitions, then remove their temporary databases.

To exercise a real prior export, start the accepted stage 1 container on
localhost port 8081. Use a disposable instance. This check **resets it**,
writes a history with both successful and refused requests, transfers it
to stage 4, restarts and re-exports, then checks the original replies and
the migrated live state on another clean instance.

```sh
EXPOSURE_STAGE1_PORT=8081 python -B -m unittest -v test_service.Api.test_stage1_transfer
```

To additionally generate 54,000 complete scans, 3,000 releases, 600
advisories and 180 plans on a disposable instance, run

```sh
EXPOSURE_STRESS=1 python -B -m unittest -v test_service.Api.test_volume
```

This longer check prints client-observed plan, export and import timings.
It checks a final risk of 4,500,000,000 before and after the transfer.

For a separate burst with 300 distinct affected sets, 3,000 releases, 600
advisories of ten ranges each and one yanked destination, run

```sh
EXPOSURE_DENSE=1 python -B -m unittest -v test_service.Api.test_dense
```

The test releases one planner and 49 queries together. It checks the
selected release and page and summary counts, prints client timings and
requires every request in the burst to finish in under one second. Run
large tests individually to avoid competition for CPU and disk.


The stage 3 checks include enumerating every remaining assignment for small
graphs, broken requirements, shared slots, aliases, cycle reachability,
changes during a day and historical reads after restoration. For the
stage 2 migration, use a disposable accepted stage 2 service on port 8082.
The test resets it and compares specific replies and the floor after two
transfers. The separate chain check exercises 300 deployments, 3,000
releases, 600 advisories and a 30-package dependency cycle with 29 and
30 slots, including a burst with 49 concurrent reads.

```sh
EXPOSURE_STAGE2_PORT=8082 python -B -m unittest -v test_stage3.History.test_stage2
EXPOSURE_CHAIN=1 python -B -m unittest -v test_stage3.History.test_chain
```

For the tight-budget regressions alone, run
`python -B -m unittest -v test_budget`. The HTTP cases include 23 and
30 installed packages with one slot too few and with the exact budget.
They check the one-second request limit and the selected library ranges.
Additional cases cover alternative libraries, one library shared across
clients, a prepaid older target and a fully prepaid extension.

Stage 4 adds a deterministic comparison with literal event replay across
903 pairs of effective and observation dates. The HTTP checks exercise
short-lived gaps, out-of-order reports, flags, revisions, accepted risk,
failed and partially applied bundles, refusals, restart and a second
instance. The stage 3 transfer check **resets** the specified disposable
source. The long-history check times core operations independently of
HTTP and SQLite, using 54,000 full scans, 300 late corrections, 3,000
releases and 600 advisories. Run these separately.

```sh
EXPOSURE_STAGE3_PORT=8083 python -B -m unittest -v test_stage4.Revisions.test_migration
EXPOSURE_RETRO=1 python -B -m unittest -v test_stage4.TimelineCases.test_full_history
```

For independent dependency groups run `python -B -m unittest -v test_components`.
The HTTP cases time an impossible three-package cycle and a one-range
change that makes it feasible. They vary names and release order, include
unused helper versions connecting the groups, and reach 30 installed
packages. A separate check enumerates feasible combinations when groups
compete for slots or some destinations are already paid for. The connected
cycle test uses 107 releases, three different installed SDK versions and
thirteen clients constraining the same SDK. It checks an impossible plan
and a feasible one-range change under the one-second request limit.
