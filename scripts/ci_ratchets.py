"""CI ratchet checks for Ruff (F401/F841) and Mypy (src/harness).

Prevents new violations in any file without requiring a massive churn commit.
Existing counts are recorded per ``file::rule`` key in ``.ci/*_baseline.json``;
any new key or increased count exits non-zero.
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_MYPY_ERR_RE = re.compile(r"^([^:]+):\d+(?::\d+)?:\s+error:\s+.*?(?:\s+\[([^\]]+)\])?$")


def compare_counts(
    current: dict[str, int],
    baseline: dict[str, int],
) -> tuple[list[str], list[str]]:
    """Return ``(regressions, improvements)`` comparing current counts against baseline."""
    regressions: list[str] = []
    improvements: list[str] = []
    for key, cur_count in sorted(current.items()):
        base_count = baseline.get(key, 0)
        if cur_count > base_count:
            regressions.append(f"{key}: {base_count} -> {cur_count} (+{cur_count - base_count})")
    for key, base_count in sorted(baseline.items()):
        cur_count = current.get(key, 0)
        if cur_count < base_count:
            improvements.append(f"{key}: {base_count} -> {cur_count} (-{base_count - cur_count})")
    return regressions, improvements


def collect_ruff_f401_f841(root: Path = _REPO_ROOT) -> dict[str, int]:
    proc = subprocess.run(
        ["ruff", "check", "--select", "F401,F841", "--output-format", "json", "."],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    items = json.loads(proc.stdout or "[]")
    counts: collections.Counter[str] = collections.Counter()
    root_resolved = root.resolve()
    for it in items:
        rel = Path(it["filename"]).resolve().relative_to(root_resolved).as_posix()
        counts[f"{rel}::{it['code']}"] += 1
    return dict(sorted(counts.items()))


def collect_mypy_src_harness(root: Path = _REPO_ROOT, *, platform: str = "linux") -> dict[str, int]:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "src/harness",
            "--ignore-missing-imports",
            "--no-error-summary",
            "--platform",
            platform,
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    counts: collections.Counter[str] = collections.Counter()
    for line in (proc.stdout or "").splitlines():
        m = _MYPY_ERR_RE.match(line.strip())
        if not m:
            continue
        rel = m.group(1).replace("\\", "/")
        code = m.group(2) or "misc"
        counts[f"{rel}::{code}"] += 1
    return dict(sorted(counts.items()))


def _run_ratchet(name: str, current: dict[str, int], baseline_path: Path) -> int:
    if not baseline_path.is_file():
        print(f"ERROR: Missing {name} baseline file: {baseline_path}", file=sys.stderr)
        return 2
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    regressions, improvements = compare_counts(current, baseline)
    if improvements:
        print(f"{name}: {len(improvements)} key(s) improved (baseline can be tightened):")
        for line in improvements[:20]:
            print(f"  - {line}")
    if regressions:
        print(f"{name}: FAILED — {len(regressions)} new/increased violation(s):", file=sys.stderr)
        for line in regressions[:50]:
            print(f"  + {line}", file=sys.stderr)
        return 1
    print(f"{name}: OK (total={sum(current.values())}, baseline_total={sum(baseline.values())})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CI ratchet gates for Ruff and Mypy.")
    parser.add_argument("check", choices=["ruff", "mypy"])
    parser.add_argument("--baseline", type=Path, default=None)
    parser.add_argument("--platform", default="linux")
    args = parser.parse_args(argv)

    if args.check == "ruff":
        bpath = args.baseline or (_REPO_ROOT / ".ci" / "ruff_f401_f841_baseline.json")
        return _run_ratchet("ruff-f401-f841-ratchet", collect_ruff_f401_f841(), bpath)
    bpath = args.baseline or (_REPO_ROOT / ".ci" / "mypy_src_harness_baseline.json")
    return _run_ratchet("mypy-src-harness-ratchet", collect_mypy_src_harness(platform=args.platform), bpath)


if __name__ == "__main__":
    raise SystemExit(main())
