# Exposure

Run these commands from this directory with Docker.

```sh
docker build -t exposure-1 .
docker run --name exposure-1 -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-1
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
container with `docker start exposure-1` to retain the database. Removing
the container also removes its writable layer.

The test endpoints are unauthenticated and exports contain all tokens.
Keep the service isolated and protect backups like credentials. To transfer
between two running instances on ports 8080 and 8081, run

```sh
curl -fsS http://127.0.0.1:8080/_test/export | curl -fsS -H 'Content-Type: application/json' --data-binary @- http://127.0.0.1:8081/_test/import
```

The versioned envelope carries a base64 stream of length-prefixed compressed
records and a SHA-256 HMAC. The default format key is common to independently
built instances. It detects changes during transfer but is public to readers
of the source. To authenticate transfers across a private group of instances,
set the same private `EXPOSURE_TRANSFER_KEY` on all of them. A failed import
leaves the current database and in-memory view intact. Export size, fresh
export time, import and startup replay grow with recorded history. An
unchanged export is cached. Ordinary requests use indexed retry lookups.

## Planning

Each advisory occupies one bit. Each deployment groups open bits by day
opened. Replacing a scan retains the intersection and assigns today's date
only to new bits. Summaries cache cumulative weights ordered by deadline.
An exploitation flag invalidates the relevant weights immediately.

For each eligible deployment and package, compare all newer release profiles
that close something. Count retained overdue penalties and exposures opened
by the target. Rank pairs by total risk removed over the estimated wait
for another chance to patch. Use the days to the next window, with a floor
of half the time to drain today's candidates at today's capacity, rounded
up. Cap the horizon at a week. Hold the known feed fixed and include the
exact day each retained exposure becomes overdue. This heuristic can miss
a change in future capacity or an intervening independent deployment.

Prefer the newest equal-cost target. This can avoid a second patch for
a later advisory covering older releases, at the cost of fewer remaining
upgrade options. Break ties between pairs by deployment and package. Retain nonpositive gains when needed to fill slots. The planner
does not change installations.

Disjoint ranges become intervals over sorted releases. A difference array
charges each range once, with a separate correction for overdue exposures.
The planner reuses decisions with equal version profiles, horizons and late days.
For D deployments, V releases and A total advisory ranges, even distinct
profiles require at most O(D × (V + A)) work for target evaluation, plus
index construction and sorting the eligible pairs.

## Extra checks

With Python 3.12, run `python -B -m unittest -v test_service`. Tests start
temporary instances on loopback, exercise hard-stop recovery, an independent
restore, concurrent writes, query boundaries and exposure transitions, then
remove their temporary databases. To also generate 54,000 complete scans,
3,000 releases, 600 advisories and 180 plans on a disposable instance, run

```sh
EXPOSURE_STRESS=1 python -B -m unittest -v test_service.Api.test_volume
```

This longer check prints client-observed plan, export and import timings.
It checks a final risk of 4,500,000,000 before and after the transfer.
