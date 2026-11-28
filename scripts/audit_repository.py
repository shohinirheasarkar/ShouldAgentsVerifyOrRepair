"""Scan the integrated Git source tree for credential-shaped text without printing values.

Run ``python scripts/audit_repository.py --output /tmp/source-audit.json``.
Includes tracked files and unignored untracked files; excludes Git internals,
ignored caches, symlinks, and the output itself. This is a focused pattern scan,
not a credential validity check or a scan of deleted Git history.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess


PATTERNS = {
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "aws_access_key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "github_token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    "huggingface_token": re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"),
    "api_token": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{24,}\b"),
    "authenticated_url": re.compile(r"https?://[^\s/:@]+:[^\s/@]{6,}@", re.IGNORECASE),
    "bearer_token": re.compile(r"\bBearer\s+[A-Za-z0-9_.=-]{24,}", re.IGNORECASE),
    "credential_assignment": re.compile(
        r"\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|password|client[_-]?secret)"
        r"\s*[=:]\s*[\"']([A-Za-z0-9_+/=.-]{16,})[\"']", re.IGNORECASE,
    ),
}


def scan_text(text: str) -> list[dict[str, str | int]]:
    """Return rule names and line numbers only; never return matching content."""
    findings = []
    for number, line in enumerate(text.splitlines(), start=1):
        for rule, pattern in PATTERNS.items():
            if pattern.search(line):
                findings.append({"rule": rule, "line": number})
    return findings


def audit_repository(root: Path, *, excluded: set[Path] | None = None) -> dict:
    """Inventory and scan working-tree bytes, preserving paths but redacting content."""
    root = root.resolve()
    excluded = {p.resolve() for p in (excluded or set())}
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=root, check=True, capture_output=True,
    )
    paths = sorted(set(p.decode("utf-8") for p in result.stdout.split(b"\0") if p))
    inventory, findings, skipped = [], [], []
    log_files = []
    for name in paths:
        path = root / name
        if path.resolve() in excluded:
            skipped.append({"path": name, "reason": "explicit_output_exclusion"})
            continue
        if (path.is_symlink()
                or any((root / parent).is_symlink() for parent in Path(name).parents)
                or not path.is_file()):
            skipped.append({"path": name, "reason": "symlink_or_missing"})
            continue
        contents = path.read_bytes()
        inventory.append({"path": name, "sha256": hashlib.sha256(contents).hexdigest(), "bytes": len(contents)})
        try:
            text = contents.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append({"path": name, "reason": "non_utf8_content_not_pattern_scanned"})
            continue
        if path.suffix.lower() in {".jsonl", ".log", ".out", ".err"}:
            log_files.append(name)
        for finding in scan_text(text):
            findings.append({"path": name, **finding})
        if path.name == ".env" or (path.name.startswith(".env.") and not path.name.endswith((".example", ".sample"))):
            findings.append({"path": name, "rule": "environment_file", "line": 1})
    encoded = json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "schema": "verify-repair-source-audit-v1",
        "scope": "tracked and unignored untracked working-tree files; no deleted Git history or ignored files",
        "source_inventory_sha256": hashlib.sha256(encoded).hexdigest(),
        "file_count": len(inventory),
        "log_files": log_files,
        "rules": sorted(PATTERNS) + ["environment_file"],
        "findings": findings,
        "skipped": skipped,
        "inventory": inventory,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if args.output.exists() or args.output.is_symlink():
        parser.error(f"refusing to overwrite existing output: {args.output}")
    report = audit_repository(args.root, excluded={output})
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with output.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    except FileExistsError:
        parser.error(f"refusing to overwrite existing output: {output}")
    print(f"Scanned {report['file_count']} files; {len(report['findings'])} finding(s). Report: {output}")
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
