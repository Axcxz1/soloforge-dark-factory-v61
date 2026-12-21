# Rebuild the three roles

Start with a test you can run without an account. Then decide whether you want to inspect the delivered run, reproduce the product checks, or build a new factory. Only the last of those needs agents. This directory is an optional, post-run reference. No seat read it.

## 1. Reproduce one acceptance decision offline

From this directory use CPython 3.12 with its standard library. On Windows replace `python3` with `py -3.12`. Check the files you received against a trusted copy before running code. An adjacent checksum file can reveal a broken copy but cannot establish authorship.

```sh
python3 -I -S -B -X utf8 verify.py
python3 -I -S -B -X utf8 verify.py --exercise
```

The first command verifies the inventory and role grants. The second uses a temporary directory and two simulated reads. On one revision the replies disagree. On the next revision both replies agree. That pass alone must leave the earlier failure open. The verifier then retrieves the exact stored steps by receipt and checks a linked replay. Approval must still fail on a third, untested revision. The exercise also checks matching of comparison inputs and reconciles two views of one synthetic token counter. No model, room, service, container or real session is opened.

To inspect the original files in a checkout where this directory sits under the repository root, run

```sh
python3 -I -S -B -X utf8 verify.py --entry ..
git -C .. ls-tree HEAD -- stage-1 stage-2 stage-3 stage-4
```

Compare the four tree IDs with [pins.json](pins.json). The first command reads the four full exports, three mandates and one usage file. It checks their bytes, distinct event IDs, selected handoffs and the token sum. It never prints room content. It cannot recover private job files, prove latency or certify the entire repository. For the product use the independent fresh-clone instructions in the entry's FACTORY document.

## 2. Set up an independent factory

This is an implementation guide for a team supplying its own BAND and host integration. There is no ready-to-run live adapter in this directory. A stock role with unrestricted shell access would break the separation of duties. Keep the original submission away from the new workspace.

1. **Prepare the operator environment.** Use Git, CPython 3.12, a Linux Docker engine capable of isolated networks, the organizer's runner and its browser dependencies. The recorded host used Windows and Ubuntu 24.04 under WSL2. Keep the organizer checkout, a fresh workspace with an empty result repository, and private operator state in three separate roots. Test a disposable service before introducing a task. Keep an independent local reference to the runner image so a rebuild cannot invalidate the pinned environment. Stop on an identity mismatch.
2. **Create the seats.** In BAND Desktop create SF Planner, SF Builder and SF Checker as dedicated Codex seats. Give each its corresponding original mandate from the entry. Record the actual handles, enable native tool activity, and add all three to four fresh private rooms. Confirm all three are present before dispatch. The run used `gpt-6.3-astra` with `xhigh` on every seat. Confirm the negotiated model and effort. A fallback changes the experiment.
3. **Bind identities.** Supply one empty, separately authenticated runtime home per seat per room via the launch environment. Use a new thread and an isolated read-only working directory. Verify effective settings after startup. Disable memory, personal instructions, unrelated skills, extra tool servers, shell access and seat network tools. Retain the host's BAND transport and required model access. Use noninteractive denial of out-of-scope actions. Never copy login material between seats or into a checkout.
4. **Bind one tool server per role.** Expose a standard-input/output MCP server as `workshop`. Read a private operator-controlled scope at launch. Select the role grant list from [catalogue.json](catalogue.json) on the server. Reject extra arguments, unknown tools, inactive stages, mismatched revisions and paths outside scope. Never take the caller's role or workspace from a model request. Bind the actual room ID, three handles, current stage, pinned task hashes, allowed paths, predecessor tree, operator clock, image identity and execution profile before accepting any call.
5. **Keep evidence outside the product.** Store manifests, raw job inputs and observations, hashes, permissions, a shared SQLite meter and session bindings outside every build context. Permit one expensive evaluation at a time. Permit code changes only via the Builder's version-checked write operations. Never allow a role to edit a receipt. Do not load the review kit as a seat instruction.
6. **Rehearse with an unrelated task.** Test stale file rejection, disallowed role calls, a failed check that survives an unrelated pass, a successful linked replay and a refusal on a later untested revision. Test a repeated session ID, an expired deadline and a missing counter. Verify that a complete export contains real addressed handoffs and tool activity. Discard rehearsal state before a new run.

## 3. Implement the host contract

The 16 operations overlap across roles. The catalogue supplies the actual input schemas. Bind each operation to the following server-side behavior.

