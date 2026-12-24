"""Tests for pure-stdlib gov_core.change_packet evidence-carrying change packets & negative guards."""

from __future__ import annotations

import copy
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
    CHANGE_PACKET_REPORT_SCHEMA,
    CHANGE_PACKET_SCHEMA,
    TargetFailure,
    canonical_json,
    compute_packet_seal,
    compute_test_digest,
    evaluate_change_packet,
    export_knowledge_graph_triples,
    inspect_gov_bundle,
    pack_gov_bundle,
    receipt_canonical_digest,
    run_change_packet_manifest,
    sha256_hex,
)


def _sealed_compose_receipt(steps: list[dict], *, recipe_id: str = "generic-recipe") -> dict:
    core = {
        "schema": "compose_core.receipt/1",
        "recipe_id": recipe_id,
        "step_count": len(steps),
        "steps": steps,
    }
    return {**core, "receipt_id": "compb:" + sha256_hex(canonical_json(core))}


def _build_workspace(
    tmp_path: Path,
    *,
    test_outcome: str = "passed",
    declared_status: str | None = None,
    claim_asserted: str | None = None,
    fail_on_overclaim: bool = True,
    second_test_outcome: str | None = None,
) -> tuple[dict, Path]:
    files_dir = tmp_path / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    alpha = files_dir / "alpha.py"
    alpha.write_text("print('alpha')\n", encoding="utf-8", newline="\n")
    diff_text = (
        "diff --git a/alpha.py b/alpha.py\n"
        "index 1111111..2222222 100644\n"
        "--- a/alpha.py\n"
        "+++ b/alpha.py\n"
        "@@ -1 +1 @@\n"
        "-print('old')\n"
        "+print('alpha')\n"
    )
    diff_file = tmp_path / "change.diff"
    diff_file.write_text(diff_text, encoding="utf-8", newline="\n")

    receipt = _sealed_compose_receipt(
        [{"step_id": "step-unit", "harness": "harness-alpha", "args": ["test"]}]
    )
    receipt_file = tmp_path / "receipt.json"
    receipt_file.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    rec_digest = receipt_canonical_digest(receipt)
    rid = receipt["receipt_id"]

    tests: list[dict] = [
        {
            "test_id": "test-unit",
            "label": "Unit test check",
            "outcome": test_outcome,
            "receipt_ref": "receipt.json",
            "step_id": "step-unit",
            "test_digest": compute_test_digest(
                test_id="test-unit",
                outcome=test_outcome,
                receipt_id=rid,
                receipt_digest=rec_digest,
                step_id="step-unit",
            ),
        }
    ]
    claims: list[dict] = [
        {
            "claim_id": "claim-alpha",
            "text": "Alpha behavior verified by unit test",
            "asserted": claim_asserted,
            "files": ["alpha.py"],
            "tests": ["test-unit"],
            "receipts": ["receipt.json"],
        }
    ]
    if second_test_outcome is not None:
        tests.append({"test_id": "test-perf", "label": "Performance check", "outcome": second_test_outcome})
        claims.append(
            {
                "claim_id": "claim-perf",
                "text": "Performance unaffected",
                "files": [],
                "tests": ["test-perf"],
                "receipts": [],
            }
        )

    spec: dict = {
        "packet_id": "pkt-001",
        "label": "Generic test change packet",
        "declared_status": declared_status,
        "fail_on_overclaim": fail_on_overclaim,
        "require_packet_seal": True,
        "files_root": "files",
        "diff_file": "change.diff",
        "diff_sha256": sha256_hex(diff_file.read_bytes()),
        "receipt_files": ["receipt.json"],
        "files": [
            {
                "path": "alpha.py",
                "change": "modified",
                "sha256": sha256_hex(alpha.read_bytes()),
                "before_sha256": None,
            }
        ],
        "tests": tests,
        "claims": claims,
    }
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=tmp_path)
    return spec, tmp_path


def test_verified_complete_packet_and_kg_export(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path, test_outcome="passed", declared_status="complete")
    env = evaluate_change_packet(spec, base_dir=root, source_label="pkt.json")
    data = env["facets"]["change_packet"]["data"]
    assert data["schema"] == CHANGE_PACKET_SCHEMA
    assert data["status"] == "verified"
    assert data["complete"] is True
    assert data["seal_verified"] is True
    assert data["absence_claimable"] is True
    assert data["data_only"] is True
    assert data["executable"] is False
    assert env["facets"]["change_packet"]["coverage"]["status"] == "complete"

    bundle = pack_gov_bundle([env], case_id="pkt-001")
    assert inspect_gov_bundle(bundle, verify=True)["case_id"] == "pkt-001"
    kg = export_knowledge_graph_triples(bundle)
    preds = {t["predicate"] for t in kg["triples"]}
    assert {"has_change_packet", "has_packet_seal", "has_file_change", "has_test", "has_claim", "test_bound_to_receipt"} <= preds


def test_fixture_packet_honestly_incomplete() -> None:
    report = run_change_packet_manifest(FIXTURES_DIR / "change_packet_manifest.json")
    assert report["schema"] == CHANGE_PACKET_REPORT_SCHEMA
    assert report["status"] == "incomplete"
    assert report["complete"] is False
    assert report["seal_verified"] is True
    assert report["unverified_claims"] == ["claim-performance"]
    assert report["absence_claimable"] is False
    assert report["coverage"]["status"] == "partial"
    assert report["kg_triples_count"] > 0


