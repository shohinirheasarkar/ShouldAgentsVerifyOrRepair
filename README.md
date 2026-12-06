# Can Agents Learn When to Verify or Repair Memory?

## Motivation

When a source fact changes, an agent’s stored summary can go out of date. **VERIFY** reads the current facts for this query and leaves the summary stale. **REPAIR** rewrites the summary, updates its source references and search index, and clears its stale flag. Verification is cheaper for rare queries. Repair can pay off with repeated use, but the agent has to decide before it knows what users will ask next.

## Methods

This Python simulator replays the same changes and queries under different policies. **P1** repairs when another verification would bring spending up to the cost of one repair. **P2** can repair earlier when recent accesses predict enough reuse. **P3** learns a reuse forecast from past accesses, source changes, and summary features. Its hedged variant keeps P1’s repair deadline. Baselines include always verifying, repairing immediately or on first access, and scheduled refresh. With a **shared repair budget**, query-time repairs that cannot fit are deferred and the current query is verified.

```mermaid
flowchart TD
    C["Source change"] --> L["SQLite fact ledger<br/>Keeps every fact version"]
    L -->|"Marks dependent summaries stale"| S["Stored summaries and search index"]
    Q["Query"] -->|"Retrieves a summary"| S
    S -->|"Stale summary"| P["Maintenance policy"]
    P --> V["VERIFY<br/>Read current facts for this query"]
    P --> R["REPAIR<br/>Rebuild from current facts"]
    R -->|"Save refreshed summary"| S
```

## What we found

- **Simple prediction helped on held-out traces.** Across five 10,000-memory seeds without a budget cap, P2 cost **8–17% less than P1**. P2 led under stable demand, while repair-on-first-access led under bursty and shifting demand. [Held-out results](docs/step9/README.md)
- **The learned policy was sensitive to demand.** P3 cost about **10% less than P1** under bursty demand and **50% more** under shifting demand. Hedging reduced that downside. [Policy comparisons](docs/step9/README.md)
- **There is room to improve.** Even the best policy in each of those settings cost **27–46% more** than the hindsight oracle, which knows future queries. [Oracle comparisons](docs/step9/README.md)

The held-out runs replayed synthetic traces using costs sampled from measured LLM runtimes. See the [budget sweep](docs/step4/README.md) for earlier nominal-cost results.

## Run it

Clone the repo and run these commands from its root with **Python 3.11+**. The default mode runs on a CPU and requires no model downloads.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install '.[dev]'
python -m verify_repair.cli run-toy --policy verify-only --verbose
```

The toy trace changes Alice’s location from Maryland to Boston. Swap in `repair-on-first-access` to refresh her stored summary the first time a query finds it stale.

**Compare policies on the same workload.** This example replays the checked-in shifting-demand trace with a shared budget and writes cost and oracle comparisons to a new CSV.

```bash
out_dir=$(mktemp -d)
python -m verify_repair.cli run-experiment \
  --workload data/synthetic_v2/shifting-100-seed1.json \
  --policies verify-only p1 p2 --verify-cost 1 --repair-costs 5 \
  --budget 20 --output "$out_dir/results.csv"
echo "$out_dir/results.csv"
```

Use `generate-synthetic --help` for one-change workloads or `generate-evolving --help` for repeated changes and shifting demand. Use `run-synthetic --help` to replay a saved workload and `python -m pytest -q` to run the core tests. All subcommands start with `python -m verify_repair.cli`. For more options, see [pinned environments and artifact reproduction](docs/step8/README.md), [local LLM mode and answer scoring](docs/step5/README.md), [measured-cost replay](docs/step6/README.md), and [learned policies](docs/step7/README.md).

## What’s in the repo

| Where | What it does |
| --- | --- |
| [`src/verify_repair/`](src/verify_repair/) | Stores versioned facts and summaries, retrieves memories, runs maintenance policies, and scores replays. |
| [`data/`](data/) and [`configs/`](configs/) | Toy inputs, saved evolving traces, and toy settings. |
| [`tests/`](tests/) and [`scripts/`](scripts/) | Regression tests, plotting, and local model tools. |
| [`docs/`](docs/) | Experiment protocols, results, and implementation notes. |

## What’s next

- **Improve prediction under demand shifts.** Use the [held-out results](docs/step9/README.md) to identify where forecasts fall behind changes in reuse.
- **Test answer quality on realistic histories.** Build an adapter for the selected knowledge-update questions. [LongMemEval subset](docs/step10/step-10.md)
- **Evaluate at larger scale.** Profile policy replay and oracle costs on 100,000-memory traces. [Final project plan](docs/final-plan/README.md)

## Related work

- **Ski rental** frames the choice as paying for each verification or buying a repair once. Prediction-assisted online algorithms motivate using estimated future demand. [Purohit et al.](https://proceedings.neurips.cc/paper/2018/hash/73a427badebe0e32caa2e1fc7530b7f3-Abstract.html)
- **Temporal agent memory** systems such as Zep track how information changes over time. [Zep / Graphiti](https://arxiv.org/abs/2501.13956)
- **Long-term memory benchmarks** include questions about changed facts and temporal reasoning. LongMemEval is a candidate for external validation. [LongMemEval](https://arxiv.org/abs/2410.10813)

[More related work](docs/related-works.md) · [Research roadmap](docs/research-grade-memory-handoff.md)

**Team** · Shohini Rhea Sarkar, Amelia Harn, and Arik Gershman
