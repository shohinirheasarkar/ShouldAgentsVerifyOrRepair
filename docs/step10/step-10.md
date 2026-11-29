# Step 10: LongMemEval knowledge-update subset

Final-plan Step 10 asks for an answer-quality check on realistic chat
histories. This file answers each plan item and states what is done and what
a run would still need. The subset is selected and saved (10.1). The adapter
and the GPU run (10.2–10.4) are not built. Item 10.5 decides the scope.

**Bottom line:** LongMemEval cannot test the verify-versus-repair *economics*,
because every memory in it is asked about once. It can test whether REPAIR
and VERIFY give *correct answers* after a real update, versus a stale summary.
We recommend reporting it as a small answer-quality check, if time allows,
and describing it as such in the paper.

## 10.1 Subset (done)

| Field | Value |
| --- | --- |
| Dataset | `xiaowu0162/longmemeval` on Hugging Face, file `longmemeval_oracle`, revision `2ec2a557f339b6c0369619b1ed5793734cc87533` |
| License | MIT (dataset card) |
| File SHA-256 | `821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c` |
| Source pool | 78 `knowledge-update` questions of 500 |
| Included | **67** |
| Excluded | 11 (reasons below) |

The `oracle` file keeps only the evidence sessions for each question. For a
knowledge-update question these are always exactly two sessions, in date
order:

1. an older session stating a value (question `6a1eabeb`: "I recently set a
   personal best time in a charity 5K run with a time of 27:12");
2. a newer session that changes it ("I'm hoping to beat my personal best
   time of 25:50").

The question is asked once, after both sessions ("What was my personal best
time in the charity 5K run?" → "25:50").

**Inclusion rules** (applied by a script; the IDs are in
[`subset_manifest.json`](subset_manifest.json)):

- the question type is `knowledge-update`;
- it is not an abstention question (`_abs` suffix: 6 excluded, because there
  is no source fact to correct);
- the question is dated strictly after both sessions (3 excluded);
- both the older and the newer session contain a turn marked `has_answer`
  (2 excluded), so each has an identifiable old and new value.

Temporal-reasoning questions (133) were not included. They ask about dates
and durations, not about a value that changes, so they do not map to a
source → correction → question chain.

The full chat histories (`longmemeval_s`, about 115K tokens of distractor
sessions per question) are not needed for this check. The adapter uses
the evidence sessions, and retrieval stays out of the comparison, as in
the synthetic experiments.

## 10.2 Adapter (design; not built)

One LongMemEval question becomes one memory:

| Our substrate | LongMemEval |
| --- | --- |
| Initial fact version (immutable) | the `has_answer` user turn(s) of the older session, at its timestamp |
| Correction (new immutable version) | the `has_answer` turn(s) of the newer session, at its timestamp |
| Derived summary | built from the older fact only, so it goes stale at the correction |
| Query event | the question, at `question_date` |
| Event-time truth | the dataset's `answer` |

Facts are stored as the original user turn text, not as extracted
(entity, attribute, value) triples, because extracting triples would need an
extra LLM step that could introduce errors. A teammate must hand-check the
67 old/new turn pairs (10.2's "human-check temporal truth"). Two included
questions have three answer-bearing turns; those need a rule for which turn
is the "new" value.

Estimated work: a loader of about 150 lines that writes a `synthetic-v2`-style
saved workload through the existing ledger and summary APIs, plus tests. No
change to the simulator or policies is needed.

## 10.3 Running it (needs a GPU; not run)

Run the frozen Step 5 local reader (`Qwen2.5-7B-Instruct`, NF4,
`llm-prompts-v6`) under three policies, with the same histories and prompts:

- **Stale summary** (Periodic-Refresh-Stale): answers from the old summary.
  This is the lower reference.
- **Verify-Only**: answers from the current source turns; the summary stays
  stale.
- **Repair-on-First-Access**: rebuilds the summary with LLM REPAIR, then
  answers.

The plan's "source-evidence/RAG or full-history" quality reference is Verify-Only here,
since VERIFY reads exactly the current source evidence.

That is about 67 × 3 ≈ 200 reader calls plus 67 REPAIR calls: under
5 minutes of H100 time, plus about 5 minutes to load the model. It reuses
`scripts/zaratan_step6.sbatch`'s setup.

**Scoring caveat.** LongMemEval's official metric uses a GPT-4o judge. That
is a hosted API, which this project's scope excludes. The options are:

1. our event-time exact-match and token-F1 scorer, plus a manual check of
   every mismatch (67 questions makes this feasible);
2. the official judge prompt run on the local Qwen model, reported as
   "LongMemEval judge prompt, local judge" rather than the official score.

Recommendation: (1), with (2) as a secondary column if time allows. Either
way the paper must not call it the official LongMemEval score.

## 10.4 What to report

- Answer quality per policy: exact match, token F1, and outdated-answer rate
  (the answer gives the old value), with Wilson 95% intervals (n = 67 is
  small; expect ±10–12 points).
- REPAIR fidelity: whether the rebuilt summary contains the new value and
  not the old one.
- Per-call LLM latency and tokens from the same run, labeled as measured on
  real text, next to the synthetic profile.
- A table of every wrong answer with its cause: reader error, repair error,
  or an ambiguous gold answer.

Keep these separate from the synthetic results.

## 10.5 Economics: not supported

Each memory gets one question after one correction, so every stale episode
has exactly one access (k = 1). With k = 1 the hindsight choice is always
VERIFY whenever a repair costs more than a verify (`min(1 · c_v, c_r) = c_v`).
There is no future reuse to predict, so P1, P2, and P3 all reduce to "verify
once". Cost and regret comparisons on this subset would therefore be
trivial, and could mislead.

As 10.5 directs, we report LongMemEval as an **answer-quality check
only** and state this limitation in the paper. A benchmark with repeated
questions about the same changing fact would be needed to test the
economics on real data. None of the update-focused candidates in
`docs/related-works.md` has been checked for that property.

## Status

| Item | Status |
| --- | --- |
| 10.1 subset, license, IDs, exclusions | Done (`subset_manifest.json`) |
| 10.2 adapter and human check of turn pairs | Designed; not built |
| 10.3 local-reader run | Not run (needs about 10 min on Zaratan) |
| 10.4 results table | Not started |
| 10.5 reuse/economics decision | Decided: answer-quality check only (k = 1) |

The raw dataset file is not committed. It is downloaded from the pinned
revision above; it is outside Git at `../step10-artifacts/` on this machine.
