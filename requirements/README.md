# Reproduction environments

These dependency snapshots support the Step 8 artifact audit. Use CPython
3.11 and a separate virtual environment for each profile. `pyproject.toml`
continues to declare the supported public extras; these files fix the package
versions used for reproduction. They do not freeze the OS, compiler, driver,
Python patch version, or model weights, and are not universal or hash-verified
binary locks. Keep the generated environment metadata with each result.

| Profile | Purpose and platform |
| --- | --- |
| `build.txt` | Patched pip/setuptools/wheel used for regular local builds |
| `core.txt` | Complete runtime and offline test dependencies; Linux x86_64 and macOS arm64, Python 3.11 |
| `analysis.txt` | Core plus Matplotlib and all plotting dependencies |
| `learned.txt` | Analysis plus frozen-model XGBoost 3.2.0; CPU inference |
| `llm-linux-cu132.txt` | Fully resolved Linux x86_64 / Python 3.11 / CUDA 13.2 runtime; requires a compatible NVIDIA driver and GPU |
| `semantic-macos-py311.txt` | Fully resolved macOS 14+ arm64 / Python 3.11 CPU BGE-M3/FAISS runtime |

The core/analysis/learned profiles were installed in a fresh Python 3.11.14
environment on macOS 26.5.2 arm64 during the audit. Linux package compatibility
is resolved from wheel metadata; GitHub-hosted execution is a separate check.
The optional LLM and semantic snapshots were resolved from package metadata,
without downloading weights or installing those new runtimes. Passing an
existing cached-model integration does not validate a newly resolved snapshot.
The NumPy/SciPy macOS wheels require macOS 14 or newer. Other Python versions,
operating systems, and architectures need a separately resolved profile.

From the repository root, create a clean environment and install the profile
before the repository. This pins build dependencies and avoids editable-install
`.pth` problems on the known macOS setup:

```bash
python3.11 -m venv /tmp/verify-repair-audit-env
source /tmp/verify-repair-audit-env/bin/activate
python -m pip install -r requirements/build.txt -r requirements/analysis.txt
python -m pip install --no-deps --no-build-isolation .
python -m pip check
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -m pytest -q
python scripts/run_artifact_smoke.py --output-dir /tmp/artifact-smoke-new
```

Use a new smoke output path. The script generates a saved development workload,
replays all eight default policies under identical inputs, writes result and
summary CSVs, and produces a plot and manifests. No held-out split is scored.
For all ten policies, install `requirements/learned.txt` in place of
`analysis.txt`, then add `--include-learned` to the smoke command. On macOS,
XGBoost requires a separately provisioned OpenMP runtime (`libomp`). The
existing workspace uses
`DYLD_LIBRARY_PATH=/Library/Frameworks/R.framework/Versions/4.5-arm64/Resources/lib`;
this local workaround is not a portable install command. On Linux the standard
XGBoost package declares NCCL even for CPU inference; its version is pinned
with a Linux x86_64 marker. No GPU is used by P3.

For an air-gapped run, download the platform's wheels first from a connected
machine, then replace the dependency install with the second command:

```bash
python -m pip download --only-binary=:all: -r requirements/build.txt -r requirements/analysis.txt --dest /tmp/audit-wheels
python -m pip install --no-index --find-links /tmp/audit-wheels -r requirements/build.txt -r requirements/analysis.txt
```

The core CI sets offline model flags and does not install any model packages.
It runs the complete default suite, including fake-client LLM validators,
budget/oracle tests, and causal P3 regressions. A separate analysis/learned job
runs the complete smoke study, including the hash-verified frozen predictor.
Dependency installation and Actions setup require network access; test execution
does not fetch models. The workflow is [tests.yml](../.github/workflows/tests.yml).

## Optional model runtimes

Install each model snapshot in its own environment, followed by
`python -m pip install --no-deps --no-build-isolation .` and `python -m pip check`.
Provision approved weights separately. The LLM snapshot uses PyPI plus the
official PyTorch CUDA 13.2 wheel index. Its direct runtime versions match the
v6 pilot manifest: torch `2.15.0+cu132`, transformers `5.24.0`, accelerate
`1.16.0`, and bitsandbytes `0.50.2`. Transitive dependencies were newly resolved
for the audit; this is not a historical full freeze of the GPU job. The older
Step 5 v4 runtime's transformers `5.24.1` is a different recorded environment.

The frozen Qwen model is `Qwen/Qwen2.5-7B-Instruct`, revision
`a09a35458c702b33eeacc393d103063234e8bc28`, NF4, greedy decoding. Prompt bundle
`llm-prompts-v6` is computed from checkout code, with VERIFY/REPAIR v4 and
reader-v6. Use the bundle hash in runtime manifests. See
[Step 6's v6 manifest](../docs/step6/zaratan_24312071/pilot_manifest.json) and
[Step 5 instructions](../docs/step5/README.md) for hardware, caches, and commands.
The semantic snapshot fixes package versions; record the cached BGE-M3 model
snapshot separately. Initialize BGE-M3 before importing FAISS.

[live-models.yml](../.github/workflows/live-models.yml) runs only when a
maintainer explicitly dispatches a reviewed revision with `semantic` or `llm`
selected. Provision trusted runners labeled `verify-repair-semantic` and/or
`verify-repair-llm`, cached weights, and repository variables
`STEP8_SEMANTIC_PYTHON` / `STEP8_LLM_PYTHON` containing absolute interpreter
paths. The workflow runs `pip check`, then tests checkout code using
`PYTHONPATH=src`, entirely with model-offline flags. It never installs packages
or downloads weights. Self-hosted runners must support Node 24 actions. Do not
dispatch unreviewed code on these runners.

The model `.in` files capture direct constraints; `.txt` files fix every resolved
dependency. They were compiled using `uv==0.13.10`. Recompile with a suitable
Python 3.11 interpreter, using the commands in each generated header (set
`MACOSX_DEPLOYMENT_TARGET=14.0` for semantic resolution). For pip installation,
retain the LLM snapshot's explicit PyTorch `--extra-index-url`; uv's
`--torch-backend cu132` option selects that source during compilation. Review
and re-audit any changed snapshot before using it for evaluation.

Actions are pinned to verified official releases:
[checkout v7.0.1](https://github.com/actions/checkout/releases/tag/v7.0.1),
[setup-python v7.1.0](https://github.com/actions/setup-python/releases/tag/v7.1.0),
and [upload-artifact v7.0.2](https://github.com/actions/upload-artifact/releases/tag/v7.0.2).
Workflow inputs follow GitHub's
[workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax).
