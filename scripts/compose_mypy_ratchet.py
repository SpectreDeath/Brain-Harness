"""Per-file Mypy ratchet gate for _compose (chunk 6 #20).

Fails closed (exit 2) when mypy is missing, times out, crashes, or emits an
unexpected exit code so tool errors can never masquerade as ``OK total=0``.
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


def compare_counts(current: dict[str, int], baseline: dict[str, int]) -> tuple[list[str], list[str]]:
    regressions = [
        f"{k}: {baseline.get(k, 0)} -> {v} (+{v - baseline.get(k, 0)})"
        for k, v in sorted(current.items())
        if v > baseline.get(k, 0)
    ]
    improvements = [
        f"{k}: {v} -> {current.get(k, 0)} (-{v - current.get(k, 0)})"
        for k, v in sorted(baseline.items())
        if current.get(k, 0) < v
    ]
    return regressions, improvements


def parse_mypy_output(stdout: str, returncode: int) -> dict[str, int]:
    if returncode not in (0, 1):
        raise RuntimeError(f"mypy exited unexpectedly with code {returncode}")
    counts: collections.Counter[str] = collections.Counter()
    for line in (stdout or "").splitlines():
        m = _MYPY_ERR_RE.match(line.strip())
        if not m:
            continue
        rel = m.group(1).replace("\\", "/")
        code = m.group(2) or "misc"
        counts[f"{rel}::{code}"] += 1
    if returncode == 1 and not counts:
        raise RuntimeError("mypy exited 1 but produced zero parseable error lines (tool error?)")
    return dict(sorted(counts.items()))


def collect_mypy_compose(root: Path = _REPO_ROOT) -> dict[str, int]:
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "mypy", "_compose", "--ignore-missing-imports", "--no-error-summary"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Failed invoking mypy: {exc}") from exc
    return parse_mypy_output(proc.stdout or "", proc.returncode)


def run_ratchet(current: dict[str, int], baseline_path: Path) -> int:
    if not baseline_path.is_file():
        print(f"ERROR: Missing baseline file: {baseline_path}", file=sys.stderr)
        return 2
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    regressions, improvements = compare_counts(current, baseline)
    if improvements:
        print(f"mypy-compose-ratchet: {len(improvements)} key(s) improved (baseline can be tightened)")
    if regressions:
        print(f"mypy-compose-ratchet: FAILED — {len(regressions)} new/increased error(s):", file=sys.stderr)
        for line in regressions:
            print(f"  + {line}", file=sys.stderr)
        return 1
    print(f"mypy-compose-ratchet: OK (total={sum(current.values())}, baseline_total={sum(baseline.values())})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mypy ratchet gate for _compose.")
    parser.add_argument("--baseline", type=Path, default=_REPO_ROOT / ".ci" / "mypy_compose_baseline.json")
    args = parser.parse_args(argv)
    try:
        current = collect_mypy_compose()
    except RuntimeError as exc:
        print(f"mypy-compose-ratchet: TOOL ERROR — {exc}", file=sys.stderr)
        return 2
    return run_ratchet(current, args.baseline)


if __name__ == "__main__":
    raise SystemExit(main())
