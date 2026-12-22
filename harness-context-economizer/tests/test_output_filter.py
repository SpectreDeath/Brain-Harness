"""Tests for semantic command-output filtering and byte-measured context receipts."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_SCRIPT = HARNESS_ROOT / ".agents" / "skills" / "token-economizer" / "scripts" / "ctx_cli.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from ctx_core import (  # noqa: E402
    CLAIM_DISCIPLINE_NOTE,
    CONTEXT_FILTER_RECEIPT_SCHEMA,
    ENVELOPE_SCHEMA,
    apply_output_filter_bytes,
    classify_command_kind,
)


def _facet(env: dict) -> dict:
    assert env["schema"] == ENVELOPE_SCHEMA
    data = env["facets"]["context_output_filter"]["data"]
    assert data["schema"] == CONTEXT_FILTER_RECEIPT_SCHEMA
    assert data["est_tokens_label"] == "estimate_bytes_div_4"
    assert data["bytes_basis"] == "measured_actual_bytes"
    assert data["claim_discipline"] == CLAIM_DISCIPLINE_NOTE
    assert data["receipt_id"].startswith("ctxflt:")
    return data


def test_never_blocks_exception_binary_empty_huge_line_unknown() -> None:
    raw = b"test_a PASSED\n" * 40

    def _boom(_text: str):
        raise RuntimeError("filter crash")

    emitted, env = apply_output_filter_bytes(raw, ["pytest", "-v"], filter_fn=_boom)
    assert emitted == raw
    assert _facet(env)["fallback_reason"] == "filter_exception"

    for bad_bytes in (b"\x00\x01binary\x02", b"\xff\xfeinvalid-utf8"):
        emitted_bin, env_bin = apply_output_filter_bytes(bad_bytes, ["pytest", "-v"])
        assert emitted_bin == bad_bytes
        assert _facet(env_bin)["fallback_reason"] == "non_utf8_binary"

    emitted_empty, env_empty = apply_output_filter_bytes(b"", ["pytest", "-v"])
    assert emitted_empty == b""
    assert _facet(env_empty)["fallback_reason"] == "empty_input"

    huge = (b"x" * 200_000) + b"\n"
    emitted_huge, env_huge = apply_output_filter_bytes(huge, ["pytest", "-v"])
    assert len(emitted_huge) <= len(huge)
    assert _facet(env_huge)["raw_bytes"] == len(huge)

    emitted_unk, env_unk = apply_output_filter_bytes(raw, ["some-custom-tool", "--flag"])
    assert emitted_unk == raw
    assert _facet(env_unk)["command_kind"] == "passthrough"
    assert _facet(env_unk)["fallback_reason"] == "unknown_command"


@pytest.mark.parametrize(
    "cmd,tiny",
    [
        (["pytest", "-q"], b".\n1 passed in 0.01s\n"),
        (["ruff", "check", "."], b"All checks passed!\n"),
        (["git", "status", "-s"], b"M a.py\n"),
        (["git", "log", "-n", "1", "--oneline"], b"abc1234 fix\n"),
        (["grep", "foo", "a.py"], b"a.py:1:foo\n"),
    ],
)
def test_never_worse_tiny_outputs_emit_raw(cmd: list[str], tiny: bytes) -> None:
    emitted, env = apply_output_filter_bytes(tiny, cmd)
    assert emitted == tiny
    data = _facet(env)
    assert data["emitted_bytes"] == data["raw_bytes"]
    assert data["saved_bytes"] == 0
    assert data["fallback_reason"] == "not_smaller_than_raw"


def test_nothing_hidden_pytest_failure_in_middle_of_500_passing_lines(tmp_path: Path) -> None:
    pre = [f"tests/test_mod.py::test_pass_{i:03d} PASSED" for i in range(250)]
    mid = [
        "tests/test_mod.py::test_boom_middle FAILED",
        "E   AssertionError: expected 42 got 99",
    ]
    post = [f"tests/test_mod.py::test_pass_{i:03d} PASSED" for i in range(250, 500)]
    tail = [
        "tests/test_mod.py::test_skip_1 SKIPPED",
        "tests/test_mod.py::test_skip_2 SKIPPED",
        "tests/test_mod.py::test_xfail_1 XFAIL",
        "=== 500 passed, 1 failed, 2 skipped, 1 xfailed in 1.23s ===",
    ]
    raw = ("\n".join(pre + mid + post + tail) + "\n").encode("utf-8")
    raw_log = str(tmp_path / "raw_pytest.txt")

    emitted, env = apply_output_filter_bytes(raw, ["pytest", "-v"], raw_log_path=raw_log, rerun_cmd="pytest -v")
    out = emitted.decode("utf-8")
    assert len(emitted) < len(raw)
    assert "test_boom_middle FAILED" in out
    assert "AssertionError: expected 42 got 99" in out
    assert "500 passed, 1 failed, 2 skipped, 1 xfailed" in out
    assert "passed_lines=500" in out
    assert "skipped_lines=2" in out
    assert "xfailed_lines=1" in out
    assert f"full output: {raw_log}" in out

    data = _facet(env)
    assert data["raw_bytes"] == len(raw)
    assert data["emitted_bytes"] == len(emitted)
    assert data["saved_bytes"] == len(raw) - len(emitted)
    assert data["est_tokens_in"] == len(raw) // 4
    assert data["est_tokens_out"] == len(emitted) // 4
    assert data["elided_counts"]["passed_lines"] == 500
    assert data["elided_counts"]["skipped_lines"] == 2
    assert data["elided_counts"]["xfailed_lines"] == 1


def test_pytest_collection_error_kept_verbatim() -> None:
    lines = [
        *[f"tests/test_ok.py::test_ok_{i} PASSED" for i in range(60)],
        "ERROR collecting tests/test_broken.py",
        "ModuleNotFoundError: No module named 'missing_dep'",
        "=== 60 passed, 1 error in 0.42s ===",
    ]
    raw = ("\n".join(lines) + "\n").encode("utf-8")
    emitted, env = apply_output_filter_bytes(raw, ["pytest", "-v"])
    out = emitted.decode("utf-8")
    assert "ERROR collecting tests/test_broken.py" in out
    assert "ModuleNotFoundError: No module named 'missing_dep'" in out
    assert _facet(env)["saved_bytes"] > 0


def test_ruff_git_and_grep_semantic_filters() -> None:
    # Ruff classic + grouped by rule + file
    ruff_lines = [
        *[f"pkg/a.py:{i}:1: F401 'os' imported but unused" for i in range(1, 15)],
        *[f"pkg/b.py:{i}:1: E501 line too long" for i in range(1, 10)],
        "Found 23 errors.",
    ]
    ruff_raw = ("\n".join(ruff_lines) + "\n").encode("utf-8")
    ruff_out, ruff_env = apply_output_filter_bytes(ruff_raw, ["ruff", "check", "."])
    ruff_txt = ruff_out.decode("utf-8")
    assert "F401 pkg/a.py (x14)" in ruff_txt
    assert "E501 pkg/b.py (x9)" in ruff_txt
    assert "Found 23 errors." in ruff_txt
    assert _facet(ruff_env)["saved_bytes"] > 0

    # Git status verbose -> compact
    gs_raw = (
        "On branch main\n"
        "Your branch is up to date with 'origin/main'.\n\n"
        "Changes not staged for commit:\n"
        '  (use "git add <file>..." to update what will be committed)\n'
        '  (use "git restore <file>..." to discard working directory changes)\n'
        "\tmodified:   pkg/a.py\n"
        "\tmodified:   pkg/b.py\n\n"
        "Untracked files:\n"
        '  (use "git add <file>..." to include in what will be committed)\n'
        "\tnew_file.py\n"
    ).encode("utf-8")
    gs_out, gs_env = apply_output_filter_bytes(gs_raw, ["git", "status"])
    gs_txt = gs_out.decode("utf-8")
    assert "pkg/a.py" in gs_txt and "pkg/b.py" in gs_txt and "new_file.py" in gs_txt
    assert "hint_lines=" in gs_txt
    assert _facet(gs_env)["saved_bytes"] > 0

    # Git diff -> body lines elided (only bypass shows body)
    diff_lines = [
        "diff --git a/pkg/a.py b/pkg/a.py",
        "index 1111111..2222222 100644",
        "--- a/pkg/a.py",
        "+++ b/pkg/a.py",
        "@@ -1,3 +1,30 @@",
        *[f"+added line {i} SECRET_BODY_TOKEN_{i}" for i in range(30)],
    ]
    diff_raw = ("\n".join(diff_lines) + "\n").encode("utf-8")
    diff_out, diff_env = apply_output_filter_bytes(diff_raw, ["git", "diff"])
    diff_txt = diff_out.decode("utf-8")
    assert "pkg/a.py: +30/-0" in diff_txt
    assert "SECRET_BODY_TOKEN" not in diff_txt
    assert "diff_body_lines=" in diff_txt
    assert _facet(diff_env)["saved_bytes"] > 0

    # Git log -> short sha + subject
    log_raw = "".join(
        f"commit {i:040x}\nAuthor: Dev <dev@example.com>\nDate: Tue Dec 22 12:00:00 2026 -0500\n\n    Subject {i}\n\n    Body detail line {i}\n\n"
        for i in range(1, 8)
    ).encode("utf-8")
    log_out, log_env = apply_output_filter_bytes(log_raw, ["git", "log"])
    log_txt = log_out.decode("utf-8")
    assert "Subject 1" in log_txt and "Author:" not in log_txt
    assert _facet(log_env)["saved_bytes"] > 0

    # Grep -> grouped by file with counts
    grep_raw = "".join(f"src/file_{i % 2}.py:{i}:match text here for pattern\n" for i in range(1, 31)).encode("utf-8")
    grep_out, grep_env = apply_output_filter_bytes(grep_raw, ["grep", "-n", "pattern", "src"])
    grep_txt = grep_out.decode("utf-8")
    assert "src/file_0.py: 15 match(es)" in grep_txt
    assert "src/file_1.py: 15 match(es)" in grep_txt
    assert _facet(grep_env)["saved_bytes"] > 0


@pytest.mark.parametrize("expected_rc", [0, 1, 2, 5])
def test_cli_wrap_preserves_pytest_exit_codes_and_bypass_receipt(tmp_path: Path, expected_rc: int) -> None:
    test_file = tmp_path / "test_case.py"
    if expected_rc == 0:
        test_file.write_text("".join(f"def test_ok_{i}(): assert True\n" for i in range(25)), encoding="utf-8")
        target = str(test_file)
    elif expected_rc == 1:
        test_file.write_text("def test_fail(): assert 1 == 2\n" + "".join(f"def test_ok_{i}(): assert True\n" for i in range(25)), encoding="utf-8")
        target = str(test_file)
    elif expected_rc == 2:
        test_file.write_text("def broken(:\n    pass\n", encoding="utf-8")
        target = str(test_file)
    else:
        test_file.write_text("def test_skip(): pass\n", encoding="utf-8")
        target = str(test_file)

    receipt_path = tmp_path / f"receipt_{expected_rc}.json"
    extra = ["-k", "nonexistent_match"] if expected_rc == 5 else ["-v"]
    proc = subprocess.run(
        [
            sys.executable,
            str(CLI_SCRIPT),
            "filter-output",
            "--receipt",
            str(receipt_path),
            "--raw-dir",
            str(tmp_path),
            "--",
            sys.executable,
            "-m",
            "pytest",
            target,
            *extra,
        ],
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == expected_rc, proc.stderr.decode("utf-8", errors="replace")
    rec_env = json.loads(receipt_path.read_text(encoding="utf-8"))
    data = _facet(rec_env)
    assert data["exit_code"] == expected_rc
    assert data["command_kind"] == "pytest"
    if data["saved_bytes"] > 0:
        assert data["raw_log_path"] is not None
        assert Path(data["raw_log_path"]).is_file()
    if expected_rc == 1:
        assert b"test_fail FAILED" in proc.stdout
    if expected_rc == 2:
        assert b"ERROR collecting" in proc.stdout

    # Bypass still writes receipt and returns raw unfiltered bytes + same exit code
    bypass_receipt = tmp_path / f"bypass_{expected_rc}.json"
    proc_b = subprocess.run(
        [
            sys.executable,
            str(CLI_SCRIPT),
            "filter-output",
            "--bypass",
            "--receipt",
            str(bypass_receipt),
            "--",
            sys.executable,
            "-m",
            "pytest",
            target,
            *extra,
        ],
        capture_output=True,
        timeout=30,
    )
    assert proc_b.returncode == expected_rc
    bdata = _facet(json.loads(bypass_receipt.read_text(encoding="utf-8")))
    assert bdata["bypass"] is True
    assert bdata["fallback_reason"] == "bypass"
    assert bdata["saved_bytes"] == 0


def test_classify_command_kind() -> None:
    assert classify_command_kind(["python", "-m", "pytest", "tests/"]) == "pytest"
    assert classify_command_kind("ruff check _compose/") == "ruff"
    assert classify_command_kind(["git", "diff", "--stat"]) == "git_diff"
    assert classify_command_kind(["git", "status"]) == "git_status"
    assert classify_command_kind(["git", "log", "-n", "5"]) == "git_log"
    assert classify_command_kind(["rg", "foo"]) == "grep"
    assert classify_command_kind(["echo", "hi"]) == "passthrough"


def test_cli_unwritable_receipt_preserves_stdout_and_exit_code(tmp_path: Path) -> None:
    # Point --receipt at a directory (unwritable as a file); child prints stdout and exits 3
    receipt_dir = tmp_path / "is_a_dir"
    receipt_dir.mkdir()
    proc = subprocess.run(
        [
            sys.executable,
            str(CLI_SCRIPT),
            "filter-output",
            "--receipt",
            str(receipt_dir),
            "--",
            sys.executable,
            "-c",
            "import sys; print('hello_stdout'); sys.exit(3)",
        ],
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 3
    assert b"hello_stdout" in proc.stdout
    assert b"Traceback" not in proc.stderr
    assert b"failed to write receipt" in proc.stderr


def test_cli_missing_command_exits_127_with_receipt(tmp_path: Path) -> None:
    receipt_path = tmp_path / "missing_cmd_receipt.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(CLI_SCRIPT),
            "filter-output",
            "--receipt",
            str(receipt_path),
            "--",
            "__nonexistent_cmd_xyz_12345__",
        ],
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 127
    assert b"Traceback" not in proc.stderr
    assert b"command not found" in proc.stderr
    mdata = _facet(json.loads(receipt_path.read_text(encoding="utf-8")))
    assert mdata["exit_code"] == 127
    assert mdata["fallback_reason"] == "command_not_found"
    assert mdata["stderr_bytes"] == len(proc.stderr)


def test_cli_empty_receipt_flag_warns_on_stderr() -> None:
    proc = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "filter-output", "--receipt", "", "--", sys.executable, "-c", "print('ok')"],
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 0
    assert b"ok" in proc.stdout
    assert b"empty --receipt path ignored" in proc.stderr


def test_cli_signal_termination_maps_to_128_plus_sig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util
    from click.testing import CliRunner

    spec = importlib.util.spec_from_file_location("ctx_cli_sig_mod", CLI_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class _FakeProc:
        returncode = -15  # SIGTERM
        stdout = b"partial\n"
        stderr = b""

    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **kw: _FakeProc())
    receipt_path = tmp_path / "sigterm_receipt.json"
    res = CliRunner().invoke(mod.cli, ["filter-output", "--receipt", str(receipt_path), "--", "pytest", "-v"])
    assert res.exit_code == 143
    assert _facet(json.loads(receipt_path.read_text(encoding="utf-8")))["exit_code"] == 143


def test_cli_raw_write_failure_emits_unfiltered_without_dead_path(tmp_path: Path) -> None:
    # Passing a regular file as --raw-dir makes raw_file write fail deterministically on every OS.
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("blocker", encoding="utf-8")
    test_file = tmp_path / "test_many.py"
    test_file.write_text("".join(f"def test_ok_{i}(): assert True\n" for i in range(30)), encoding="utf-8")
    receipt_path = tmp_path / "rawwrite_receipt.json"

    proc = subprocess.run(
        [
            sys.executable,
            str(CLI_SCRIPT),
            "filter-output",
            "--receipt",
            str(receipt_path),
            "--raw-dir",
            str(blocker),
            "--",
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "-v",
        ],
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 0
    assert b"[filtered " not in proc.stdout
    assert b"test_ok_0 PASSED" in proc.stdout
    assert b"emitting unfiltered" in proc.stderr
    data = _facet(json.loads(receipt_path.read_text(encoding="utf-8")))
    assert data["fallback_reason"] == "raw_write_failed"
    assert data["raw_log_path"] is None
    assert data["saved_bytes"] == 0
    assert data["stderr_bytes"] == len(proc.stderr)
    assert data["stderr_bytes"] > 0


def test_cli_measures_stderr_bytes_in_receipt(tmp_path: Path) -> None:
    receipt_path = tmp_path / "stderr_receipt.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(CLI_SCRIPT),
            "filter-output",
            "--receipt",
            str(receipt_path),
            "--",
            sys.executable,
            "-c",
            "import sys; sys.stdout.write('out123\\n'); sys.stderr.write('err_payload_12345\\n')",
        ],
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 0
    data = _facet(json.loads(receipt_path.read_text(encoding="utf-8")))
    assert data["stderr_bytes"] == len(proc.stderr)
    assert data["stderr_bytes"] >= len(b"err_payload_12345")
    assert data["stderr_est_tokens"] == data["stderr_bytes"] // 4
    assert data["total_emitted_bytes"] == data["emitted_bytes"] + data["stderr_bytes"]
    assert data["savings_scope"] == "stdout_only_stderr_forwarded_unfiltered"


@pytest.mark.parametrize("err_name", ["ENOEXEC", "ELOOP", "ENAMETOOLONG"])
def test_cli_spawn_oserror_exits_126_with_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err_name: str) -> None:
    import errno
    import importlib.util
    from click.testing import CliRunner

    spec = importlib.util.spec_from_file_location("ctx_cli_oserr_mod", CLI_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    err_no = getattr(errno, err_name, errno.EIO)

    def _raise(*_a, **_kw):
        raise OSError(err_no, f"simulated {err_name}")

    monkeypatch.setattr(mod.subprocess, "run", _raise)
    receipt_path = tmp_path / f"{err_name.lower()}_receipt.json"
    res = CliRunner().invoke(mod.cli, ["filter-output", "--receipt", str(receipt_path), "--", "bad_bin"])
    assert res.exit_code == 126
    assert "Traceback" not in res.output
    data = _facet(json.loads(receipt_path.read_text(encoding="utf-8")))
    assert data["exit_code"] == 126
    assert data["fallback_reason"] == "spawn_oserror"
    assert data["stderr_bytes"] > 0
