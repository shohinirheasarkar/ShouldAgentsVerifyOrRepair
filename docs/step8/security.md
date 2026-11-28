# Step 8.3 — Security and license audit

Reviewed on November 28, 2026. This audit covers the integrated working tree,
including uncommitted Step 7 files. It changes no frozen model, prompts,
policy settings, or held-out results. Findings below distinguish the old local
environments from the new reproduction profiles.

## Dependency advisories

`pip-audit` 2.10.1 queried PyPI's advisory service using fully pinned package
inventories. It ran from a separate Python 3.13.3 tool environment in `/tmp`;
the audited package versions belong to the target profiles, not that tool
environment. No `--fix` or advisory suppression was used. These are package
advisory checks, not scans of native libraries or model weights. See the
[tool's security model](https://github.com/pypa/pip-audit#security-model).

| Target / saved report | Package releases | Result |
| --- | ---: | --- |
| [Original local Python 3.11 core/learned environment](pip-audit-original-core.json) | 11 | 15 advisory records, 8 distinct IDs, in `pip` and `setuptools` |
| [Original local Python 3.13 semantic environment](pip-audit-original-semantic.json) | 74 | 45 advisory records, 38 distinct IDs, in five packages |
| [Pinned build/core/analysis/learned profiles](pip-audit-core-analysis-learned.json) | 22 | Exit 0; no known advisories reported, including Linux NCCL |
| [Resolved macOS/Python 3.11 semantic profile](pip-audit-semantic-macos-py311.json) | 72 | Exit 0; no known advisories reported |
| [Resolved Linux LLM package releases](pip-audit-llm-pypi-releases.json) | 66 | Exit 0 for PyPI releases; CUDA-specific coverage limit below |

PyPI returned duplicate advisory IDs for some old versions. The saved raw JSON
preserves them; the table reports both raw records and distinct IDs rather than
presenting duplicates as separate vulnerabilities. The exact original package
inventories are [core](original-core-installed.txt) and
[semantic](original-semantic-installed.txt).

The old environment findings and the corresponding reproduction-profile fixes:

| Original package | Highest reported fixed version needed | New profile version |
| --- | --- | --- |
| `pip` 24.0 / 25.0.1 | 26.2 | 26.3 |
| `setuptools` 79.0.1 / 84.0.0 | 84.1.0 | 84.2.1 |
| `aiohttp` 3.14.3 | 3.14.4 | Not present in the newly resolved semantic profile |
| `certifi` 2026.7.22 | 2026.10.18 | 2026.11.20 |
| `filelock` 4.0.10 | 4.2.1 | 4.3.2 |

The reproduction instructions use a new environment and the fixed pins. The
old `.venv` and `.venv311` were retained; passing functional tests in them does
not remove their saved advisory findings.

**CUDA coverage:** strict auditing of `torch==2.15.0+cu132` failed because that
index-specific version is absent from PyPI. The separate
[coverage record](pip-audit-llm-cuda-status.json) records exit 1. The 66-package
release audit explicitly maps only that pin to `torch==2.15.0`; all other
resolved pins are unchanged. It establishes PyPI release advisory coverage,
not coverage of the CUDA wheel, NVIDIA binary contents, driver, or GPU runtime.
The optional LLM environment was resolved, not freshly installed or exercised
on a GPU in this audit.

To repeat the advisory checks with a fresh `pip-audit==2.10.1` tool environment:

```bash
python -m pip_audit --strict --no-deps --disable-pip --progress-spinner off -r docs/step8/audited-core-analysis-learned.txt -f json -o /tmp/core-audit-new.json
python -m pip_audit --strict --no-deps --disable-pip --progress-spinner off -r requirements/semantic-macos-py311.txt -f json -o /tmp/semantic-audit-new.json
python -m pip_audit --strict --no-deps --disable-pip --progress-spinner off -r docs/step8/audited-llm-pypi-releases.txt -f json -o /tmp/llm-release-audit-new.json
```

The [core audit input](audited-core-analysis-learned.txt) flattens the nested
profile files and includes Linux's conditional NCCL package. This matters:
`--no-deps --disable-pip` did not follow nested `-r` includes in this tool version.
The [LLM audit input](audited-llm-pypi-releases.txt) records the explicit Torch
mapping. These inventories are audit inputs; install from `requirements/`.
Repeat the checks after changing package pins. A clean result is dated evidence
about known advisories, not a guarantee against undisclosed vulnerabilities.

## Credential and log checks

[scripts/audit_repository.py](../../scripts/audit_repository.py) scans tracked
files plus unignored untracked files using the current working-tree bytes.
It checks credential-shaped API tokens, AWS keys, private-key headers, bearer
tokens, URL credentials, quoted credential assignments, and `.env` files.
Findings contain only path, line number, and rule; matching values are never
printed or saved. The [saved report](source-audit.json) includes per-file hashes
and an aggregate inventory digest, so it names the exact snapshot checked.

All UTF-8 files are scanned, including archived JSONL answers and job `.out`,
`.err`, and `.log` files. No credential-pattern findings were observed in the
saved scan. Manual inspection confirmed archived logs contain the intended
synthetic questions/answers, library/runtime metadata, and local/HPC paths;
the report does not claim that those logs contain no personal identifiers.
Runtime/source inspection found no hosted model call added by Step 8 and no
credential/environment dump added by the audit or smoke scripts.

```bash
python scripts/audit_repository.py --output /tmp/source-audit-new.json
```

Output paths must be new, so a mistyped report path cannot overwrite source
or an existing artifact. The scanner excludes its own output, ignored caches,
Git internals, and symlinks (including symlinked parent directories). Binary
files are inventoried but not text scanned; every such omission is listed.
Deleted Git history and arbitrary ignored local outputs are outside this scan.
This focused pattern scan does not validate credentials or detect every
possible secret format. Regression tests cover redaction, ignored/untracked
files, overwrite refusal, and both leaf and ancestor symlink boundaries.

## Malicious retrieved evidence

[tests/test_artifact_security.py](../../tests/test_artifact_security.py) adds
16 offline tests, 12 of which exercise three malicious payloads through the
production keyword index: instruction override, forged system-role tags, and
forged evidence/allowed-source tags. They then exercise real operation/reader
adapters with scripted fake-client outputs.

The checks establish that fabricated source IDs fail validation, retries use
the fixed system prompts and actual authoritative refs, failed REPAIR leaves
summary/provenance/FTS untouched, a subsequent validated REPAIR updates all
three, successful VERIFY keeps summary/provenance stale, and fact history is
unchanged. The reader validates citations against its structured source set
even when evidence text forges an `<allowed_sources>` block.

These are application-boundary and rollback tests. They do not measure live
Qwen injection resistance. The frozen lexical validators do not prove the
semantic truth of arbitrary free prose or a reader answer with a valid source
ID. XML-like delimiters are prompt structure, not a parser-enforced sandbox.
No prompt or model change was made under this audit, and no live adversarial
model immunity is claimed.

```bash
python -m pytest -q tests/test_artifact_security.py tests/test_llm_validation.py tests/test_llm_operations.py tests/test_answer_reader_and_scoring.py
```

## License inventory and remaining release findings

[dependency-licenses.json](dependency-licenses.json) records primary PyPI
metadata for 103 exact package releases across the pinned profiles, including
license expressions/classifiers and upstream URLs. It preserves missing or
inconsistent metadata rather than guessing a license. This is a license
inventory and source review, not a legal opinion or exhaustive analysis of
every file bundled in every binary wheel.

| Component | Recorded upstream terms / evidence |
| --- | --- |
| Core/runtime/test/analysis packages | Their exact license metadata is saved in the inventory; NumPy's expression lists BSD/MIT/0BSD/Zlib/CC0 components, SciPy includes its bundled notices, and Matplotlib uses its own PSF-style license text. No dependency code is vendored by this change. |
| XGBoost 3.2.0 | Apache 2.0 in its [release metadata](https://pypi.org/project/xgboost/3.2.0/); Linux NCCL has its own notices, even when inference uses CPU. |
| FlagEmbedding / FAISS | FlagEmbedding's PyPI license fields are empty; its [upstream LICENSE](https://github.com/FlagOpen/FlagEmbedding/blob/master/LICENSE) is MIT. FAISS's [LICENSE](https://github.com/facebookresearch/faiss/blob/main/LICENSE) is MIT. |
| `BAAI/bge-m3` | MIT is declared on the [upstream model card](https://huggingface.co/BAAI/bge-m3). |
| `Qwen/Qwen2.5-7B-Instruct` | Apache 2.0; only the [LICENSE at the pinned revision](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/blob/a09a35458c702b33eeacc393d103063234e8bc28/LICENSE) was downloaded for review. Its SHA-256 is `832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e`. No weights were downloaded. |
| Optional `meta-llama/Llama-3.1-8B-Instruct` | Separate [Llama 3.1 Community License](https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct/blob/main/LICENSE), not the Qwen license; it is not the model used in this audit. |
| Optional NVIDIA runtime packages | Several PyPI records omit license fields; others explicitly declare proprietary terms. Review the applicable [CUDA](https://docs.nvidia.com/cuda/eula/index.html) and [cuDNN](https://docs.nvidia.com/deeplearning/cudnn/backend/latest/reference/eula.html) agreements and individual distribution notices before redistributing binaries. This artifact contains requirements and research outputs, not those binaries or model weights. |

**Unresolved owner decision:** the repository has no root `LICENSE` and its
project metadata does not declare a license for project-authored code/data.
The audit does not assign rights on the authors' behalf. The authors should
choose and record their intended distribution terms before calling the
artifact a licensed public release. The code, audit evidence, and reproduction
commands remain reviewable while that decision is pending.
