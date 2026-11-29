# Step 8 — Integrated artifact audit

This is the final-plan Step 8 implementation and reproduction handoff. It
audits the integrated Step 1–7 implementation; it does not run the Step 9
held-out study or change the frozen Step 7 model, splits, or policy settings.
The source requirements are [the final plan](../final-plan/README.md#step-8--complete-the-artifact-audit-on-the-integrated-implementation)
and the [Notion to-do page](https://www.notion.so/4184b610510281b689c2e14853431f0f).

## Reproduce the smoke study

Use Python 3.11 and run from the repository root. The pinned environments
and their platform limits are documented in [requirements/](../../requirements/README.md).
Install into a new environment and use that interpreter for installation,
tests, and scripts. A regular package install avoids this workspace's
editable-install `.pth` issue.

```bash
python3.11 -m venv /tmp/verify-repair-audit-env
/tmp/verify-repair-audit-env/bin/python -m pip install -r requirements/build.txt -r requirements/analysis.txt
/tmp/verify-repair-audit-env/bin/python -m pip install --no-deps --no-build-isolation .
/tmp/verify-repair-audit-env/bin/python -m pip check
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 /tmp/verify-repair-audit-env/bin/python -m pytest -q
/tmp/verify-repair-audit-env/bin/python scripts/run_artifact_smoke.py --output-dir /tmp/verify-repair-audit-smoke
```

The output directory must be new. The script generates a small saved
`synthetic-v2` trace, replays the same trace under the eight default policies,
scores against the exact budget-matched reference, writes result and summary
CSVs, and produces a cost plot. It records fixed settings, workload/result
hashes, runtime source identity, Python/package versions, and hardware.
Environment observations are separate from deterministic replay artifacts.
One development trace is a wiring/reproduction check, with no statistical
claim or measured LLM latency.

For the two additional learned policies, install the pinned learned profile
into the same environment and pass `--include-learned`. This loads the frozen
model without fitting or selecting new settings. macOS also needs an OpenMP
runtime; see the environment instructions. No generative model is loaded.

```bash
/tmp/verify-repair-audit-env/bin/python -m pip install -r requirements/learned.txt
/tmp/verify-repair-audit-env/bin/python scripts/run_artifact_smoke.py --include-learned --output-dir /tmp/verify-repair-audit-learned
```

## Model, prompt, and data identity

| Component | Fixed identity / location |
| --- | --- |
| Maintenance and reader prompts | `llm-prompts-v6`; VERIFY/REPAIR v4 and reader v6 in `src/verify_repair/llm/prompts.py`; bundle digest recorded by the smoke |
| Local generative model | `Qwen/Qwen2.5-7B-Instruct`, revision `a09a35458c702b33eeacc393d103063234e8bc28`; NF4, greedy decoding; historical H100 evidence in `docs/step6/zaratan_24312071/` |
| Frozen demand predictor | XGBoost 3.2.0 CPU, `docs/step7/frozen/manifest.json` and `model.json`; manifest/model hashes verified at load and recorded in smoke identity |
| P3 settings | One-hour forecast/half-life, three lifetime observations, two post-change observations, hedge trust margin 1.0 |
| Training and reserved splits | `docs/step7/workloads/split_manifest.json`; Step 8 never evaluates its test/unseen-shift traces |
| Measured cost replay evidence | Corrected v6 wall-time profile SHA-256 `06f9553411394762873c8bd39c07c6b35adcec1c22f67d340a5ac5cd9f76f738`; Step 8 smoke uses nominal costs |
| External benchmarks | None used in this audit; integrations belong to later scoped steps |

Live LLM and semantic tests remain opt-in and require pre-cached weights.
Core CI runs on Python 3.11 with offline model flags; it runs the full
default suite, including workload, budget, oracle, fake-client LLM,
rollback, and causal-prediction regressions. The smoke CI additionally
checks the analysis and frozen learned paths. See
[the workflow](../../.github/workflows/tests.yml) for runner requirements.

## Review and completion evidence

[Validation](validation.md) records the actual interpreters, commands,
results, repeated checks, source snapshot identity, and independent agent
reviews. [Security and license review](security.md) records vulnerability
audit coverage and remaining findings. The submission-ready narrative and
human handoff are in [the artifact audit](../artifact-audit.md).

An independent agent reproduction is distinct from the plan's human
teammate reproduction. A successful local run does not establish that a
GitHub-hosted workflow ran, that a revision was committed, or that the audit
was submitted to an external course platform. The owner selected repository
delivery, so the audit entry point and evidence are stored here. The teammate
reproduction is recorded in [teammate-reproduction.md](teammate-reproduction.md).
