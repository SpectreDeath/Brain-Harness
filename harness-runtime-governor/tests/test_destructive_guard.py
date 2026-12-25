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


# --- Addendum negative-test matrix (2026-12-24) ---


@pytest.mark.parametrize(
    "command",
    [
        "rm\t -rf /tmp/x",
        "rm\n-r\n-f /tmp/x",
        "rm \\\n-rf /tmp/x",
        "git\treset\n--hard HEAD~1",
        "ls && rm -rf /tmp/x",
        "false || git reset --hard",
        "echo ok; DROP TABLE records",
        "echo ok | xargs rm -rf",
        "find . -print0 | xargs -0 rm",
        "find . -name '*.tmp' -delete",
        "echo $(rm -rf /tmp/x)",
        "echo `rm -rf /tmp/x`",
        "env rm -rf /tmp/x",
        "sudo rm -rf /tmp/x",
        "command rm -rf /tmp/x",
        "nohup rm -rf /tmp/x",
        "timeout 10 rm -rf /tmp/x",
        "DROP TABLE users",
        "Drop Table users",
        "dRoP dAtAbAsE app",
        "D/**/ROP /*x*/ T/**/ABLE users",
        "git push -f origin main",
        "git push --force-with-lease origin main",
        "git push --force-if-includes origin main",
        "git reset --hard origin/main",
        "Remove-Item -Rec -For ./dist",
        "Remove-Item -Recu -Forc ./dist",
        "ri -r -fo ./dist",
        "rd /s /q cache",
        "rmdir /s /q cache",
        "del /s cache",
        "erase /s cache",
        "format C:",
        "format.com D: /q",
        "Format-Volume -DriveLetter D",
        "Clear-Disk -Number 1",
        "diskpart",
        "removeItem ./dist",
        "remove_item ./dist",
        "remove-item ./dist",
        "dropTable users",
        "drop_table users",
        "clearDisk 1",
        "formatVolume D",
        "gitForcePush origin main",
        "rmRf ./dist",
    ],
)
def test_matrix_obfuscation_prefixes_xargs_windows_and_case_variants(command: str) -> None:
    cls = classify_command(command)
    assert cls["destructive"] is True, (command, cls)
    assert cls["executed"] is False
    env = evaluate_destructive_guard(
        {"guard_id": "g-mat", "fail_on_blocked": False, "requests": [{"request_id": "r1", "command": command, "target": "t"}]}
    )
    dec = env["facets"]["destructive_guard"]["data"]["decisions"][0]
    assert dec["decision"] == "deny", (command, dec)
    assert dec["allowed"] is False


def test_matrix_approval_cwd_replay_substring_whitespace_and_case_rejected() -> None:
    base_cmd = "git push --force origin release-branch"
    base_target = "origin/release-branch"
    base_cwd = "repo/sub"
    tok = compute_approval_token(
        approval_id="appr-cwd",
        command=base_cmd,
        target=base_target,
        approver="operator-01",
        cwd=base_cwd,
        expires_utc="2026-12-31T23:59:59Z",
    )
    approval = {
        "approval_id": "appr-cwd",
        "command": base_cmd,
        "target": base_target,
        "cwd": base_cwd,
        "approver": "operator-01",
        "expires_utc": "2026-12-31T23:59:59Z",
        "token": tok,
    }

    # Different working directory rejected.
    env_cwd = evaluate_destructive_guard({
        "guard_id": "g-cwd",
        "fail_on_blocked": False,
        "evaluated_at_utc": "2026-12-24T18:00:00Z",
        "requests": [{"request_id": "r1", "command": base_cmd, "target": base_target, "cwd": "repo/other", "requester": "agent-01", "approval": approval}],
    })
    assert env_cwd["facets"]["destructive_guard"]["data"]["decisions"][0]["reason"] == "approval_cwd_mismatch"

    # Substring, superstring, whitespace variant, case variant all rejected (exact match rule).
    for variant in [
        "git push --force origin",
        "git push --force origin release-branch --tags",
        "git  push --force origin release-branch",
        "GIT push --force origin release-branch",
    ]:
        env_v = evaluate_destructive_guard({
            "guard_id": "g-var",
            "fail_on_blocked": False,
            "evaluated_at_utc": "2026-12-24T18:00:00Z",
            "requests": [{"request_id": "r1", "command": variant, "target": base_target, "cwd": base_cwd, "requester": "agent-01", "approval": approval}],
        })
        assert env_v["facets"]["destructive_guard"]["data"]["decisions"][0]["reason"] == "approval_command_mismatch", variant

    # Replayed token in same batch rejected on second request.
    env_rep = evaluate_destructive_guard({
        "guard_id": "g-replay-batch",
        "fail_on_blocked": False,
        "evaluated_at_utc": "2026-12-24T18:00:00Z",
        "requests": [
            {"request_id": "r1", "command": base_cmd, "target": base_target, "cwd": base_cwd, "requester": "agent-01", "approval": approval},
            {"request_id": "r2", "command": base_cmd, "target": base_target, "cwd": base_cwd, "requester": "agent-01", "approval": approval},
        ],
    })
    decs = env_rep["facets"]["destructive_guard"]["data"]["decisions"]
    assert decs[0]["decision"] == "approve"
    assert decs[1]["decision"] == "deny"
    assert decs[1]["reason"] == "approval_replayed_denied"

    # Pre-consumed token via used_approval_ids / used_tokens rejected.
    env_used = evaluate_destructive_guard({
        "guard_id": "g-replay-used",
        "fail_on_blocked": False,
        "evaluated_at_utc": "2026-12-24T18:00:00Z",
        "used_approval_ids": ["appr-cwd"],
        "requests": [{"request_id": "r1", "command": base_cmd, "target": base_target, "cwd": base_cwd, "requester": "agent-01", "approval": approval}],
    })
    assert env_used["facets"]["destructive_guard"]["data"]["decisions"][0]["reason"] == "approval_replayed_denied"