| Access | Operations | Enforced result |
|---|---|---|
| All three | `sf_list` · `sf_read` · `sf_status` | Bound reads and the current revision, sizes and file digests. |
| All three | `sf_spec` · `sf_previous` | Current authorized requirements and bounded prior material. No future task access. |
| Planner | `sf_assignment` · `sf_accept` | Read the assignment, then verify the current revision and sealed review before accepting. |
| Builder | `sf_inherit` · `sf_write` · `sf_commit` | Inherit only accepted code. Require the previous digest or `new` for a write. Commit only the active stage. |
| Builder and Checker | `sf_check` | Independently check a fixed snapshot. Return a receipt even when a check fails. |
| Checker | `sf_probe` · `sf_retest` | Execute declarative steps. Retrieve the original input from a failed receipt for a repeat. |
| Checker | `sf_correct_test` | Record a reason and linked replacement for a demonstrably incorrect test. Preserve the original result. |
| Checker | `sf_sample` · `sf_verify` | Compare matched inputs, validate evidence and seal a review for this revision alone. |

The job protocol can be implemented without importing any challenge-specific code into a seat.

* Pin the requested Git revision and record case identity before launching a job. Provision independent instances, including a clean receiver for a transfer. Run the checks from an external client. Build the service from its stage directory alone. The recorded service limit was two CPUs and 3 GiB. The normal per-request client deadline was 1,000 ms.
* Keep the ticket, raw observations, result and summary as distinct write-once files. See [practice_core.py](factory/practice_core.py) for the actual publication primitives. In [desktop_retest.py](factory/desktop_retest.py), `load` rechecks file digests and observations. `repeat` retrieves the failed input. `pending` and `enforce` stop a partial or unrelated pass from approving a fix. The sequence digest covers the exact UTF-8 bytes of the saved steps string, without reparsing and reformatting it.
* Use SHA-256 over raw file bytes for files. For a review fingerprint use sorted JSON keys, compact separators, ASCII escaping and finite numbers only, encoded in UTF-8. Room seals use Python's default separators with the same sorting, escaping and finite-number rule. The meter's policy digest uses its own ordered field list in [desktop_meter.py](factory/desktop_meter.py).
* Require cumulative public checks and distinct independent assertions. In this run at least two standalone successes had to differ in value assertions, alongside transfer and later-stage continuity checks. Development comparisons used three fixed cases per revision in each early stage and four in the last. Keep independent review cases separate. Compare like with like, require a positive mean improvement against a reference, and explain exceptions. Replace both the measurement fixtures and their oracle when changing tasks. The generic pairing arithmetic is in [analysis.py](factory/analysis.py).
* After verification bind the review to the revision and receipt set. The Planner rechecks the binding before acceptance. A signed review is closed. Record any blocked extra request as such. On an unresolved error stop, preserve receipts and account for spent work. Do not resubmit the same dispatch.

## 4. Enforce one clock and one balance

| Setting | Value and use |
|---|---|
| Work deadline | 14,400 seconds from chain start or an earlier operator cutoff. Carry the original deadline across rooms. |
| Idle threshold | 15,600 seconds, including 1,200 seconds for cleanup only. |
| Overall admission | 51,000,000 tokens including cached input once. Four ordinary increments of 12,000,000 and a final 3,000,000 reserve. |
| Cumulative increments | 450,000 uncached input, 150,000 output and 80 turns per stage. The extended profile in the meter overrides the base constants. |
| Review decision | Use the pinned decision start for temporary borrowing. A later reading cannot move the boundary. See `decision_limit` in the meter. |

The host must serialize admission before each turn and reconcile actual usage afterward. Provider reporting can lag. A local threshold cannot guarantee a provider invoice. Check all previous sessions for reuse, carry prior totals and bind a unique seat session before the first turn in each room. Keep cached input inside the total exactly once. Do not add reasoning output a second time. On closure use a private, deduplicated collection of closed session logs for the organizer's usage tool. Compare its counted sessions and per-model totals with the host ledger. Keep the resulting report intact and keep the raw logs private.

## 5. Run the collaboration

Issue a single current task to the Planner in each new room. The Planner addresses the Builder with the complete requirements. The Builder replies with a revision. The Planner addresses the Checker separately with the same requirements and revision. A rejection goes back through the Planner with evidence. A correction has to pass the original linked check and all required checks for the new revision. Only the Planner can accept the verified revision. Finish the room report before moving on. Carry accepted code and applicable requirements forward. Leave conversation history, conclusions, personal configuration and saved memory behind.

## What this reference contains

[Provenance](provenance.json) distinguishes byte-exact files from excerpts with new imports. The synthetic exercise and the local verifier are review aids. They demonstrate specific controls. A new team still supplies a trusted host, runtime launch bindings, the live MCP handlers, a task-specific evaluation client, the BAND connection and the usage collector. Native synchronous tool events and original histories must come from its own run. This kit supplies no product code, contest inputs, personal account data or reusable access material.
