# SoloForge | How three agents decided what to ship

**What should count as a fix?** I wanted a second agent to challenge the assumptions behind each change. In [Room 4](room-4.json), the Checker proved a repair worked, then found a second timeout on the very same commit. The Planner waited for both original inputs to pass on one revision before accepting it.

| Review in three minutes | Where to start |
|---|---|
| Factory · 25% | [Try the release rule offline](#try-the-release-rule-offline), then [rebuild the team](#build-a-new-factory). |
| Agent Teamwork · 25% | Find #503, #553, #693, #695 and #772 in [Room 4](room-4.json). [Match the agents to their replies](#what-actually-happened-in-band). |
| Exposure · 30% | Compare the [paired workloads](README.md#what-we-measured) with [the case that still fails](#the-unresolved-room-3-case). |
| App · 20% | [View the two screen sizes](README.md), then follow the [Stage 2 instructions](stage-2/RUN.md) to change the filter. |

## Try the release rule offline

From the **entry root** with CPython 3.12, use these commands in order. They need no credentials, models, services or Docker. The [reference](factory-reference/REBUILD.md) contains selected host code and a post-run exercise. The seats never read this reference.

```sh
cd factory-reference
python3.12 -I -S -B -X utf8 verify.py --entry ..
python3.12 -I -S -B -X utf8 verify.py --exercise
git -C .. ls-tree HEAD -- stage-1 stage-2 stage-3 stage-4
cd ..
```

1. **Inspect the record.** Expect four full exports, 1,867 unique events, three mandates, 12 sessions and 48,083,418 tokens. The verifier checks file hashes, usage and 15 selected event references in Rooms 3 and 4. Compare the Git output to [the four tree IDs](#product-identity). A matching archive establishes consistency with its pins. It cannot establish authorship on its own.
2. **Exercise a decision.** A failed sequence remains open when a different test passes. Replaying the original steps closes it on the repaired revision. Moving to an untested revision invalidates that decision. The exercise uses synthetic inputs.
3. **Choose the next task.** To retest the delivered services, use a [fresh clone](#recheck-an-existing-delivery). To run another team, follow the six steps below. A new run needs the operator components listed below. It produces its own history, costs and output.

## Build a new factory

If I were setting up SoloForge for another project, I would keep the three roles, independent review and the ability to return, repair and retest work without human intervention. I would let each team choose its models, tools, budget and acceptance criteria to fit the task.

The reference supplies [role grants and input schemas](factory-reference/catalogue.json), [source provenance](factory-reference/provenance.json), and examples of metering, evidence storage and replay. The operator supplies the BAND connection, runtime launcher, live tool handlers, task runner, private storage and usage collector. I have not verified an independent team's end-to-end installation.

### 1. Prepare the organizer environment

Use Git, CPython 3.12, Chromium, Linux containers with a private network, BAND Desktop and three authenticated Codex seats. The original machine ran Windows with Ubuntu 24.04 under WSL2. Use the Linux shell for these examples. Start in an empty parent directory outside the entry. Keep the organizer checkout read-only to agents. The host resolves the official task files under `starfield-buildathon-2026/challenges/` and checks their digests.

```sh
git clone https://github.com/band-ai/starfield-buildathon-2026.git starfield-buildathon-2026
cd starfield-buildathon-2026
git checkout --detach eaa253c6a54a2c5bb65bc094519f5508f76f1979
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r harness/requirements.txt
python -m playwright install chromium
python -m harness --help
```

Use two CPUs and 3 GiB per isolated service. Keep the runner image ID and its configuration, filesystem layers, architecture and OS in the private baseline. Compare them before and after each job. Tags can move during a rebuild.

### 2. Give the first room one empty commit

From the organizer directory, use a **new** sibling `band-work` for this exercise. Supply the operator's own Git author identity through normal Git settings. Start again in an unused parent if the path already exists. Do not perform these steps in an entry clone.

```sh
(
  set -eu
  WORKSPACE="$(cd .. && pwd)"
  RESULT="$WORKSPACE/band-work/result"
  mkdir "$WORKSPACE/band-work"
  git init -b main "$RESULT"
  git -C "$RESULT" config --local core.autocrlf false
  git -C "$RESULT" commit --allow-empty -m "Empty baseline"
  git -C "$RESULT" rev-list --count HEAD
  git -C "$RESULT" ls-tree --name-only HEAD
  git -C "$RESULT" status --porcelain --ignored --untracked-files=all
)
```

The last three commands should print **1**, then two empty results. A repository without a commit fails the first-room check. Keep controls and evidence outside the product. For later rooms check that the prior acceptance is an ancestor of the current commit and all earlier stage trees still match.

### 3. Create and bind the seats

I chose GPT-6.3 Astra at `xhigh` for all three seats. My goal was to deliver the best work we could within the time and budget available. I valued the agents’ ability to reason through difficult problems, make sound decisions independently and perform consistently throughout the run.

Create the three identities in BAND Desktop. Load the original mandates linked below. For the same configuration, set each seat to `gpt-6.3-astra` at `xhigh`. Verify both values in each session’s startup record. Enable native tool calls and results. Invite the same three identities to four new private rooms. Activate only one room at a time.

| Seat | Owns | Boundary to check before dispatch |
|---|---|---|
| [SF Planner](mandates/sfplanner.md) | Assignment, returns and release decision | Cannot accept a revision without the Checker's matching review. |
| [SF Builder](mandates/sfbuilder.md) | Implementation, development comparisons and commits | Only this seat can write the active stage, using the previous file digest. |
| [SF Checker](mandates/sfchecker.md) | Independent tests, replay, measurement and review | Can reject the build and cannot edit the product. |

At launch, assign each room and seat pair its own authenticated `CODEX_HOME` and empty thread. This yields 12 sessions. Check that personal instructions, saved memory and unrelated skills are absent. Keep seat working directories read-only. Set approvals to `never` and disable shell and external network tools. The code tool can sequence permitted operations. BAND handles messages. The host provides runtime connectivity, starts tests and stores receipts.

### 4. Wire the host and prove the boundaries

Launch a `workshop` MCP server over standard input and output per seat. The **host** binds role, room and stage before any request. Expose only that role's operations. Use [the sixteen calls](#the-host-contract) below to implement the handlers. Deliver actual mentions and responses through BAND. The host checks calls and records evidence. It never supplies a repair or impersonates an agent.

Keep the scope file, a single SQLite meter and the write-once job store outside the seat directories. Before dispatch, use disposable fixtures outside the four rooms. A Checker write, a stale Builder digest and an unknown call must fail without changing the tree. An incomplete replay must leave the failure open. A changed receipt or changed commit must stop acceptance. Check that a tool result appears in a full rehearsal export and that the usage collector can identify its session.

#### Connect the reference components

Follow a single synthetic repair before connecting paid seats. [The exercise](factory-reference/verify.py) calls [the small example](factory-reference/factory/witness.py) with a temporary store. It also accounts for 15 synthetic tokens as 5 uncached inputs, 7 cache reads and 3 outputs. Use that example to check the boundaries below.

| Connection to implement | Starting point in the reference | What the operator must provide |
|---|---|---|
| Bind each native turn to one session | [TurnBarrier](factory-reference/factory/desktop_turn.py) matches a start response and a start event by thread and turn. | Attach the BAND runtime, carry both identifiers and keep a completed turn closed. |
| Check budget before work and reconcile afterward | [Meter](factory-reference/factory/desktop_meter.py) and [count_tokens](factory-reference/factory/analysis.py) read two representations of usage. | Connect native counters and the private log collector. Reject an unexplained difference. |
| Run an independent case | [parse and exercise](factory-reference/factory/desktop_behavior.py) validate the steps and compare observations. | Provide isolated service instances, a disposable client and the task's reference results. |
| Repair a failed sequence | [repeat, pending and enforce](factory-reference/factory/desktop_retest.py) link a repair to its original failure. | Supply a private job store and a clean snapshot of the proposed commit. |
| Decide whether to ship | [Fingerprint and comparison functions](factory-reference/factory/analysis.py) illustrate how the host binds evidence. | Recheck the required receipts and commit at both review and acceptance. Record the decision in BAND. |

The individual files include excerpts. Use [the source inventory](factory-reference/provenance.json) to distinguish copied modules from partial ones. The example validates selected rules. It leaves live message routing and service execution to the operator.

### 5. Start the shared meter

Set one **14,400-second** work deadline and a **51,000,000-token** limit including cached input. Set idle expiry to **15,600 seconds**. The extra 1,200 seconds are for closing records only. [Admission and reconciliation](#time-and-cost) give the stage limits and closeout procedure. A new room inherits the clock and balance.

### 6. Dispatch once and wait for the decision

Use the prescribed task for the current stage as the only human message. The Planner sends the full assignment to the Builder, then the requirements and returned commit to the Checker. A rejection travels back through the Planner. The Checker tests the repair, seals the evidence and reports it. The Planner compares the evidence with the original requirement before accepting. If the evidence is insufficient, stop and preserve the reason.

Download **the full session** from the BAND Console after each stage. Keep `room-1.json` through `room-4.json` unchanged at the root. Omit `room.json` in this layout. Carry forward the accepted product and applicable requirements. Leave previous messages, test conclusions and memory out of the next room. [Organizer instructions](https://github.com/band-ai/starfield-buildathon-2026/blob/eaa253c6a54a2c5bb65bc094519f5508f76f1979/docs/participant-guide.md#L569-L577)

### Recheck an existing delivery

Use a different parent directory with a second organizer checkout prepared as in step 1. Place a fresh clone of the delivered repository at `../band-work/result` relative to that checkout. Run the following from the organizer root. This path needs no login to any seat.

```sh
python -m harness check ../band-work/result --track exposure
python -m harness run --track exposure --repo ../band-work/result --all --mode isolated
git -C ../band-work/result ls-tree HEAD -- stage-1 stage-2 stage-3 stage-4
```

Check for four consecutive stage declarations and four matching trees. An earlier clean clone of the **product** passed 8, 20, 26 and 32 cumulative public checks. The final entry layout needs its own check after assembly. The [local workloads](README.md#what-we-measured) were measured after the rooms closed.

## The host contract

If the same agent writes both the implementation and its tests, one misreading can survive both. That is why I separated the roles.

I want the host to enforce the rules with a clear pass or fail. It should check test results against explicit criteria, require the original failing test to pass on the repaired revision, and enforce the budget and deadline. The Checker designs independent tests and judges whether the implementation meets the requirements. The Planner makes a separate assessment, using the original requirements and the evidence the Checker collected.

Bind each server process to a private manifest containing the room, active stage, role, allowed handles, task hashes, prior tree, writable root, clock, budget and runner identity. Resolve those values at launch. Reject unknown arguments, out-of-scope paths, stale revisions and wrong-room calls before executing. Seat workspaces stay read-only. The Builder's server alone may change the active product tree.

Each row names a call, who may make it and the principal success fields. Use the [machine-readable arguments](factory-reference/catalogue.json) to reject missing or unexpected inputs. Fail closed on a wrong role, wrong room, stale revision or malformed request. The host keeps complete records even if a Console preview truncates a response.

| Call | Seat | Return to the caller |
|---|---|---|
| `sf_status()` | All | `handoff, stage, head, has_stage_commit, changes, checks, trials, pending_retests, reviewed, final, development_deltas, evidence, usage, limits, seconds_left, decision_only, decision_total_limit` |
| `sf_list()` | All | `files` with byte counts and digests |
| `sf_read(name_of_file, offset)` | All | `name_of_file, content, bytes, next_offset` |
| `sf_spec()` | All | `stage, specification` |
| `sf_previous(stage, name_of_file, offset)` | All | `files` or the four read fields, restricted to accepted material |
| `sf_assignment(stage)` | Planner | `stage, specification, task` |
| `sf_inherit()` | Builder | `files` after copying the last accepted stage into the empty next stage |
| `sf_write(name_of_file, expected, content)` | Builder | `name_of_file, bytes` after checking the old SHA-256 or `new` |
| `sf_commit(message)` | Builder | `parent, revision, changed` for the active stage only |
| `sf_check(revision)` | Builder or Checker | `revision, stage, by, passed, receipt, suites, overshoot` and development results where applicable |
| `sf_probe(revision, steps)` | Checker | `receipt, revision, planned, observed, observations, passed, transfers` |
| `sf_retest(revision, receipt)` | Checker | Probe fields plus `original` identifying the failed receipt |
| `sf_correct_test(revision, receipt, replacement, reason)` | Checker | `corrected, replacement, revision` for a documented test error on the same commit |
| `sf_sample(revision, seed, length)` | Checker | `receipt, revision, case, completed, audit, loss, start_loss, reduction_bp, near_limit, slowest_ms, decision_ms` and any `screens` |
| `sf_verify(stage, revision, basis)` | Checker | `reviewed, stage` after sealing the evidence |
| `sf_accept(stage, revision)` | Planner | `accepted, revision, next_stage`. Each room returned `next_stage=null`. A new room starts separately. |

**First exchange.** Read `sf_status` before acting. Its `handoff.header` uses `SF stage=<n> base=<base> head=<head>`. Keep `previous_accepted` available separately. In [Room 1](room-1.json), compare status at #6 to the assignment sent at #14. Use full commit IDs for calls. The short prefixes in the tables are for readers. Read `pending_retests` and `evidence` directly when deciding what remains. Lists of recent checks and trials can be partial.

**What changes with the task.** Roles, write controls, receipt matching and the meter can stay. The evaluation client, allowed fixtures, reference policy and required comparisons are specific to this task. The Builder saw matched development results for three cases in each of Stages 1–3 and four in Stage 4. The Checker used a separate fixed set with 3, 3, 4 and 5 cases respectively, including both 90-day and 180-day inputs. The host listed required cases in `sf_status.evidence.pending_samples`. It ran one service evaluation at a time and rejected a new sample with 900 seconds or less remaining on the deadline. The Checker also designed additional behavioral probes. These measurements inform decisions. The seats choose the implementation. Replacing the task requires a new adapter and oracle. Broad reuse is still unproven.

**Runtime template.** The commit tool supplies a fixed five-line Python 3.12 Alpine Dockerfile when absent. It sets the working directory, copies the stage, exposes the port and starts the application. The Builder wrote the service and its run instructions. See the first commit results at #82, #124, #125 and #155 in the respective rooms.

### Decide when a failure is closed

1. **Record a test.** Bind the room, role, full commit, case and original input to a job. Build from the requested stage alone. Use a separate receiver for transfers. Apply the 1,000 ms client deadline to each applicable request. Store ticket, observations, result and summary separately as write-once records outside the product.
2. **Describe a sequence.** The Checker sends 1–128 steps as a string, at most 36,000 UTF-8 bytes, with at most 32 distinct referenced replies and 135,000 ms in combined step limits. Use [the step parser](factory-reference/factory/desktop_behavior.py) and the [Checker mandate](mandates/sfchecker.md). Validate before execution. A rejected definition gets no test credit.
3. **Repeat the original.** On a repair, require the failed revision to be an ancestor of the new commit. The host retrieves the saved steps by receipt, checks digests and repeats the whole sequence. A different passing test cannot clear the receipt. Recheck all required links for each candidate. A documented test correction preserves the old observation. It cannot erase a real timeout. See [the replay code](factory-reference/factory/desktop_retest.py).
4. **Measure before signing.** Require all fixed checks on this clean commit to pass, including a Checker run. Require two distinct standalone groups with successful, independently calculated value assertions, required transfers and continuity checks. Complete the fixed samples with no failures or missing evidence. Express each matched improvement in basis points. Require a positive sum, record the integer floor of the mean, the worst value, and the positive and total counts. Keep regressions visible.
5. **Bind the decision.** In 12–2,200 characters cite every current sample receipt. Prefix a receipt with `latency` for a near-limit result, `regression` for higher loss on the same case, `tradeoff` for a nonpositive improvement and `browser` for screen evidence. Use a literal space after each tag. The Checker signs once. The Planner recomputes the fingerprint and checks the same evidence and revision before accepting.
6. **Stop on uncertainty.** Preserve code, receipts, failure reason and usage if a limit, incomplete record or unrecoverable service error blocks work. A sealed review cannot take another probe. [Room 3](#the-unresolved-room-3-case) shows the cost of that rule.

Hash files as raw bytes with SHA-256. For review fingerprints serialize finite JSON with sorted keys, ASCII escapes and compact separators, then encode as UTF-8. Room seals use the same rules with Python's default separators. Preserve the original steps string separately. Parsing and rewriting that string can change its digest.

## What actually happened in BAND

The Planner addressed the Builder with the current assignment, then addressed the Checker separately with the requirements and a specific revision. Each replied to the Planner. The exported record contains 15 handoffs in 112 fragments. Check the original mentions and tool results together. The position of a result below is its one-based index in the export's `messages` array, including joins.

In each room #4 is the owner's single dispatch. The records show no subsequent human direction. In each pair below the Planner sends the first addressed message and the named seat sends the first addressed reply. The verification and acceptance name the same full revision.

| Export | Events | Builder exchange | Checker exchange | Verify → accept | Commit |
|---|---:|---|---|---|---|
| [1](room-1.json) | 243 | #14 → #137 | #145 → #214 | #213 → #240 | `d08aa16a4b` |
| [2](room-2.json) | 345 | #18 → #199 | #209 → #308 | #307 → #342 | `1571dbdfd2` |
| [3](room-3.json) | 504 | #18 → #164 | #176 → #254 | #429 → #501 | `b1dd63f191` |
| [4](room-4.json) | 775 | #22 → #264 | #280 → #368 | #739 → #772 | `302ec8ea29` |

| Return | Planner sends work back | Repair and independent replay | Decision |
|---|---|---|---|
| [Room 3](room-3.json) #247, #254 | #264–289 | #331 · `2de55e99a5 → b1dd63f191` · #373 | #429, #432 · accepted #501, limit recorded #503 |
| [Room 4](room-4.json) #365, #368 | #384–408 | #456 · `5dd4f86056 → b46b5ec98a` · #503 | #553 found another failure. #556 returned the work again. |
| [Room 4](room-4.json) #553, #556 | #572–596 | #636 · `b46b5ec98a → 302ec8ea29` · #641–673 back to Checker · #693 and #695 | #739, #742 · accepted #772 |

**How the audit counted events.** The four exports contain 1,867 unique entries and 860 tool calls paired with results. We matched by event ID. Room 4 entries #653 and #654 share a millisecond and appear in a different order in the local trace. We preserved the exported order. The 201 local task events absent from the Console files are excluded from the exported count. Two invalid test definitions (Room 3 #387 and Room 4 #533) were refused before execution. Their replacements at #389 and #535 produced receipts.

### Replay fingerprints

The first two repairs changed how the search handled infeasible choices and independent groups. The third retained propagated constraints and considered the tightest choices first. The [repair table](README.md#the-repair-trail) identifies the failing step and time for each. The failed requests reached the client deadline. A timeout leaves their completion time unknown.

| Failed receipt | UTF-8 bytes | Linked passing receipts and previously failing request |
|---|---:|---|
| `probe-855b859f1177` | 28,912 | `probe-b52ba47cba23` · 6.612 ms |
| `probe-70de657d4247` | 21,800 | `probe-63112b6b0853` · 6.799 ms and `probe-dd30e1b780c1` · 5.819 ms |
| `probe-70330af2ce9a` | 30,891 | `probe-69ee129e73e1` · 6.770 ms |

The Console exports truncate long tool results. Look up the tool event to identify the operation and revision, then read the Checker’s message for the receipt IDs and timings. In Room 3 use #254 and #432. In Room 4 use #368, #556 and #742.

The host saved the following SHA-256 values for the three sequences in table order. The post-run audit compared the exact serialized steps in the failed and replayed tickets. The revision, timing and response bytes can change. Comparing the complete tickets requires the private host records.

```text
0b81490ded103ea9568fe14aeeb52f9aad2a3bfe2473558f85dee6534751d07e
5a60197c63a0aa70e1ffbe5f3c34c364448fde36ed9e6f278e68cbc12bb46f3c
305a7436d73ea89e4397182766b8cbfb63203aba7e3eb2a1fac1f15dca2a2a32
```

### The unresolved Room 3 case

In [Room 3](room-3.json), the Checker signed its review of `b1dd63f191` at #429. Before final acceptance, the Planner requested two more tests on that same commit (#460–487). At #494 the host blocked the first test before step one because the review was already sealed. At #497 the Checker explained why it had stopped. Neither test ran in the room. The Planner accepted the existing evidence at #501 and recorded the gap at #503.

After the room closed, we reconstructed the second case, `128-B`, from the Planner’s description. We inferred three changes to the constraints and removed one assertion. Stage 3 timed out in all three cold trials. Stage 4 completed the reconstruction in a median of **5.95 ms**. These later trials do not tell us exactly what would have happened in the room.

**What I would change.** I would keep the Checker’s signed review intact and let the Planner request additional tests until final acceptance. The Checker would record those results separately. If a new test failed, the Planner would send the work back to the Builder. The Checker would then replay the original failure on the repaired revision before the Planner could accept it.

## Time and cost

**Run window.** The host launched at 21:54:33 UTC on 20 December 2026 and closed at 00:49:38 UTC on 21 December. Elapsed time was **2 h 55 m 05 s**. First dispatch to close took **2 h 53 m 04 s**. Adding the four within-room spans gives approximately **2 h 41 m 13 s** for seat text, or **2 h 43 m 04 s** when tool events are included. These local measures leave the official timing decision to the organizer.

**Admission.** Serialize checks in one ledger before each turn. At stage `n` the cumulative ordinary ceiling is `12,000,000 × n` tokens, with cumulative limits of `450,000 × n` uncached input and `150,000 × n` output. The **80-turn limit applies to each stage separately**. Room changes never replenish spent tokens or time. See [the meter](factory-reference/factory/desktop_meter.py).

Once the ordinary total is reached, require the review binding and no busy seat before admitting a decision. In Rooms 1–3 only the Planner can make one decision, capped at `min(total at admission + 750,000, (n + 0.5) × 12,000,000)`. This draws on the next stage. In Room 4 allow the Checker then the Planner, or the Planner alone, within a 3,000,000-token reserve. The combined ceiling stays at 51,000,000. All other limits still apply. Reconcile actual usage after every turn.

**Reconciliation.** The host reconciled 564 usage records across 12 sessions with the organizer's [usage file](usage.json). The Planner used 6,040,739 tokens, the Builder 24,492,390 and the Checker 17,550,289. Together they used **48,083,418 of 51,000,000 tokens** (94.3% of the limit I set for this run), leaving 2,916,582. Cached input counts once. Reasoning output is already included in output.

| Category | Tokens | USD per million used for comparison |
|---|---:|---:|
| Uncached input | 1,360,965 | 8.00 |
| Cached input | 46,466,790 | 0.40 |
| Cache writes | 0 | — |
| Output | 255,663 | 40.00 |

At the comparison rates recorded on 18 December 2026, the API equivalent comes to **$39.70**. I used my existing ChatGPT Pro subscription and paid no additional fee for this run. The estimate excludes earlier rehearsals and does not allocate a share of the subscription price.

To reduce cost, I would first eliminate duplicate work and trim unnecessary context from each seat’s input. I would then try a lower reasoning effort and keep it only if the quality of the work held up. I would protect independent testing and the Planner’s final review in either case.

### Close twelve sessions without double counting

For a new run, map each room and seat to exactly one closed log. Deduplicate by session ID. Investigate differing copies before counting. Use a private `DEDUP_HOME` containing only the twelve selected logs under `sessions/**/*.jsonl`. Set `WORKSPACE` to the absolute workspace recorded by the runtimes, preserving its Windows or Linux path spelling. Set `FRESH_AUDIT` to a new private output directory. From the activated organizer checkout run the following.

```sh
python -m harness usage "$WORKSPACE" --home "$DEDUP_HOME" --out "$FRESH_AUDIT/usage.json"
```

Compare the counted sessions and per-model totals with the ledger. Any mismatch stops closeout. Keep session logs private. A reader auditing the existing delivery uses its original `usage.json` and the offline verifier instead. The session total for a new task can differ.

## What earlier rehearsals taught me

I learned the most from the model safety reviews that interrupted several early rehearsals. When one seat stopped, the whole team could stall. If I started again, I would first work out how to keep the team running reliably, handle failures and let the agents recover from routine interruptions on their own.

V6.1 could preserve the latest commit, receipts, usage and reason for a stop. That record helps diagnose an interruption. The [repairs in Rooms 3 and 4](#what-actually-happened-in-band) show the agents correcting product defects during a live run. They provide no evidence of automatic recovery from a model refusal.

## Product identity

The factory baseline was `d8c2cb97d88493ec00338d69b3e685fb72e0ce78`. The last product commit was `302ec8ea29d967865b4f7b4e5b885461602dae82`. Compare the four tree IDs below with the output of `git ls-tree`. A documentation commit may change the repository tip while preserving every delivered product byte.

```text
adfe6a638eb7578c96f72778d3d9efa314a2d1c4  stage-1
f7463a385088a48618052f65023666b77dd5382e  stage-2
d157a47e75ea4bfba776a96a2cd9c078c890eb3d  stage-3
326f75862640c8edef024616f22ac031fcf3265f  stage-4
```

[Official participant guide](https://github.com/band-ai/starfield-buildathon-2026/blob/eaa253c6a54a2c5bb65bc094519f5508f76f1979/docs/participant-guide.md) · [Results and evidence index](README.md)
