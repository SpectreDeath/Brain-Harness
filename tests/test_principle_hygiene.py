"""Principle #10 hygiene gate: block investigation material, real subject names, and local user paths."""

from __future__ import annotations

import base64
import pathlib
import re
import sqlite3
import subprocess

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

# Base64-encoded lowercase tokens so the test itself does not embed raw subject identifiers.
_BLOCKED_SUBJECT_B64 = (
    "a2lyaw==",      # k...
    "dm91Z2h0",      # v...
    "dGhpZWw=",      # t...
    "bHV0bmljaw==",  # l...
    "d2ViYm9u",      # w...
    "aWNpag==",      # i...
    "cGFsYW50aXI=",  # p...
    "b3N0cA==",      # o...
)
_BLOCKED_SUBJECT_RX = re.compile(
    r"\b(?:" + "|".join(re.escape(base64.b64decode(b).decode("ascii")) for b in _BLOCKED_SUBJECT_B64) + r")\b",
    re.IGNORECASE,
)
_LOCAL_PATH_RX = re.compile(
    r"(?i:C:\\\\?Users\\\\?[A-Za-z0-9_.-]+|D:\\\\?GitHub\\\\?|SpectreDeath/)|/Users/[A-Za-z0-9_.-]+",
)
_TEXT_EXTS = {".md", ".py", ".json", ".yaml", ".yml", ".txt", ".csv", ".jsonl", ".dialog"}
_PATH_ALLOW_FILES = frozenset({
    "tests/test_principle_hygiene.py",
    "tests/test_compose.py",
    "tests/test_compose_deep_seams.py",
    "harness-reverse-engineering/_tools/re_core/io_guard.py",
    "harness-reverse-engineering/tests/test_re_core.py",
    "harness-reverse-engineering/tests/test_re_triage.py",
    "harness-reverse-engineering/tests/test_package_release_audit.py",
    "harness-reverse-engineering/tests/test_engines_golden.py",
    "harness-mind-artifact-miner/_tools/mind_core/conversations_miner.py",
})


def _tracked_files() -> list[pathlib.Path]:
    out = subprocess.run(
        ["git", "ls-files"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [REPO_ROOT / line.strip() for line in out.splitlines() if line.strip()]


def test_tracked_files_free_of_investigation_subjects_and_local_paths() -> None:
    subject_hits: list[str] = []
    path_hits: list[str] = []

    for p in _tracked_files():
        if not p.is_file():
            continue
        rel = p.relative_to(REPO_ROOT).as_posix()

        if p.suffix == ".db":
            conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            try:
                for (tbl,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                    for row in conn.execute(f"SELECT * FROM {tbl}"):
                        joined = " ".join(
                            val.decode("utf-8", errors="ignore") if isinstance(val, (bytes, bytearray)) else str(val)
                            for val in row
                            if val is not None
                        )
                        if _BLOCKED_SUBJECT_RX.search(joined):
                            subject_hits.append(f"{rel}:{tbl}")
                        if _LOCAL_PATH_RX.search(joined):
                            path_hits.append(f"{rel}:{tbl}")
            finally:
                conn.close()
            continue

        if p.suffix not in _TEXT_EXTS:
            continue
        text = p.read_text(encoding="utf-8-sig", errors="ignore")
        for idx, line in enumerate(text.splitlines(), 1):
            if "hygiene: allow-synthetic-path" in line:
                continue
            if _BLOCKED_SUBJECT_RX.search(line):
                subject_hits.append(f"{rel}:{idx}")
            if rel not in _PATH_ALLOW_FILES and _LOCAL_PATH_RX.search(line):
                path_hits.append(f"{rel}:{idx}")

    assert subject_hits == [], f"Tracked investigation subject tokens found: {subject_hits[:20]}"
    assert path_hits == [], f"Tracked local user/repo path leaks found: {path_hits[:20]}"


def test_no_demo_fallbacks_or_shell_true_in_runtime_code() -> None:
    import ast

    demo_rx = re.compile(r"\b[A-Z0-9]+-DEMO-001\b")
    demo_hits: list[str] = []
    shell_hits: list[str] = []

    for py in sorted(REPO_ROOT.glob("_compose/*.py")) + sorted(REPO_ROOT.glob("harness-*/_tools/*_core/*.py")) + sorted(
        REPO_ROOT.glob("harness-*/.agents/skills/*/scripts/*.py")
    ):
        txt = py.read_text(encoding="utf-8-sig", errors="ignore")
        rel = py.relative_to(REPO_ROOT).as_posix()
        for idx, line in enumerate(txt.splitlines(), 1):
            if demo_rx.search(line):
                demo_hits.append(f"{rel}:{idx}")
        tree = ast.parse(txt, filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        shell_hits.append(f"{rel}:{node.lineno}")

    assert demo_hits == [], f"Residual *-DEMO-001 fallbacks found: {demo_hits}"
    assert shell_hits == [], f"Disallowed shell=True found: {shell_hits}"