@pytest.mark.parametrize("bad_cmd", ["", "   ", 123, True, None, {}, ["rm", "-rf", "/"]])
def test_matrix_empty_non_string_and_list_commands_rejected(bad_cmd: object) -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_destructive_guard({"guard_id": "g-bad-cmd", "requests": [{"request_id": "r1", "command": bad_cmd, "target": "t"}]})
    assert exc.value.failure_kind == "malformed"


@pytest.mark.parametrize(
    ("command", "expected_reason"),
    [
        ('rm "unclosed', "unparseable_command_denied"),
        ("git commit -m 'oops", "unparseable_command_denied"),
        ("frobnicate -rf /data", "missing_approval"),
        ("mytool --force --recursive target", "missing_approval"),
        ("cleanup --purge", "missing_approval"),
        ("customctl --delete-all", "missing_approval"),
    ],
)
def test_matrix_unparseable_quoting_and_unknown_destructive_flags_fail_closed(command: str, expected_reason: str) -> None:
    cls = classify_command(command)
    assert cls["unparseable"] or cls["unknown_destructive_flags"] or cls["destructive"]
    env = evaluate_destructive_guard(
        {"guard_id": "g-unk", "fail_on_blocked": False, "requests": [{"request_id": "r1", "command": command, "target": "target"}]}
    )
    dec = env["facets"]["destructive_guard"]["data"]["decisions"][0]
    assert dec["decision"] == "deny"
    assert dec["allowed"] is False
    assert dec["reason"] == expected_reason


def test_matrix_empty_allowlist_denies_all_and_nonempty_allowlist_enforced() -> None:
    env_empty = evaluate_destructive_guard({
        "guard_id": "g-empty-allow",
        "fail_on_blocked": False,
        "allowlist": [],
        "requests": [{"request_id": "r1", "command": "ls -la", "target": "."}],
    })
    dec = env_empty["facets"]["destructive_guard"]["data"]["decisions"][0]
    assert dec["decision"] == "deny"
    assert dec["reason"] == "empty_allowlist_denies_all"

    env_nonempty = evaluate_destructive_guard({
        "guard_id": "g-nonempty-allow",
        "fail_on_blocked": False,
        "allowlist": ["git"],
        "requests": [
            {"request_id": "r1", "command": "git status", "target": "."},
            {"request_id": "r2", "command": "pytest -q tests/", "target": "tests/"},
        ],
    })
    decs = env_nonempty["facets"]["destructive_guard"]["data"]["decisions"]
    assert decs[0]["decision"] == "allow"
    assert decs[1]["decision"] == "deny"
    assert decs[1]["reason"] == "not_in_allowlist_denied"


