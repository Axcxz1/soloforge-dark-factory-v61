# SoloForge | Three agents, four stages

**The first fix passed. The Checker kept testing.** In [Room 4](room-4.json), the Builder’s first repair passed the original 90-step test. On that same commit, the Checker found a second timeout on step 114 of a new 115-step test. The Planner waited until both original tests passed on the same revision before accepting the work.

I designed SoloForge to see whether three AI agents could catch and fix each other’s mistakes and deliver working software on their own. They built a service that schedules software updates when there is too little capacity to do everything at once. Room 4 showed me exactly why I wanted an independent Checker.

| Three-minute review | What to check | Evidence |
|---|---|---|
| **Teamwork · 25%** | The Checker reported three timeouts and reran the original tests four times. One human dispatch per stage. | [Repair trail](#the-repair-trail) · [Addressed replies](FACTORY.md#what-actually-happened-in-band) |
| **Factory · 25%** | 74 Checker runs, 4,605 steps and 12 reconciled sessions in 2 h 55 m 05 s from launch to close. | [Offline check](FACTORY.md#try-the-release-rule-offline) · [Rebuild](FACTORY.md#build-a-new-factory) · [Cost](FACTORY.md#time-and-cost) |
| **Exposure · 30%** | Local weighted loss reduction of 70.02% on 12 quarters. The final stage gained ground while earlier stages lost some. | [Matched comparisons](#what-we-measured) · [Stage 4 code](stage-4/planning.py) |
| **App · 20%** | Filter the list without losing sight of the fleet totals. | [Try Stage 2](stage-2/RUN.md) · [View source](stage-2/dashboard.html) |

<p>
  <a href="docs/v61-1440-fleet.png"><img src="docs/v61-1440-fleet.png" width="74%" alt="Stage 2 on desktop. The full list has 18 open items, five overdue and five marked exploited."></a>
  <a href="docs/v61-375-filtered.png"><img src="docs/v61-375-filtered.png" width="21.36%" alt="Stage 2 on a phone. Filtering to wren leaves five records and the fleet total stays at 18."></a>
</p>

*Stage 2, synthetic data. The 1440-pixel desktop shows all 18 items. On the 375-pixel phone, filtering to `wren` leaves five matches. The totals still cover the whole fleet.*

## The repair trail

Start with [Room 4](room-4.json). Read entries **365 → 368 → 456 → 503 → 553 → 556 → 636 → 693 → 695 → 742 → 772**. Entry numbers start at 1 in each original export and include joins and tool events. Search for the receipt IDs if a viewer collapses those events.

| Room · sequence | Failure and return | Builder change | Original sequence on repaired code |
|---|---|---|---|
| [3](room-3.json) · 117 of 118 | `2de55e99a5` · #247 `probe-855b859f1177` · returned #254 | #331 `b1dd63f191` · prune infeasible choices and reuse conflicts | #373 `probe-b52ba47cba23` · **6.612 ms** · reported #432 |
| [4](room-4.json) · 89 of 90 | `5dd4f86056` · #365 `probe-70de657d4247` · returned #368 | #456 `b46b5ec98a` · split independent components | #503 `probe-63112b6b0853` · **6.799 ms** · reported #556 |
| [4](room-4.json) · 114 of 115 | `b46b5ec98a` · #553 `probe-70330af2ce9a` · returned #556 | #636 `302ec8ea29` · retain constraints and choose tightly constrained work first | #695 `probe-69ee129e73e1` · **6.770 ms** · reported #742 |

The client stopped waiting at **1,000 ms** each time. The original completion times are unknown. The values above measure the previously failing request within each replay. The final Room 4 commit also repeated the earlier 90 steps at #693 (`probe-dd30e1b780c1`, **5.819 ms** at step 89). All four of these requests returned 201. A post-run audit compared the saved **serialized test steps** byte for byte. The [evidence map](FACTORY.md#replay-fingerprints) explains what an independent reader can verify from the exports.

## What we measured

### In the four rooms

[SF Planner](mandates/sfplanner.md) delivered the requirements and made each release decision. [SF Builder](mandates/sfbuilder.md) owned product changes. [SF Checker](mandates/sfchecker.md) wrote and ran independent tests. Each room began with three fresh Codex sessions. Accepted code and requirements carried forward. Conversation history and agent memory stayed behind.

| Original export | Accepted product | Checker / Planner entries | Distinct sequences on accepted code | Steps | Tokens incl. cache |
|---|---|---:|---:|---:|---:|
| [Room 1](room-1.json) | `d08aa16a4b` | 213 / 240 | 7 | 331 | 4,446,420 |
| [Room 2](room-2.json) | `1571dbdfd2` | 307 / 342 | 8 | 350 | 6,902,599 |
| [Room 3](room-3.json) | `b1dd63f191` | 429 / 501 | 12 | 662 | 14,988,597 |
| [Room 4](room-4.json) | `302ec8ea29` | 739 / 772 | 10 | 669 | 21,745,802 |
| **Total** | **4 accepted** | | **37** | **2,012** | **48,083,418** |

Across all revisions, the Checker ran **74 tests covering 4,605 steps**, including four replays. Of those 74 runs, 71 passed and three timed out. The table counts only distinct sequences on the accepted revisions.

**Time and cost.** The full run took **2 h 55 m 05 s** from launch to close. I used my existing ChatGPT Pro subscription and paid no additional fee for this run. The [12 sessions](usage.json) used **48,083,418 tokens**, including cached input. At the [comparison rates](FACTORY.md#time-and-cost), that works out to an estimated **$39.70** at API prices. Given the improvements I saw over successive rehearsals, I think the time and subscription usage were worth it.

### Independent checks after the rooms closed

The following results come from unchanged product snapshots after delivery. The organizers score their own held-out inputs. The percentages here measure local loss reduction against a starting policy.

| Matched quarter panel | Weight | Development build V4.1 | V6.1 | Difference |
|---|---:|---:|---:|---:|
| Stage 1 | 10% | 54.7% | 53.5% | −1.2 pp |
| Stage 2 | 20% | 61.9% | 60.4% | −1.5 pp |
| Stage 3 | 30% | 75.4% | 74.9% | −0.5 pp |
| Stage 4 | 40% | 73.9% | 75.3% | +1.4 pp |
| **Weighted** | **100%** | **70.03%** | **70.02%** | **−0.01 pp** |

**The trade-off.** On these twelve quarters, weighted loss reduction differed by just 0.01 percentage points. V6.1 lost all six comparisons in Stages 1 and 2, won two of three in Stage 3 and won all three in Stage 4. When two versions perform about equally overall, I’m willing to give up some loss reduction in the earlier stages if the service handles more complex cases more reliably.

I saw that difference in a separate check. We ran seven long Stage 4 sequences three times each, starting a fresh service for every trial. V6.1 passed **21 of 21** trials and V4.1 passed **16 of 21**. The longer four-stage workload below still favored V4.1.

We used three quarters per stage, rounded quarter results and stage means to one decimal place, then applied the weights. V6.1 handled 140,657 calls with a peak of 167.18 ms on this panel. Omitting one quarter at a time gave differences from −0.17 to +0.17 percentage points between V6.1 and V4.1. The three Stage 4 quarters did not cover the `shared` profile. The restart check reused one quarter from the panel.

| Separate checks | Observed result | Scope |
|---|---|---|
| Clean product clone, isolated suites | 8/8, 20/20, 26/26 and 32/32 | The public suites overlap. These counts cover different stage snapshots. |
| Stage 4 restart on the third quarter | **76.72%** reduction over 180 interrupted days. Loss fell from 1,660,396,923 to 386,594,883. **10,176/10,176** readbacks matched. | 39,305 requests, 328.57 ms peak. Two CPUs, 3 GiB RAM, swap off. Restart took 1.298 s separately. |
| Another 180-day workload across four stages | V6.1 **66.07%**, V4.1 **67.91%** weighted. V6.1 matched 150/150 historical reads. | Previously seen input. 76,507 requests for V6.1 with a 459.11 ms peak. |
| Concurrent reads, writes and repeats | **83/83** assertions passed across 20 batches of 50. Peak 259.222 ms. | 12 batches reached 50 simultaneous requests in flight. |
| Long sequences | Stage 4 passed **7/7**. Critical-step medians ranged from **4.78 to 7.00 ms** over three cold trials each. | The reconstructed Stage 3 case `128-B` still timed out in all three trials. |
| Stage 2 browser | **60/60** checks passed at five widths from 320 to 1440 pixels. | Synthetic states. We observed no horizontal page overflow or external requests. |

### Where the scheduler can miss better choices

Stage 1 estimates how long work will wait in the queue. Stage 2 chooses for each installation before combining shared targets. Those choices keep the computation small and can miss better joint decisions. [Stage 4](stage-4/planning.py#L100-L136) also considers repeated work with no observed change. Its [constraint search](stage-4/constraints.py#L77-L134) handles the long examples above. The measurements compare complete builds, so they cannot isolate the effect of any one change.

**A limit worth checking.** The Planner requested more evidence in Room 3 after the review had closed. The host refused to reopen it. The Planner accepted the existing evidence at #501 and recorded the gap at #503. A later reconstruction of the harder dependency case timed out on Stage 3. Stage 4 completed that reconstruction in a median of 5.95 ms. The [Room 3 account](FACTORY.md#the-unresolved-room-3-case) explains which details were inferred.

## Inspect the app and verify the product

1. Follow [Stage 2 setup](stage-2/RUN.md) with a fresh local instance and synthetic data. Use an example with several items to compare a full fleet with a filtered list. The screenshot fixture is separate from the small example in the run instructions. Repeat at **1440 × 900** and **375 × 812**. Try an empty selection and an invalid credential. Check that the previous list clears when access fails.
2. Use [Stage 4 setup](stage-4/RUN.md) for the final service. Stages 2–4 share identical page bytes. Each stage runs its own server. A matching page alone cannot prove identical behavior.
3. From the organizer checkout with its dependencies installed, put a fresh clone at the sibling path shown below. Run the layout check first, then the isolated functional suites.

```sh
python -m harness check ../band-work/result --track exposure
python -m harness run --track exposure --repo ../band-work/result --all --mode isolated
```

[Official participant guide](https://github.com/band-ai/starfield-buildathon-2026/blob/eaa253c6a54a2c5bb65bc094519f5508f76f1979/docs/participant-guide.md) · [Factory design and limits](FACTORY.md) · [Role instructions](mandates/)

## Who did what

I proposed SoloForge, set the direction and chose the acceptance criteria. After each rehearsal, I decided what to improve next. CJ-Hawk is a registered teammate and had no development role in V6.1.

I used Codex to implement and debug the factory and run rehearsals. Gemini gathered information about the competition and independently reviewed the work outside the BAND rooms. During the four stages, the three BAND seats made the implementation, testing and acceptance decisions.

## What I learned

These rehearsals showed me how much software development AI agents can handle on their own. They still need clear responsibilities, explicit acceptance criteria and a reliable way to handle failures.

I hope the judges will follow the handoffs in the room logs. A human assigned each stage once. From there, the three agents found problems, fixed them, verified the repairs and delivered the work without further human direction.

## What I would improve next

I want to improve the scheduling algorithm, especially where the earlier stages miss opportunities to reduce loss. The factory is still difficult to set up, and I have yet to establish how well it transfers to unrelated projects. I want to simplify installation, try the factory on a wider range of projects and help the agents make better decisions and recover from failures on their own.

## License

The original software in this repository is available under the [MIT License](LICENSE). Third-party materials remain subject to their own terms.
