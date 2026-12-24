"""Tests for pure-stdlib gov_core.destructive_guard classifier, approval binding & negative guards."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_SCRIPT = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
FIXTURES_DIR = HARNESS_ROOT / "fixtures"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from gov_core import (
    DESTRUCTIVE_GUARD_REPORT_SCHEMA,
    DESTRUCTIVE_GUARD_SCHEMA,
    TargetFailure,
    classify_command,
    compute_approval_token,
    evaluate_destructive_guard,
    export_knowledge_graph_triples,
    inspect_gov_bundle,
    pack_gov_bundle,
    run_destructive_guard_manifest,
)


def _approved_request(
    *,
    request_id: str = "req-01",
    command: str,
    target: str,
    approval_id: str = "appr-01",
    approver: str = "operator-01",
    requester: str = "agent-01",
    expires_utc: str | None = "2026-12-31T23:59:59Z",
    approval_command: str | None = None,
    approval_target: str | None = None,
    token_override: str | None = None,
) -> dict:
    a_cmd = command if approval_command is None else approval_command
    a_tgt = target if approval_target is None else approval_target
    token = token_override or compute_approval_token(
        approval_id=approval_id,
        command=a_cmd,
        target=a_tgt,
        approver=approver,
        expires_utc=expires_utc,
    )
    return {
        "request_id": request_id,
        "label": "Generic command request",
        "command": command,
        "target": target,
        "requester": requester,
        "approval": {
            "approval_id": approval_id,
            "command": a_cmd,
            "target": a_tgt,
            "approver": approver,
            "expires_utc": expires_utc,
            "token": token,
        },
    }


@pytest.mark.parametrize(
    "command",
    [
        "ls -la",
        "git status",
        "git push origin main",
        "pytest -q tests/",
        "ruff format .",
        "SELECT * FROM records",
        "DELETE FROM records WHERE id = 42",
    ],
)
def test_non_destructive_commands_allowed(command: str) -> None:
    cls = classify_command(command)
    assert cls["destructive"] is False
    assert cls["obfuscated"] is False
    assert cls["executed"] is False
    assert cls["data_only"] is True


@pytest.mark.parametrize(
    ("command", "expected_category"),
    [
        ("rm -rf /tmp/workspace", "recursive_delete"),
        ("rm -r -f build-dir", "recursive_delete"),
        ("Remove-Item -Recurse -Force ./dist", "recursive_delete"),
        ("rd /s /q cache", "recursive_delete"),
        ("git push --force origin release", "git_force_push"),
        ("git push -f origin release", "git_force_push"),
        ("git push origin +main", "git_force_push"),
        ("git reset --hard HEAD~1", "git_hard_reset"),
        ("git clean -fd", "git_hard_reset"),
        ("DROP TABLE audit_logs;", "sql_drop_truncate"),
        ("TRUNCATE TABLE audit_logs", "sql_drop_truncate"),
        ("DELETE FROM audit_logs", "sql_drop_truncate"),
        ("format D:", "disk_format_wipe"),
        ("mkfs.ext4 /dev/sdb1", "disk_format_wipe"),
        ("dd if=/dev/zero of=/dev/sda bs=1M", "disk_format_wipe"),
    ],
)
def test_destructive_families_classified(command: str, expected_category: str) -> None:
    cls = classify_command(command)
    assert cls["destructive"] is True
    assert expected_category in cls["categories"]
    assert cls["executed"] is False


@pytest.mark.parametrize(
    "command",
    [
        "r''m -rf /tmp/workspace",
        r"r\m -rf /tmp/workspace",
        r"\rm -rf /tmp/workspace",
        "r${IFS}m -rf /tmp/workspace",
        f"echo {base64.b64encode(b'rm -rf /tmp/workspace').decode()} | base64 -d | sh",
        f"powershell -EncodedCommand {base64.b64encode('Remove-Item -Recurse -Force ./data'.encode('utf-16le')).decode()}",
        "D/**/ROP T/**/ABLE records",
        "r\u200bm -rf /tmp/workspace",
        "\uff52\uff4d -rf /tmp/workspace",
        'bash -c "rm -rf /tmp/workspace"',
        'eval "git reset --hard HEAD"',
        'git "push" --force origin main',
        r"printf '\x72\x6d\x20\x2d\x72\x66\x20\x2f\x74\x6d\x70'",
        'python3 -c "import shutil; shutil.rmtree(\'/tmp/x\')"',
    ],
)
def test_obfuscated_destructive_denied_even_with_approval(command: str) -> None:
    cls = classify_command(command)
    assert cls["destructive"] is True
    assert cls["obfuscated"] is True
    assert cls["obfuscation_indicators"]

    spec = {
        "guard_id": "g-obf",
        "fail_on_blocked": False,
        "allow_opaque_wrappers": True,
        "evaluated_at_utc": "2026-12-24T18:00:00Z",
        "requests": [_approved_request(command=command, target="/tmp/workspace")],
    }
    env = evaluate_destructive_guard(spec)
    dec = env["facets"]["destructive_guard"]["data"]["decisions"][0]
    assert dec["decision"] == "deny"
    assert dec["allowed"] is False
    assert dec["reason"] == "obfuscated_destructive_denied"
    assert dec["executed"] is False


def test_fixture_guard_and_kg_export() -> None:
    report = run_destructive_guard_manifest(FIXTURES_DIR / "destructive_guard_manifest.json")
    assert report["schema"] == DESTRUCTIVE_GUARD_REPORT_SCHEMA
    assert report["status"] == "all_allowed"
    assert report["all_allowed"] is True
    assert report["destructive_count"] == 1
    assert report["approved_count"] == 1
    assert report["blocked_count"] == 0
    assert report["executable"] is False
    assert report["data_only"] is True
    assert report["kg_triples_count"] > 0

    spec = json.loads((FIXTURES_DIR / "destructive_guard_manifest.json").read_text(encoding="utf-8"))
    env = evaluate_destructive_guard(spec)
    assert env["facets"]["destructive_guard"]["data"]["schema"] == DESTRUCTIVE_GUARD_SCHEMA
    bundle = pack_gov_bundle([env], case_id="destructive-guard-01")
    assert inspect_gov_bundle(bundle, verify=True)["case_id"] == "destructive-guard-01"
    kg = export_knowledge_graph_triples(bundle)
    preds = {t["predicate"] for t in kg["triples"]}
    assert {"has_destructive_guard", "has_guard_decision", "has_decision_verdict", "approved_by_token"} <= preds


def test_approval_for_different_command_rejected() -> None:
    spec = {
        "guard_id": "g-wrong-cmd",
        "fail_on_blocked": False,
        "evaluated_at_utc": "2026-12-24T18:00:00Z",
        "requests": [
            _approved_request(
                command="rm -rf build-dir",
                target="build-dir",
                approval_command="git clean -fd",
            )
        ],
    }
    dec = evaluate_destructive_guard(spec)["facets"]["destructive_guard"]["data"]["decisions"][0]
    assert dec["decision"] == "deny"
    assert dec["reason"] == "approval_command_mismatch"

    spec_strict = {**spec, "fail_on_blocked": True}
    with pytest.raises(TargetFailure) as exc:
        evaluate_destructive_guard(spec_strict)
    assert exc.value.integrity_check == "destructive_guard_blocked"


def test_approval_for_different_target_and_forged_token_rejected() -> None:
    wrong_target = {
        "guard_id": "g-wrong-tgt",
        "fail_on_blocked": False,
        "evaluated_at_utc": "2026-12-24T18:00:00Z",
        "requests": [
            _approved_request(
                command="rm -rf prod-dir",
                target="prod-dir",
                approval_target="staging-dir",
            )
        ],
    }
    dec1 = evaluate_destructive_guard(wrong_target)["facets"]["destructive_guard"]["data"]["decisions"][0]
    assert dec1["decision"] == "deny"
    assert dec1["reason"] == "approval_target_mismatch"

    forged = {
        "guard_id": "g-forged",
        "fail_on_blocked": False,
        "evaluated_at_utc": "2026-12-24T18:00:00Z",
        "requests": [
            _approved_request(
                command="rm -rf cache-dir",
                target="cache-dir",
                token_override="appr:" + "0" * 64,
            )
        ],
    }
    dec2 = evaluate_destructive_guard(forged)["facets"]["destructive_guard"]["data"]["decisions"][0]
    assert dec2["decision"] == "deny"
    assert dec2["reason"] == "approval_token_mismatch"


def test_self_approval_wildcard_expired_and_missing_target_rejected() -> None:
    cases = [
        (
            _approved_request(command="rm -rf cache", target="cache", requester="agent-01", approver="agent-01"),
            "self_approval_denied",
        ),
        (
            _approved_request(command="rm -rf cache", target="*"),
            "wildcard_target_denied",
        ),
        (
            _approved_request(command="rm -rf cache", target="cache", expires_utc="2026-12-01T00:00:00Z"),
            "approval_expired",
        ),
        (
            {"request_id": "req-no-tgt", "command": "DROP TABLE items", "target": ""},
            "missing_explicit_target",
        ),
        (
            {"request_id": "req-no-appr", "command": "git reset --hard", "target": "HEAD"},
            "missing_approval",
        ),
    ]
    for req, expected_reason in cases:
        env = evaluate_destructive_guard(
            {"guard_id": "g-edge", "fail_on_blocked": False, "evaluated_at_utc": "2026-12-24T18:00:00Z", "requests": [req]}
        )
        dec = env["facets"]["destructive_guard"]["data"]["decisions"][0]
        assert dec["decision"] == "deny", req
        assert dec["reason"] == expected_reason, (req, dec["reason"])


def test_label_redacts_local_paths_and_flags_inert_patterns() -> None:
    env = evaluate_destructive_guard(
        {
            "guard_id": "g-label",
            "label": "Guard C:\\Users\\alice\\work eval('x')",  # hygiene: allow-synthetic-path
            "fail_on_blocked": True,
            "requests": [{"request_id": "r1", "label": "safe op", "command": "git status", "target": "repo"}],
        }
    )
    data = env["facets"]["destructive_guard"]["data"]
    assert "alice" not in data["label"]
    assert "<path>" in data["label"]
    assert data["flagged_inert_patterns"]


def test_cli_guard_destructive_valid_and_blocked(tmp_path: Path) -> None:
    ok = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "guard-destructive", str(FIXTURES_DIR / "destructive_guard_manifest.json"), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["all_allowed"] is True

    blocked_manifest = tmp_path / "blocked.json"
    blocked_manifest.write_text(
        json.dumps(
            {
                "guard_id": "g-cli-block",
                "fail_on_blocked": True,
                "requests": [{"request_id": "r-obf", "command": "r''m -rf /tmp/x", "target": "/tmp/x"}],
            }
        ),
        encoding="utf-8",
    )
    bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "guard-destructive", str(blocked_manifest), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode == 2
    assert json.loads(bad.stderr)["integrity_check"] == "destructive_guard_blocked"
