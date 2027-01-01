"""Tests for Item 1 (kilo #2): single-source _compose/edit_protocol.py negative-test matrix."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import edit_protocol as ep  # noqa: E402
from _compose import executor_loop as el  # noqa: E402


# ---------------------------------------------------------------- Exact-unique replace


def test_exact_unique_anchor_zero_ambiguous_case_ws_and_self_ref(tmp_path: Path) -> None:
    f = tmp_path / "mod.py"
    original = "def alpha():\n    return 'one'\n\ndef beta():\n    return 'one'\n"
    f.write_text(original, encoding="utf-8", newline="\n")

    # 0 occurrences
    r0 = ep.prepare_exact_unique_edit(tmp_path, "mod.py", "NO_MATCH", "x")
    assert r0["refusal_code"] == "anchor_not_found" and r0["verdict"] == "blocked"

    # 2 occurrences
    r2 = ep.prepare_exact_unique_edit(tmp_path, "mod.py", "return 'one'", "return 'two'")
    assert r2["refusal_code"] == "anchor_ambiguous" and r2["verdict"] == "blocked"

    # Unique only after case folding -> MUST refuse (exact means exact)
    rc = ep.prepare_exact_unique_edit(tmp_path, "mod.py", "DEF ALPHA():", "def alpha():")
    assert rc["refusal_code"] == "anchor_not_found"

    # Unique only after whitespace folding -> MUST refuse
    rw = ep.prepare_exact_unique_edit(tmp_path, "mod.py", "def  alpha():", "def alpha():")
    assert rw["refusal_code"] == "anchor_not_found"

    # Self-referential splice (replacement contains anchor) -> refused by default
    rs = ep.prepare_exact_unique_edit(tmp_path, "mod.py", "def alpha():", "def alpha():\n    pass\n# def alpha():")
    assert rs["refusal_code"] == "self_referential_splice"

    # No-op edit (post == pre) -> demoted, never complete
    rn = ep.prepare_exact_unique_edit(tmp_path, "mod.py", "def alpha():", "def alpha():")
    assert rn["outcome"] == "demoted_noop" and rn["refusal_code"] == "noop_edit" and rn["verdict"] == "unknown"

    # Tree untouched after all refusals
    assert f.read_text(encoding="utf-8") == original

    # Valid exact-unique edit succeeds and binds hashes
    prop = ep.prepare_exact_unique_edit(tmp_path, "mod.py", "def alpha():\n    return 'one'", "def alpha():\n    return 'updated'")
    assert prop["ok"] is True and prop["pre_sha256"] != prop["post_sha256"]
    applied = ep.apply_edit_proposal(tmp_path, prop)
    assert applied["ok"] is True and applied["mutated"] is True
    assert ep.verify_edit_result(applied) == (True, None)
    assert "return 'updated'" in f.read_text(encoding="utf-8")
    assert "def beta():\n    return 'one'" in f.read_text(encoding="utf-8")


# ---------------------------------------------------------------- Full-function replacement


def test_full_function_replace_siblings_imports_and_ast(tmp_path: Path) -> None:
    f = tmp_path / "funcs.py"
    src = (
        "def keep_me(x):\n"
        "    return x + 1\n"
        "\n"
        "def target(y):\n"
        "    return y * 2\n"
    )
    f.write_text(src, encoding="utf-8", newline="\n")

    # Dropping sibling -> refused
    r_sib = ep.prepare_full_function_edit(
        tmp_path, "funcs.py", "target", "def target(y):\n    return y * 3\n",
    )
    assert r_sib["ok"] is True

    r_drop = ep.prepare_full_function_edit(
        tmp_path, "funcs.py", "target", "def renamed(y):\n    return y * 3\n",
    )
    assert r_drop["ok"] is False and r_drop["refusal_code"] == "replacement_missing_target_function:target"

    # Undeclared new import -> refused
    r_imp = ep.prepare_full_function_edit(
        tmp_path, "funcs.py", "target", "import os\ndef target(y):\n    return y * 3\n",
    )
    assert r_imp["ok"] is False and r_imp["refusal_code"] is not None and r_imp["refusal_code"].startswith("new_imports_forbidden")

    # Syntax error -> refused
    r_syn = ep.prepare_full_function_edit(
        tmp_path, "funcs.py", "target", "def target(y:\n    return y\n",
    )
    assert r_syn["ok"] is False and r_syn["refusal_code"] is not None and r_syn["refusal_code"].startswith("ast_syntax_error")

    # Declared allowed new import passes
    r_ok_imp = ep.prepare_full_function_edit(
        tmp_path, "funcs.py", "target", "import math\ndef target(y):\n    return math.floor(y)\n",
        allowed_new_imports=["math"],
    )
    assert r_ok_imp["ok"] is True
    applied = ep.apply_edit_proposal(tmp_path, r_ok_imp)
    assert applied["ok"] is True and applied["mutated"] is True
    assert "def keep_me(x):" in f.read_text(encoding="utf-8")


# ---------------------------------------------------------------- Patch envelope ledger gate & drift


def test_patch_envelope_locked_without_proof_and_context_drift(tmp_path: Path) -> None:
    f = tmp_path / "p.txt"
    f.write_text("line1\nline2\nline3\n", encoding="utf-8", newline="\n")
    good_diff = "@@ -1,3 +1,3 @@\n line1\n-line2\n+LINE_TWO\n line3\n"
    drifted_diff = "@@ -1,3 +1,3 @@\n line1\n-lineWRONG\n+LINE_TWO\n line3\n"

    # Locked when no ledger proof
    r_lock = ep.prepare_patch_envelope_edit(tmp_path, "p.txt", good_diff, ledger_rows=[], endpoint_label="kilo-auto-free")
    assert r_lock["ok"] is False and r_lock["refusal_code"] == "patch_envelope_locked_no_ledger_proof"

    # Unlocked with 10 passing diff-edit rows for that endpoint
    rows: list[dict[str, Any]] = [
        {"run_id": f"run-{i}", "called_endpoint": "kilo-auto-free", "task_class": "diff-edit", "outcome": "completed", "pass": "true"}
        for i in range(10)
    ]
    # Context drift by 1 line refuses whole patch
    r_drift = ep.prepare_patch_envelope_edit(tmp_path, "p.txt", drifted_diff, ledger_rows=rows, endpoint_label="kilo-auto-free")
    assert r_drift["ok"] is False and r_drift["refusal_code"] == "patch_context_mismatch"
    assert f.read_text(encoding="utf-8") == "line1\nline2\nline3\n"

    # Exact context applies cleanly
    r_ok = ep.prepare_patch_envelope_edit(tmp_path, "p.txt", good_diff, ledger_rows=rows, endpoint_label="kilo-auto-free")
    assert r_ok["ok"] is True
    applied = ep.apply_edit_proposal(tmp_path, r_ok)
    assert applied["ok"] is True and f.read_text(encoding="utf-8") == "line1\nLINE_TWO\nline3\n"


# ---------------------------------------------------------------- Drift, seal, multi-file, path, encoding


def test_approval_drift_voids_apply_and_seal_mismatch_rejected(tmp_path: Path) -> None:
    f = tmp_path / "drift.py"
    f.write_text("VAL = 1\n", encoding="utf-8")
    prop = ep.prepare_exact_unique_edit(tmp_path, "drift.py", "VAL = 1", "VAL = 2")
    assert prop["ok"] is True

    # Tampered seal rejected
    bad_prop = dict(prop)
    bad_prop["detail"] = "tampered"
    rs = ep.apply_edit_proposal(tmp_path, bad_prop)
    assert rs["refusal_code"] == "proposal_seal_mismatch"

    # File changes between proposal and approval -> approval void!
    f.write_text("VAL = 999\n", encoding="utf-8")
    rd = ep.apply_edit_proposal(tmp_path, prop, expected_pre_sha256=prop["pre_sha256"], expected_post_sha256=prop["post_sha256"])
    assert rd["ok"] is False and rd["refusal_code"] == "pre_hash_drift_approval_void"
    assert f.read_text(encoding="utf-8") == "VAL = 999\n"


def test_multi_file_secret_git_and_encoding_preservation(tmp_path: Path) -> None:
    # Multi-file refused named
    rm = ep.reject_multi_file_edit(["a.py", "b.py"])
    assert rm["refusal_code"] == "multi_file_edit_out_of_scope"

    # .git/ and secret-named targets refused
    for bad in (".git/config", "credentials.txt", "config/secret.yaml", "../escape.py", ".env"):
        out = ep.prepare_exact_unique_edit(tmp_path, bad, "a", "b")
        assert out["ok"] is False and out["verdict"] == "blocked"

    # BOM + CRLF preserved when replacement matches CRLF
    bom_file = tmp_path / "win.txt"
    bom_file.write_bytes(b"\xef\xbb\xbfalpha\r\nbeta\r\n")
    # Mixing LF into CRLF file refused
    r_mix = ep.prepare_exact_unique_edit(tmp_path, "win.txt", "alpha\r\nbeta", "alpha\ngamma")
    assert r_mix["ok"] is False and r_mix["refusal_code"] == "encoding_newline_mismatch"
    # Preserving CRLF keeps both BOM and CRLF
    r_ok = ep.prepare_exact_unique_edit(tmp_path, "win.txt", "alpha\r\nbeta", "alpha\r\ngamma")
    assert r_ok["ok"] is True
    ep.apply_edit_proposal(tmp_path, r_ok)
    assert bom_file.read_bytes() == b"\xef\xbb\xbfalpha\r\ngamma\r\n"


def test_verify_edit_result_rejects_noop_complete_and_fixture_honest() -> None:
    bad_noop = {
        "schema": ep.SCHEMA,
        "verdict": "complete",
        "pre_sha256": "a" * 64,
        "post_sha256": "a" * 64,
        "absence_claimable": False,
    }
    bad_noop["result_seal"] = ep.compute_seal(bad_noop)
    assert ep.verify_edit_result(bad_noop) == (False, "noop_claimed_complete")

    fx = ep.edit_protocol_fixture()
    assert set(fx["cases"].keys()) == {"complete", "partial", "unknown", "blocked"}
    for name, case in fx["cases"].items():
        assert case["verdict"] == name
        assert case["absence_claimable"] is False

    # Routing proof: executor_loop edit tool dispatches through edit_protocol
    out = el.execute_declared_tool(Path("."), "apply_patch_envelope", {"path": "x.py", "diff": "@@ -1 +1 @@\n-a\n+b\n"})
    assert out["refusal_code"] == "patch_envelope_locked_no_ledger_proof"
