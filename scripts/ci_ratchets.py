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


def _git_tracked_files(root: Path = _REPO_ROOT) -> set[str]:
    try:
        proc = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=root,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Failed running git ls-files: {exc}") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git ls-files exited {proc.returncode}: {err}")
    return {
        p.replace("\\", "/")
        for p in proc.stdout.decode("utf-8", errors="replace").split("\0")
        if p
    }


def parse_ruff_output(
    stdout: str,
    returncode: int,
    *,
    root: Path = _REPO_ROOT,
    tracked_files: set[str] | None = None,
) -> dict[str, int]:
    """Parse ``ruff --output-format json`` strictly; fail closed on tool errors."""
    if returncode not in (0, 1):
        raise RuntimeError(f"ruff exited unexpectedly with code {returncode}")
    raw = (stdout or "").strip()
    if not raw:
        raise RuntimeError(f"ruff exited {returncode} with empty stdout (tool error?)")
    try:
        items = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ruff produced invalid JSON output: {exc}") from exc
    if not isinstance(items, list):
        raise RuntimeError("ruff JSON output must be a list")
    if returncode == 1 and not items:
        raise RuntimeError("ruff exited 1 but reported zero violations (tool error?)")
    counts: collections.Counter[str] = collections.Counter()
    root_resolved = root.resolve()
    for it in items:
        if not isinstance(it, dict) or "filename" not in it or "code" not in it:
            raise RuntimeError("ruff JSON entry missing 'filename' or 'code'")
        rel = Path(it["filename"]).resolve().relative_to(root_resolved).as_posix()
        if tracked_files is not None and rel not in tracked_files:
            continue
        counts[f"{rel}::{it['code']}"] += 1
    return dict(sorted(counts.items()))


def collect_ruff_f401_f841(root: Path = _REPO_ROOT) -> dict[str, int]:
    tracked = _git_tracked_files(root)
    try:
        proc = subprocess.run(
            ["ruff", "check", "--select", "F401,F841", "--output-format", "json", "."],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Failed invoking ruff: {exc}") from exc
    return parse_ruff_output(proc.stdout or "", proc.returncode, root=root, tracked_files=tracked)


def parse_mypy_output(stdout: str, returncode: int) -> dict[str, int]:
    """Parse mypy error lines strictly; fail closed on tool errors."""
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


def collect_mypy_src_harness(root: Path = _REPO_ROOT, *, platform: str = "linux") -> dict[str, int]:
    try:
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
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Failed invoking mypy: {exc}") from exc
    return parse_mypy_output(proc.stdout or "", proc.returncode)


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

    try:
        if args.check == "ruff":
            bpath = args.baseline or (_REPO_ROOT / ".ci" / "ruff_f401_f841_baseline.json")
            current = collect_ruff_f401_f841()
            return _run_ratchet("ruff-f401-f841-ratchet", current, bpath)
        bpath = args.baseline or (_REPO_ROOT / ".ci" / "mypy_src_harness_baseline.json")
        current = collect_mypy_src_harness(platform=args.platform)
        return _run_ratchet("mypy-src-harness-ratchet", current, bpath)
    except RuntimeError as exc:
        print(f"{args.check}-ratchet: TOOL ERROR — {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
