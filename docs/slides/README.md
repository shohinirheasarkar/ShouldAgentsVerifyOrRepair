# Final presentation: slide breakdown

A 7–10 minute talk on what we did and what we found: 10 slides, about 45–60
seconds each. Spend the most time on slides 8–9. Every number comes from
[`docs/step9/`](../step9/README.md) (held-out measured-cost replay) or
[`docs/step6/`](../step6/README.md) (measured LLM costs).

## Slide 1: Title

- Can Agents Learn When to Verify or Repair Memory Under Budget Constraints
  and Access Uncertainty?
- Team names, course, date

## Slide 2: The problem

- LLM agents store derived memories: summaries built from source facts. When
  a fact changes, the summary goes stale.
- Example: "Alice is a researcher living in Maryland." Then a correction
  arrives: Alice moved to Boston.
- When a query hits a stale summary, the agent has two choices:
  - **VERIFY:** check the current facts for this one answer. Cheap per
    query; the summary stays stale.
  - **REPAIR:** rebuild the summary. Costs more once; later queries are
    fresh.

## Slide 3: Why it's hard

- The best choice depends on future reuse, which the agent can't see. We call
  this "access uncertainty".
- With k future accesses, the hindsight-best cost is min(k × verify, repair).
- A shared repair budget per hour adds a second limit.
- It is related to caching and the ski-rental problem. What is new here: the
  costs are real LLM calls, and repairing means rewriting text.

## Slide 4: What we built

- A replayable memory system:
  - an immutable fact history;
  - exact provenance for each summary;
  - a dependency DAG, so a fact change marks downstream summaries stale.
- Synthetic workloads: 10,000 memories, repeated changes, and stable, bursty,
  or shifting demand.
- A repair budget per hour, with a queue for deferred repairs.
- A hindsight oracle, including a budget-aware one, so we can measure how far
  each policy is from optimal.

## Slide 5: Policies

- **Baselines:** Verify-Only, Eager Refresh, Repair-on-First-Access, Periodic
  Refresh, Oldest-First, Periodic-Refresh-Stale.
- **P1 (threshold):** verify until the verify cost spent equals one repair,
  then repair.
- **P2 (prediction):** repair early if recent popularity predicts heavy
  reuse; otherwise P1.
- **P3 (learned):** an XGBoost model trained on past access features.
- **P3-Hedged:** P3, but it never waits past P1's deadline.

## Slide 6: Measuring real costs (answers the instructor's ρ question)

- We ran Qwen2.5-7B on an H100 and measured VERIFY ≈ 0.89 s and REPAIR ≈ 3.3 s,
  so **ρ (repair/verify) ≈ 3.75 on average**.
- ρ grows with summary size:

  | Facts per summary | 1 | 2 | 3 | 4 | 5 | 6 |
  | --- | --- | --- | --- | --- | --- | --- |
  | ρ | 1.3 | 2.3 | 3.2 | 4.5 | 5.3 | 6.4 |

- Experiments replay these measured costs, drawn by fact count. The policies
  themselves only see the average (3.75).

## Slide 7: Experiment setup

- 5 held-out seeds, never used in development or training.
- 3 demand patterns × 3 budgets: unlimited, 300 repairs/hour, and 100
  repairs/hour.
- Every policy replays the same traces and the same cost draws.
- Metric: cost ÷ hindsight optimum (1.0 = perfect), with 95% confidence
  intervals.
- 620 runs on the UMIACS cluster.

## Slide 8: Main results (no budget)

Figure: [`fig_cost_vs_reference.png`](../step9/fig_cost_vs_reference.png),
left column.

| Policy | Stable | Bursty | Shifting |
| --- | --- | --- | --- |
| Repair-on-First-Access | 1.66 | **1.27** | **1.35** |
| P2 | **1.46** | 1.60 | 1.40 |
| P1 | 1.58 | 1.75 | 1.68 |
| P3-Hedged | 1.58 | 1.70 | 1.67 |
| P3 (learned) | 1.82 | 1.58 | 2.51 |
| Verify-Only | 2.06 | 2.54 | 3.61 |
| Eager Refresh | 3.19 | 3.94 | 1.88 |

- **No single winner.** P2 wins under stable demand; Repair-on-First-Access
  wins under bursty and shifting demand.
- **P2 beats P1 on every seed** in every demand pattern, by 8–17%.
- **Even the best policy pays 27–46% more than hindsight.**

## Slide 9: What else we found

1. **The learned policy is fragile.**
   - P3 beats P1 under bursty demand (10% cheaper).
   - It is 50% worse under shifting demand: its forecasts lag behind the
     shift.
   - Hedging fixes the loss but gains almost nothing over P1, and never beats
     P2.
2. **A tight budget erases the differences.** At 100 repairs/hour, every
   policy that repairs is within 1% of P1. The budget decides which repairs
   happen, not the policy.
3. **A budget rescues eager repair.** Eager Refresh goes from 3.19× to 1.60×
   optimal, because a queue ordered by predicted value never gets to cold
   memories.
4. **ρ matters (the instructor's concern).**
   - With 1–2-fact summaries (low ρ), Repair-on-First-Access is best (1.31).
   - With 5–6-fact summaries (high ρ), it is among the worst repairing
     policies (1.88), and P2 is best (1.42).
   - So ρ < 3 does make "just repair" nearly optimal, as she predicted.

Optional figure: [`fig_paired_vs_p1.png`](../step9/fig_paired_vs_p1.png)
(each policy's cost relative to P1, paired by seed).

## Slide 10: Limitations and next steps

- **Limitations:**
  - synthetic workloads;
  - cost replay rather than live LLM calls at 10K;
  - staleness detection is perfect in the simulator (in our LLM check, only
    about 52% of stale flags mattered to the question);
  - verify-vs-repair itself is well studied in caching.
- **Next:**
  - give policies the per-fact-count ρ;
  - add controlled noise to staleness flags;
  - LongMemEval is scoped (each fact is asked once, so it is an
    answer-quality check only).
- **The instructor's direction:** learning-augmented policies on
  graph-structured LLM memory, such as temporal knowledge graphs like
  Graphiti, where one repair affects many dependent nodes. Our dependency DAG
  is the starting point.
