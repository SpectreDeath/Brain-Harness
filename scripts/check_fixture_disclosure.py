"""Guard requiring an explicit disclosure trailer when eval fixtures change (chunk 6 #27)."""

from __future__ import annotations

import argparse
import subprocess
import sys

_WATCHED_PREFIXES = ("harness-skill-factory/fixtures/",)
_DISCLOSURE_MARKERS = ("fixture-change:", "fixture disclosure:", "fixture update:")


def check_disclosure(changed_files: list[str], commit_message: str) -> tuple[bool, str]:
    touched = [f for f in changed_files if f.replace("\\", "/").startswith(_WATCHED_PREFIXES)]
    if not touched:
        return True, "No eval fixtures modified."
    msg_lower = commit_message.lower()
    if any(marker in msg_lower for marker in _DISCLOSURE_MARKERS):
        return True, f"Disclosure trailer present for {len(touched)} fixture file(s)."
    return (
        False,
        f"Eval fixture(s) modified without a 'Fixture-Change:' disclosure trailer in commit message: {touched}",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Require disclosure trailer when eval fixtures change.")
    parser.add_argument("--base", default="HEAD~1")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)

    files_proc = subprocess.run(
        ["git", "diff", "--name-only", f"{args.base}..{args.head}"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if files_proc.returncode != 0:
        print(f"git diff failed: {files_proc.stderr}", file=sys.stderr)
        return 2
    changed = [ln.strip() for ln in files_proc.stdout.splitlines() if ln.strip()]

    msg_proc = subprocess.run(
        ["git", "log", "-1", "--pretty=%B", args.head],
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