def test_unverified_claim_never_complete_and_overclaim_fails_closed(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path, test_outcome="passed", second_test_outcome="not_run", fail_on_overclaim=True)
    env = evaluate_change_packet(spec, base_dir=root)
    data = env["facets"]["change_packet"]["data"]
    assert data["status"] == "incomplete"
    assert data["complete"] is False
    assert data["absence_claimable"] is False
    assert data["unverified_claims"] == ["claim-perf"]

    overclaim_spec, overclaim_root = _build_workspace(
        tmp_path / "overclaim",
        test_outcome="passed",
        second_test_outcome="not_run",
        declared_status="complete",
        fail_on_overclaim=True,
    )
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(overclaim_spec, base_dir=overclaim_root)
    assert exc.value.integrity_check == "overclaim"


def test_failed_test_marks_packet_contradicted(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path, test_outcome="failed", fail_on_overclaim=True)
    env = evaluate_change_packet(spec, base_dir=root)
    data = env["facets"]["change_packet"]["data"]
    assert data["status"] == "contradicted"
    assert data["complete"] is False
    assert data["contradicted_claims"] == ["claim-alpha"]
    assert data["failed_tests"] == ["test-unit"]


def test_forged_packet_seal_rejected(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    tampered = copy.deepcopy(spec)
    tampered["claims"][0]["text"] = "Edited claim after sealing"
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(tampered, base_dir=root)
    assert exc.value.integrity_check == "packet_seal"


def test_missing_packet_seal_rejected(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    unsealed = copy.deepcopy(spec)
    unsealed.pop("packet_seal", None)
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(unsealed, base_dir=root)
    assert exc.value.integrity_check == "packet_seal_missing"


def test_tampered_file_and_diff_and_undeclared_diff_rejected(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    (root / "files" / "alpha.py").write_text("print('tampered')\n", encoding="utf-8")
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.integrity_check == "file_sha256"

    spec2, root2 = _build_workspace(tmp_path / "diff_tamper")
    (root2 / "change.diff").write_text("diff --git a/alpha.py b/alpha.py\n+evil\n", encoding="utf-8")
    with pytest.raises(TargetFailure) as exc2:
        evaluate_change_packet(spec2, base_dir=root2)
    assert exc2.value.integrity_check == "diff_sha256"

    spec3, root3 = _build_workspace(tmp_path / "diff_undeclared")
    new_diff = (root3 / "change.diff").read_text(encoding="utf-8") + "diff --git a/secret.py b/secret.py\n+sneaky\n"
    (root3 / "change.diff").write_text(new_diff, encoding="utf-8")
    spec3["diff_sha256"] = sha256_hex((root3 / "change.diff").read_bytes())
    with pytest.raises(TargetFailure) as exc3:
        evaluate_change_packet(spec3, base_dir=root3)
    assert exc3.value.integrity_check == "diff_undeclared_files"


def test_forged_test_digest_and_missing_step_rejected(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    forged = copy.deepcopy(spec)
    forged["tests"][0]["test_digest"] = "0" * 64
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(forged, base_dir=root)
    assert exc.value.integrity_check == "test_digest"

    missing_step = copy.deepcopy(spec)
    missing_step["tests"][0]["step_id"] = "step-does-not-exist"
    with pytest.raises(TargetFailure) as exc2:
        evaluate_change_packet(missing_step, base_dir=root)
    assert exc2.value.integrity_check == "test_step_not_in_receipt"


def test_path_traversal_and_non_finite_json_rejected(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    bad = copy.deepcopy(spec)
    bad["files"][0]["path"] = "../escape.py"
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(bad, base_dir=root)
    assert exc.value.failure_kind == "access"

    bad_json = tmp_path / "nan_packet.json"
    bad_json.write_text('{"packet_id": "p1", "x": NaN}\n', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc2:
        run_change_packet_manifest(bad_json)
    assert exc2.value.failure_kind == "malformed"


def test_inert_label_sanitization_and_redaction(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    spec["label"] = "Packet C:\\Users\\alice\\note.txt eval('x') <script>alert(1)</script>"  # hygiene: allow-synthetic-path
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=root)
    env = evaluate_change_packet(spec, base_dir=root)
    data = env["facets"]["change_packet"]["data"]
    assert "alice" not in data["label"]
    assert "<path>" in data["label"]
    assert data["flagged_inert_patterns"]


def test_cli_change_packet_valid_and_forged(tmp_path: Path) -> None:
    ok = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "change-packet", str(FIXTURES_DIR / "change_packet_manifest.json"), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["status"] == "incomplete"

    spec, root = _build_workspace(tmp_path)
    spec["packet_seal"] = "pktb:" + "f" * 64
    forged_path = root / "forged.json"
    forged_path.write_text(json.dumps(spec), encoding="utf-8")
    bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "change-packet", str(forged_path), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode == 2
    assert json.loads(bad.stderr)["integrity_check"] == "packet_seal"
