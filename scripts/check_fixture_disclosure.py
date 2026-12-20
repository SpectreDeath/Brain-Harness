"""Guard requiring a non-empty disclosure trailer when eval fixtures change (chunk 6 #27)."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

_WATCHED_PREFIXES = ("harness-skill-factory/fixtures/",)
_ZERO_SHA = "0" * 40
_DISCLOSURE_RE = re.compile(r"(?im)^(?:fixture-change|fixture disclosure|fixture update):[^\S\n]*\S")


def check_disclosure(changed_files: list[str], commit_messages: str) -> tuple[bool, str]:
    touched = [f for f in changed_files if f.replace("\\", "/").startswith(_WATCHED_PREFIXES)]
    if not touched:
        return True, "No eval fixtures modified."
    if _DISCLOSURE_RE.search(commit_messages):
        return True, f"Disclosure trailer present for {len(touched)} fixture file(s)."
    return (
        False,
        f"Eval fixture(s) modified without a non-empty 'Fixture-Change: <reason>' trailer: {touched}",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Require disclosure trailer when eval fixtures change.")
    parser.add_argument("--base", default="HEAD~1")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)

    if args.base == _ZERO_SHA:
        print("Initial branch push (all-zero base SHA); checking HEAD commit only.")
        rev_range = [args.head]
        diff_args = ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", args.head]
    else:
        rev_range = [f"{args.base}..{args.head}"]
        diff_args = ["git", "diff", "--name-only", f"{args.base}..{args.head}"]

    files_proc = subprocess.run(diff_args, capture_output=True, text=True, timeout=30, check=False)
    if files_proc.returncode != 0:
        print(f"git diff failed: {files_proc.stderr}", file=sys.stderr)
        return 2
    changed = [ln.strip() for ln in files_proc.stdout.splitlines() if ln.strip()]

    msg_proc = subprocess.run(
        ["git", "log", "--pretty=%B", *rev_range],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if msg_proc.returncode != 0:
        print(f"git log failed: {msg_proc.stderr}", file=sys.stderr)
        return 2

    ok, detail = check_disclosure(changed, msg_proc.stdout)
    print(detail)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