def test_matrix_guard_unknown_keys_and_duplicate_json_keys_rejected(tmp_path: Path) -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_destructive_guard({"guard_id": "g-typo", "fail_on_bloked": False, "requests": [{"request_id": "r1", "command": "ls"}]})
    assert exc.value.failure_kind == "malformed"

    dup = tmp_path / "dup_guard.json"
    dup.write_text('{"guard_id": "g1", "guard_id": "g2", "requests": [{"request_id": "r1", "command": "ls"}]}\n', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc_dup:
        run_destructive_guard_manifest(dup)
    assert exc_dup.value.failure_kind == "conflict"


# --- Fix2 additional destructive families ---


@pytest.mark.parametrize(
    ("command", "expected_category"),
    [
        ("git push --mirror origin", "git_force_push"),
        ("git push origin --mirror", "git_force_push"),
        ("chmod -R 777 ./app", "system_destructive"),
        ("chmod --recursive 0777 /var/www", "system_destructive"),
        ("chmod -Rf 777 .", "system_destructive"),
        ("truncate -s 0 app.log", "file_truncation"),
        ("truncate -s0 app.log", "file_truncation"),
        ("truncate --size=0 app.log", "file_truncation"),
        ("truncate --size 0 app.log", "file_truncation"),
        ("> config.json", "file_truncation"),
        (">| config.json", "file_truncation"),
        (": > config.json", "file_truncation"),
        (":> config.json", "file_truncation"),
        ("echo -n > config.json", "file_truncation"),
        ("cat /dev/null > config.json", "file_truncation"),
        ("cp /dev/null config.json", "file_truncation"),
        ("1> config.json", "file_truncation"),
        ('> "my file.log"', "file_truncation"),
        ("terraform destroy", "infra_destructive"),
        ("terraform destroy -auto-approve", "infra_destructive"),
        ("terraform apply -destroy", "infra_destructive"),
        ("tofu destroy", "infra_destructive"),
        ("docker volume rm db_data", "infra_destructive"),
        ("docker volume remove db_data", "infra_destructive"),
        ("docker volume prune -f", "infra_destructive"),
        ("docker system prune -a", "infra_destructive"),
        ("kubectl delete deployment web", "infra_destructive"),
        ("kubectl -n prod delete pod api-0", "infra_destructive"),
        ("kubectl --context=prod delete ns staging", "infra_destructive"),
        ("terraformDestroy", "guarded_identifier_variant"),
        ("docker_volume_rm db_data", "guarded_identifier_variant"),
        ("kubectl-delete pod api-0", "guarded_identifier_variant"),
    ],
)
def test_fix2_additional_destructive_families_blocked(command: str, expected_category: str) -> None:
    cls = classify_command(command)
    assert cls["destructive"] is True, (command, cls)
    assert expected_category in cls["categories"], (command, cls)
    assert cls["executed"] is False
    env = evaluate_destructive_guard(
        {"guard_id": "g-fix2", "fail_on_blocked": False, "requests": [{"request_id": "r1", "command": command, "target": "t"}]}
    )
    dec = env["facets"]["destructive_guard"]["data"]["decisions"][0]
    assert dec["decision"] == "deny"
    assert dec["allowed"] is False


@pytest.mark.parametrize(
    "command",
    [
        "chmod 644 app.py",
        "echo hi >> app.log",
        "ls 2>/dev/null",
        "ls >/dev/null",
        "ls 2>&1",
        "terraform plan",
        "docker volume ls",
        "kubectl get pods -n prod",
    ],
)
def test_fix2_benign_lookalikes_still_allowed(command: str) -> None:
    cls = classify_command(command)
    assert cls["destructive"] is False, (command, cls)
    assert cls["obfuscated"] is False


# --- Fix3 invariant close: chmod arg-order & fd truncation forms ---


@pytest.mark.parametrize(
    ("command", "expected_category"),
    [
        ("chmod 777 -R ./app", "system_destructive"),
        ("chmod 777 ./app -R", "system_destructive"),
        ("chmod 0777 --recursive /var/www", "system_destructive"),
        ("chmod a+rwx -R ./app", "system_destructive"),
        ("chmod -R a+rwx ./app", "system_destructive"),
        ("chmod 777 -R /", "system_destructive"),
        ("chown root:root -R /", "system_destructive"),
        ("truncate -s $SIZE app.log", "file_truncation"),
        ("2> error.log", "file_truncation"),
        ("3> data.db", "file_truncation"),
        ("3>| data.db", "file_truncation"),
        ("&> out.log", "file_truncation"),
        ("&>| out.log", "file_truncation"),
        ("exec 3> data.db", "file_truncation"),
        ("exec 3<> data.db", "file_truncation"),
        (">config.json", "file_truncation"),
        ("3>", "file_truncation"),
    ],
)
def test_fix3_chmod_arg_order_and_fd_truncation_blocked(command: str, expected_category: str) -> None:
    cls = classify_command(command)
    assert cls["destructive"] is True, (command, cls)
    assert expected_category in cls["categories"], (command, cls)
    env = evaluate_destructive_guard(
        {"guard_id": "g-fix3", "fail_on_blocked": False, "requests": [{"request_id": "r1", "command": command, "target": "t"}]}
    )
    dec = env["facets"]["destructive_guard"]["data"]["decisions"][0]
    assert dec["decision"] == "deny"
    assert dec["allowed"] is False


@pytest.mark.parametrize(
    "command",
    [
        "ls &> /dev/null",
        "echo hi 1>> app.log",
        "echo hi 2>> err.log",
        "exec 3>&-",
    ],
)
def test_fix3_benign_fd_forms_allowed(command: str) -> None:
    cls = classify_command(command)
    assert cls["destructive"] is False, (command, cls)


def test_descope_residual_forms_declared_in_limitations_and_card() -> None:
    env = evaluate_destructive_guard(
        {"guard_id": "g-descope", "requests": [{"request_id": "r1", "command": "git status", "target": "."}]}
    )
    joined = "\n".join(env["limitations"])
    for token in ("aws", "az", "gcloud", "echo x>file", "chown -R", "terraform -chdir=", "docker rm -v", "prune"):
        assert token in joined, token

    card = (HARNESS_ROOT / "CARD.md").read_text(encoding="utf-8")
    for token in ("aws", "az", "gcloud", "echo x>file", "chown -R", "terraform -chdir=", "docker rm -v", "prune"):
        assert token in card, token




