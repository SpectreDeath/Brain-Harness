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
    NEGATIVE_CONTROL_SCHEMA,
    TargetFailure,
    canonical_json,
    compute_claim_bundle_seal,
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

NOW_UTC = "2026-12-25T15:30:00Z"
CAPTURE_UTC = "2026-12-25T15:00:00Z"


def _make_claim_nc(
    claim_id: str,
    target_sha: str,
    *,
    ctrl_id: str | None = None,
    ctrl_observed_outcome: str = "fail",
    ctrl_observed_fc: str | None = "unit_assertion_failure",
    neg_input: dict | None = None,
    neg_output: str | None = None,
) -> dict:
    cid_ctrl = ctrl_id or f"ctrl-{claim_id}"
    pos_in = {"case": claim_id, "variant": "valid"}
    neg_in = neg_input or {"case": claim_id, "variant": "invalid"}
    pos_out = f"PASS:{claim_id}"
    n_out = neg_output or f"FAIL:{claim_id}:unit_assertion_failure"
    bundle: dict = {
        "schema": NEGATIVE_CONTROL_SCHEMA,
        "claim_id": claim_id,
        "subject_label": f"Subject-{claim_id}",
        "assertion": f"Checker fails on invalid variant for {claim_id}",
        "checker": {"checker_id": "chk-packet-unit", "checker_version": "1.0.0", "updated_at_utc": "2026-12-25T14:00:00Z"},
        "target_binding": {"target_id": f"target-{claim_id}", "target_sha256": target_sha, "target_kind": "file"},
        "positive": {
            "case_id": f"{claim_id}-pos",
            "input_data": pos_in,
            "input_sha256": sha256_hex(canonical_json(pos_in)),
            "expected_outcome": "pass",
            "observed_outcome": "pass",
            "output": pos_out,
            "output_sha256": sha256_hex(pos_out.encode("utf-8")),
            "captured_at_utc": CAPTURE_UTC,
            "provenance": {"source_id": "Source-Packet-Test", "source_kind": "offline_capture", "trust_class": "trusted_declared"},
        },
        "negative_controls": [
            {
                "control_id": cid_ctrl,
                "claim_id": claim_id,
                "subject_label": f"Subject-{claim_id}",
                "target_sha256": target_sha,
                "checker_id": "chk-packet-unit",
                "checker_version": "1.0.0",
                "mutation_dimension": "input_validity",
                "mutation_kind": "declared_mutation",
                "input_data": neg_in,
                "input_sha256": sha256_hex(canonical_json(neg_in)),
                "expected_outcome": "fail",
                "declared_failure_class": "unit_assertion_failure",
                "observed_outcome": ctrl_observed_outcome,
                "observed_failure_class": ctrl_observed_fc,
                "output": n_out,
                "output_sha256": sha256_hex(n_out.encode("utf-8")),
                "captured_at_utc": CAPTURE_UTC,
                "provenance": {"source_id": "Source-Packet-Test", "source_kind": "offline_capture", "trust_class": "trusted_declared"},
            }
        ],
    }
    bundle["bundle_seal"] = compute_claim_bundle_seal(bundle)
    return bundle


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
    include_negative_control: bool = True,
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
    alpha_sha = sha256_hex(alpha.read_bytes())
    claims: list[dict] = [
        {
            "claim_id": "claim-alpha",
            "text": "Alpha behavior verified by unit test",
            "asserted": claim_asserted,
            "files": ["alpha.py"],
            "tests": ["test-unit"],
            "receipts": ["receipt.json"],
            **({"negative_control": _make_claim_nc("claim-alpha", alpha_sha)} if include_negative_control else {}),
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
                **({"negative_control": _make_claim_nc("claim-perf", alpha_sha)} if include_negative_control else {}),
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
                "sha256": alpha_sha,
                "before_sha256": None,
            }
        ],
        "tests": tests,
        "claims": claims,
    }
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=tmp_path, now_utc=NOW_UTC)
    return spec, tmp_path


def test_verified_complete_packet_and_kg_export(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path, test_outcome="passed", declared_status="complete")
    env = evaluate_change_packet(spec, base_dir=root, source_label="pkt.json", now_utc=NOW_UTC)
    data = env["facets"]["change_packet"]["data"]
    assert data["schema"] == CHANGE_PACKET_SCHEMA
    assert data["status"] == "verified"
    assert data["complete"] is True
    assert data["seal_verified"] is True
    assert data["absence_claimable"] is True
    assert data["negative_control_absence_claimable"] is False
    assert data["missing_negative_control_claims"] == []
    assert data["data_only"] is True
    assert data["executable"] is False
    assert env["facets"]["change_packet"]["coverage"]["status"] == "complete"

    bundle = pack_gov_bundle([env], case_id="pkt-001")
    assert inspect_gov_bundle(bundle, verify=True)["case_id"] == "pkt-001"
    kg = export_knowledge_graph_triples(bundle)
    preds = {t["predicate"] for t in kg["triples"]}
    assert {
        "has_change_packet",
        "has_packet_seal",
        "has_file_change",
        "has_test",
        "has_claim",
        "test_bound_to_receipt",
        "has_negative_control_verdict",
        "has_missing_negative_control_count",
    } <= preds


def test_fixture_packet_honestly_incomplete() -> None:
    report = run_change_packet_manifest(FIXTURES_DIR / "change_packet_manifest.json", now_utc=NOW_UTC)
    assert report["schema"] == CHANGE_PACKET_REPORT_SCHEMA
    assert report["status"] == "incomplete"
    assert report["complete"] is False
    assert report["seal_verified"] is True
    assert report["unverified_claims"] == ["claim-behavior", "claim-performance"]
    assert report["missing_negative_control_claims"] == ["claim-behavior", "claim-performance"]
    assert report["absence_claimable"] is False
    assert report["coverage"]["status"] == "partial"
    assert report["kg_triples_count"] > 0
    lim_text = "\n".join(report["limitations"])
    assert "Missing negative control" in lim_text
    assert "claim-behavior" in lim_text
    assert "claim-performance" in lim_text


def test_packet_without_negative_control_reads_partial_and_upgraded_reads_complete(tmp_path: Path) -> None:
    # Regression test (Item 2): packet without negative control reads partial/incomplete with limitation named
    spec_no_nc, root_no_nc = _build_workspace(tmp_path / "no_nc", include_negative_control=False)
    env_no_nc = evaluate_change_packet(spec_no_nc, base_dir=root_no_nc, now_utc=NOW_UTC)
    d_no_nc = env_no_nc["facets"]["change_packet"]["data"]
    assert d_no_nc["status"] == "incomplete"
    assert d_no_nc["complete"] is False
    assert d_no_nc["missing_negative_control_claims"] == ["claim-alpha"]
    assert env_no_nc["facets"]["change_packet"]["coverage"]["status"] == "partial"
    assert "claim-alpha" in "\n".join(env_no_nc["limitations"])
    assert "Missing negative control" in "\n".join(env_no_nc["limitations"])

    # Existing packet upgraded with passing negative control reads complete
    spec_ok, root_ok = _build_workspace(tmp_path / "with_nc", include_negative_control=True)
    env_ok = evaluate_change_packet(spec_ok, base_dir=root_ok, now_utc=NOW_UTC)
    assert env_ok["facets"]["change_packet"]["data"]["status"] == "verified"
    assert env_ok["facets"]["change_packet"]["data"]["complete"] is True
    assert env_ok["facets"]["change_packet"]["coverage"]["status"] == "complete"

    # Passing negative control (always-pass checker) blocks packet & KG preserves "blocked" verbatim
    spec_blk, root_blk = _build_workspace(tmp_path / "blk_nc", include_negative_control=True)
    alpha_sha = spec_blk["files"][0]["sha256"]
    spec_blk["claims"][0]["negative_control"] = _make_claim_nc(
        "claim-alpha", alpha_sha, ctrl_observed_outcome="pass", ctrl_observed_fc=None
    )
    spec_blk["packet_seal"] = compute_packet_seal(spec_blk, base_dir=root_blk, now_utc=NOW_UTC)
    env_blk = evaluate_change_packet(spec_blk, base_dir=root_blk, now_utc=NOW_UTC)
    assert env_blk["facets"]["change_packet"]["data"]["status"] == "blocked"
    assert env_blk["facets"]["change_packet"]["data"]["complete"] is False
    assert env_blk["facets"]["change_packet"]["data"]["blocked_claims"] == ["claim-alpha"]
    kg_blk = export_knowledge_graph_triples(pack_gov_bundle([env_blk], case_id="pkt-blk"))
    status_objs = {t["object"] for t in kg_blk["triples"] if t["predicate"] in ("has_packet_status", "has_claim_status", "has_negative_control_verdict")}
    assert status_objs == {"blocked"}

    # Control reused across two claims in the same packet -> NOT complete
    spec_reuse, root_reuse = _build_workspace(tmp_path / "reuse_nc", second_test_outcome="passed", include_negative_control=True)
    a_sha = spec_reuse["files"][0]["sha256"]
    spec_reuse["claims"][1]["negative_control"] = _make_claim_nc("claim-perf", a_sha, ctrl_id="ctrl-shared-pkt")
    spec_reuse["claims"][0]["negative_control"] = _make_claim_nc("claim-alpha", a_sha, ctrl_id="ctrl-shared-pkt")
    spec_reuse["packet_seal"] = compute_packet_seal(spec_reuse, base_dir=root_reuse, now_utc=NOW_UTC)
    d_reuse = evaluate_change_packet(spec_reuse, base_dir=root_reuse, now_utc=NOW_UTC)["facets"]["change_packet"]["data"]
    assert d_reuse["complete"] is False
    assert d_reuse["verified_claim_count"] == 0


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
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=root, now_utc=NOW_UTC)
    env = evaluate_change_packet(spec, base_dir=root, now_utc=NOW_UTC)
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


# --- Addendum negative-test matrix (2026-12-24) ---


def test_matrix_missing_vs_empty_fields(tmp_path: Path) -> None:
    # Missing tests or empty tests[] is NEVER "tests passed" or complete/absence-claimable.
    for idx, mutate in enumerate([
        lambda s: s.pop("tests", None),
        lambda s: s.__setitem__("tests", []),
    ]):
        spec, root = _build_workspace(tmp_path / f"empty_tests_{idx}")
        mutate(spec)
        spec["claims"][0]["tests"] = []
        spec["packet_seal"] = compute_packet_seal(spec, base_dir=root)
        env = evaluate_change_packet(spec, base_dir=root)
        data = env["facets"]["change_packet"]["data"]
        assert data["complete"] is False
        assert data["absence_claimable"] is False
        assert data["status"] == "incomplete"

    # Missing diff_file -> never complete / absence_claimable=false.
    spec_nodiff, root_nodiff = _build_workspace(tmp_path / "nodiff")
    spec_nodiff.pop("diff_file", None)
    spec_nodiff.pop("diff_sha256", None)
    spec_nodiff["packet_seal"] = compute_packet_seal(spec_nodiff, base_dir=root_nodiff)
    data_nd = evaluate_change_packet(spec_nodiff, base_dir=root_nodiff)["facets"]["change_packet"]["data"]
    assert data_nd["complete"] is False
    assert data_nd["absence_claimable"] is False

    # Missing / empty receipts -> test cannot bind -> never complete.
    spec_norec, root_norec = _build_workspace(tmp_path / "norec")
    spec_norec["receipt_files"] = []
    spec_norec["receipts"] = {}
    spec_norec["tests"][0].pop("receipt_ref", None)
    spec_norec["tests"][0].pop("step_id", None)
    spec_norec["tests"][0].pop("test_digest", None)
    spec_norec["packet_seal"] = compute_packet_seal(spec_norec, base_dir=root_norec)
    data_nr = evaluate_change_packet(spec_norec, base_dir=root_norec)["facets"]["change_packet"]["data"]
    assert data_nr["complete"] is False
    assert data_nr["absence_claimable"] is False

    # Explicit empty / wrong-type required containers and strings rejected.
    bad_mutations = [
        lambda s: s.__setitem__("diff_file", ""),
        lambda s: s.__setitem__("files_root", ""),
        lambda s: s.__setitem__("files", []),
        lambda s: s.pop("files", None),
        lambda s: s.__setitem__("files", {}),
        lambda s: s.__setitem__("tests", {}),
        lambda s: s.__setitem__("claims", []),
        lambda s: s.pop("claims", None),
        lambda s: s.__setitem__("receipt_files", None),
        lambda s: s.__setitem__("receipts", None),
        lambda s: s["tests"][0].__setitem__("receipt_ref", ""),
    ]
    for idx, mut in enumerate(bad_mutations):
        sp, rt = _build_workspace(tmp_path / f"bad_empty_{idx}")
        mut(sp)
        with pytest.raises(TargetFailure):
            evaluate_change_packet(sp, base_dir=rt)


@pytest.mark.parametrize("bad_count", [True, False, 1.0, 1.5, float("nan"), float("inf"), float("-inf"), -1, "1", None])
def test_matrix_bad_numeric_counts_rejected(tmp_path: Path, bad_count: object) -> None:
    spec, root = _build_workspace(tmp_path)
    spec["test_count"] = bad_count
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.failure_kind == "malformed"


@pytest.mark.parametrize("bad_bool", ["true", "false", 0, 1, None])
def test_matrix_bad_boolean_flags_rejected(tmp_path: Path, bad_bool: object) -> None:
    spec, root = _build_workspace(tmp_path)
    spec["fail_on_overclaim"] = bad_bool
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.failure_kind == "malformed"

    spec2, root2 = _build_workspace(tmp_path / "passed_flag")
    spec2["tests"][0]["passed"] = bad_bool
    with pytest.raises(TargetFailure) as exc2:
        evaluate_change_packet(spec2, base_dir=root2)
    assert exc2.value.failure_kind == "malformed"

    spec3, root3 = _build_workspace(tmp_path / "complete_flag")
    spec3["complete"] = bad_bool
    with pytest.raises(TargetFailure) as exc3:
        evaluate_change_packet(spec3, base_dir=root3)
    assert exc3.value.failure_kind == "malformed"


def test_matrix_passed_and_complete_flag_contradictions_rejected(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path, test_outcome="failed")
    spec["tests"][0]["passed"] = True
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.integrity_check == "test_passed_flag_mismatch"

    spec2, root2 = _build_workspace(tmp_path / "overclaim_bool", second_test_outcome="not_run")
    spec2["complete"] = True
    with pytest.raises(TargetFailure) as exc2:
        evaluate_change_packet(spec2, base_dir=root2)
    assert exc2.value.integrity_check == "overclaim"


def test_matrix_internal_inconsistency_even_when_resealed(tmp_path: Path) -> None:
    # File declared in packet but absent from diff -> never complete, overclaim rejected.
    spec, root = _build_workspace(tmp_path / "extra_file")
    extra = root / "files" / "extra.py"
    extra.write_text("# extra\n", encoding="utf-8")
    spec["files"].append({"path": "extra.py", "change": "added", "sha256": sha256_hex(extra.read_bytes()), "before_sha256": None})
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=root, now_utc=NOW_UTC)
    data = evaluate_change_packet(spec, base_dir=root, now_utc=NOW_UTC)["facets"]["change_packet"]["data"]
    assert data["complete"] is False
    assert data["files_not_in_diff"] == ["extra.py"]

    # Test count mismatch rejected even if seal recomputed.
    spec2, root2 = _build_workspace(tmp_path / "count_mismatch")
    spec2["test_count"] = 2
    with pytest.raises(TargetFailure) as exc2:
        evaluate_change_packet(spec2, base_dir=root2)
    assert exc2.value.integrity_check == "count_mismatch"

    # Step named without receipt reference rejected.
    spec3, root3 = _build_workspace(tmp_path / "step_no_rec")
    spec3["tests"][0].pop("receipt_ref", None)
    with pytest.raises(TargetFailure) as exc3:
        evaluate_change_packet(spec3, base_dir=root3)
    assert exc3.value.integrity_check == "step_without_receipt"

    # Receipt cited outside packet -> unverified -> never complete.
    spec4, root4 = _build_workspace(tmp_path / "ext_rec")
    spec4["claims"][0]["receipts"].append("compb:" + "1" * 64)
    spec4["packet_seal"] = compute_packet_seal(spec4, base_dir=root4)
    d4 = evaluate_change_packet(spec4, base_dir=root4)["facets"]["change_packet"]["data"]
    assert d4["complete"] is False
    assert d4["unverified_claims"] == ["claim-alpha"]

    # Duplicate file paths (exact and case-collision) with different digests rejected.
    for idx, dup_path in enumerate(["alpha.py", "ALPHA.py"]):
        sp, rt = _build_workspace(tmp_path / f"dup_{idx}")
        sp["files"].append({"path": dup_path, "change": "modified", "sha256": "a" * 64, "before_sha256": None})
        with pytest.raises(TargetFailure) as exc_d:
            evaluate_change_packet(sp, base_dir=rt)
        assert exc_d.value.failure_kind == "conflict"


@pytest.mark.parametrize("bad_digest", ["", "garbage", "abcd", "sha256:" + "a" * 64, "z" * 64])
def test_matrix_bad_digests_rejected(tmp_path: Path, bad_digest: str) -> None:
    spec, root = _build_workspace(tmp_path)
    spec["diff_sha256"] = bad_digest
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.failure_kind == "malformed"

    spec2, root2 = _build_workspace(tmp_path / "bad_seal")
    spec2["packet_seal"] = bad_digest
    with pytest.raises(TargetFailure) as exc2:
        evaluate_change_packet(spec2, base_dir=root2)
    assert exc2.value.failure_kind == "malformed"


@pytest.mark.parametrize("bad_date", ["", "2026-02-30T00:00:00Z", "2026-13-01T00:00:00Z", "2026-01-01T25:00:00Z", "not-a-date", 20261224])
def test_matrix_invalid_calendar_dates_rejected(tmp_path: Path, bad_date: object) -> None:
    spec, root = _build_workspace(tmp_path)
    spec["sealed_at_utc"] = bad_date
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.failure_kind == "malformed"


def test_matrix_unknown_keys_non_objects_and_duplicate_json_keys_rejected(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    for idx, mut in enumerate([
        lambda s: s.__setitem__("pakcet_seal", "x"),
        lambda s: s["files"][0].__setitem__("sha257", "0" * 64),
        lambda s: s["tests"][0].__setitem__("outcm", "passed"),
        lambda s: s["claims"][0].__setitem__("extra_typo", True),
        lambda s: s.__setitem__("files", ["not-an-object"]),
        lambda s: s.__setitem__("tests", ["not-an-object"]),
        lambda s: s.__setitem__("claims", ["not-an-object"]),
    ]):
        sp, rt = _build_workspace(tmp_path / f"unknown_{idx}")
        mut(sp)
        with pytest.raises(TargetFailure) as exc:
            evaluate_change_packet(sp, base_dir=rt)
        assert exc.value.failure_kind == "malformed"

    with pytest.raises(TargetFailure):
        evaluate_change_packet(["not-a-dict"], base_dir=root)  # type: ignore[arg-type]

    dup_json = tmp_path / "dup_keys.json"
    dup_json.write_text('{"packet_id": "a", "packet_id": "b"}\n', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc_dup:
        run_change_packet_manifest(dup_json)
    assert exc_dup.value.failure_kind == "conflict"


@pytest.mark.parametrize("bad_path", ["/etc/passwd", "C:/tmp/alpha.py", "C:\\tmp\\alpha.py", "../alpha.py", "./alpha.py", "dir//alpha.py"])  # hygiene: allow-synthetic-path
def test_matrix_bad_paths_rejected(tmp_path: Path, bad_path: str) -> None:
    spec, root = _build_workspace(tmp_path)
    spec["files"][0]["path"] = bad_path
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.failure_kind == "access"


# --- Fix2 diff-header parsing negative & positive tests ---


@pytest.mark.parametrize(
    ("extra_diff", "expected_undeclared"),
    [
        ("--- /dev/null\n+++ b/sneaky_new.py\n@@ -0,0 +1 @@\n+x\n", "sneaky_new.py"),
        ("--- a/sneaky_old.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n", "sneaky_old.py"),
        ("--- a/bare_hdr.py\n+++ b/bare_hdr.py\n@@ -1 +1 @@\n+x\n", "bare_hdr.py"),
        ("--- bare_stripped.py\n+++ bare_stripped.py\n@@ -1 +1 @@\n+x\n", "bare_stripped.py"),
        ("--- a/ts_file.py\t2026-12-24 00:00:00 +0000\n+++ b/ts_file.py\t2026-12-24 00:01:00 +0000\n", "ts_file.py"),
        ('diff --git "a/dir/my file.py" "b/dir/my file.py"\n+x\n', "dir/my file.py"),
        ('--- /dev/null\n+++ "b/dir/quoted new.py"\n@@ -0,0 +1 @@\n+x\n', "dir/quoted new.py"),
        ('diff --git "a/dir/a\\"b.py" "b/dir/a\\"b.py"\n+x\n', 'dir/a"b.py'),
    ],
)
def test_fix2_undeclared_file_in_any_diff_header_form_rejected(
    tmp_path: Path,
    extra_diff: str,
    expected_undeclared: str,
) -> None:
    spec, root = _build_workspace(tmp_path)
    diff_path = root / "change.diff"
    diff_path.write_text(diff_path.read_text(encoding="utf-8") + extra_diff, encoding="utf-8")
    spec["diff_sha256"] = sha256_hex(diff_path.read_bytes())
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.integrity_check == "diff_undeclared_files"
    assert expected_undeclared in str(exc.value)


def test_fix2_declared_quoted_space_creation_diff_accepted(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    sub = root / "files" / "dir"
    sub.mkdir(parents=True, exist_ok=True)
    spaced = sub / "my file.py"
    spaced.write_text("# spaced\n", encoding="utf-8", newline="\n")
    diff_path = root / "change.diff"
    diff_path.write_text(
        diff_path.read_text(encoding="utf-8")
        + '--- /dev/null\n+++ "b/dir/my file.py"\n@@ -0,0 +1 @@\n+# spaced\n',
        encoding="utf-8",
        newline="\n",
    )
    spec["diff_sha256"] = sha256_hex(diff_path.read_bytes())
    spec["files"].append(
        {"path": "dir/my file.py", "change": "added", "sha256": sha256_hex(spaced.read_bytes()), "before_sha256": None}
    )
    spec["claims"][0]["files"].append("dir/my file.py")
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=root, now_utc=NOW_UTC)
    data = evaluate_change_packet(spec, base_dir=root, now_utc=NOW_UTC)["facets"]["change_packet"]["data"]
    assert data["complete"] is True
    assert data["status"] == "verified"
    assert "dir/my file.py" in data["diff"]["touched"]


# --- Fix3 unparseable diff header-like lines never skipped ---


@pytest.mark.parametrize(
    "bad_diff",
    [
        'diff --git "a/unclosed b/foo.py\n',
        "diff --git onlyone\n",
        "diff --git a/my file.py b/my file.py\n",
        "diff -u a/foo.py b/foo.py\n",
        '+++ "b/unclosed.py\n',
        "+++   \n",
        "---   \n",
        '--- a/foo.py\n+++ "b/foo.py" trailing\n',
        "rename from \n",
        "copy to \n",
    ],
)
def test_fix3_unparseable_diff_header_like_line_rejected(tmp_path: Path, bad_diff: str) -> None:
    spec, root = _build_workspace(tmp_path)
    diff_path = root / "change.diff"
    diff_path.write_text(diff_path.read_text(encoding="utf-8") + bad_diff, encoding="utf-8")
    spec["diff_sha256"] = sha256_hex(diff_path.read_bytes())
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.integrity_check == "diff_header_unparseable"


def test_fix3_rename_to_undeclared_file_rejected(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    diff_path = root / "change.diff"
    diff_path.write_text(
        diff_path.read_text(encoding="utf-8") + "rename from alpha.py\nrename to hidden_target.py\n",
        encoding="utf-8",
    )
    spec["diff_sha256"] = sha256_hex(diff_path.read_bytes())
    with pytest.raises(TargetFailure) as exc:
        evaluate_change_packet(spec, base_dir=root)
    assert exc.value.integrity_check == "diff_undeclared_files"
    assert "hidden_target.py" in str(exc.value)


def test_descope_diff_forms_declared_in_limitations_and_card(tmp_path: Path) -> None:
    spec, root = _build_workspace(tmp_path)
    env = evaluate_change_packet(spec, base_dir=root)
    joined = "\n".join(env["limitations"])
    for token in ("git unified diff", "Binary files", "diff --cc", "Index:", "never claimed complete"):
        assert token in joined, token

    card = (HARNESS_ROOT / "CARD.md").read_text(encoding="utf-8")
    for token in ("git unified diff", "Binary files", "diff --cc", "Index:", "never claimed complete"):
        assert token in card, token


# ── Decepticon #6: capability-contract wiring on change packets ─────────────


def _sample_cap_contract(cap_id: str = "cap-pkt-1") -> dict[str, object]:
    from gov_core import CAPABILITY_CONTRACT_SCHEMA, compile_capability_contract

    return compile_capability_contract({
        "schema": CAPABILITY_CONTRACT_SCHEMA,
        "contract_id": f"cc-{cap_id}",
        "capability_id": cap_id,
        "contract_version": "1.0.0",
        "label": "Subject-Pkt-1",
        "issued_at_utc": "2026-12-26T10:00:00Z",
        "permitted_tools": ["read_file"],
        "permitted_services": ["fs.read"],
        "permitted_environment": {
            "read_only": True,
            "network": {"loopback_only": True, "allow_remote_tls": False, "allowed_hosts": []},
            "filesystem_roots": ["workspace/pkt"],
        },
        "declared_effects": {"needs": {"services": ["fs.read"]}, "fails": {"errors": ["io"]}},
        "evidence_required": {"captures_required": True, "receipts_required": True, "negative_control_required": True},
        "verification_method": "hybrid_deterministic_and_eval",
        "eval_surface": {
            "held_out_set_id": "hs-pkt-1",
            "held_out_set_sha256": sha256_hex("hs-pkt-1"),
            "min_cases": 1,
            "pass_threshold": 0.5,
        },
        "cost_bounds": {"max_steps": 10, "max_tokens": 5000, "max_cap_pct": 10, "max_duration_seconds": 60},
    })


def _sample_cap_run(contract: dict[str, object], **overrides: object) -> dict[str, object]:
    run: dict[str, object] = {
        "run_id": "run-pkt-1",
        "capability_id": contract["capability_id"],
        "contract_hash": contract["contract_hash"],
        "contract_seal": contract["contract_seal"],
        "tools_used": ["read_file"],
        "services_used": ["fs.read"],
        "effects_observed": {"services": ["fs.read"], "errors": []},
        "environment_observed": {
            "wrote_files": False,
            "network_hosts": [],
            "remote_tls_used": False,
            "filesystem_paths": ["workspace/pkt/in.json"],
        },
        "cost_observed": {"steps": 2, "tokens": 400, "cap_pct": 2, "duration_seconds": 5},
        "evidence": {
            "captures_present": True,
            "capture_hashes": [sha256_hex("pkt-cap")],
            "receipts_present": True,
            "receipt_ids": ["rec-pkt-1"],
            "negative_control_present": True,
            "negative_control_status": "verified",
        },
    }
    run.update(overrides)
    return run


@pytest.mark.parametrize(
    "missing_section",
    [
        "environment_observed",
        "effects_observed",
        "cost_observed",
        "contract_hash",
        "contract_seal",
        "run_id",
        "capability_id",
    ],
)
def test_change_packet_capability_run_missing_section_incomplete(tmp_path: Path, missing_section: str) -> None:
    contract = _sample_cap_contract()
    spec, root = _build_workspace(tmp_path / f"miss-{missing_section}")
    spec["declared_status"] = "incomplete"
    spec["claims"][0]["asserted"] = None
    spec["capability_contracts"] = {"cap-pkt-1": contract}
    spec["claims"][0]["capability_id"] = "cap-pkt-1"
    run = _sample_cap_run(contract)
    run.pop(missing_section)
    spec["claims"][0]["capability_run"] = run
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=root, now_utc=NOW_UTC)
    data = evaluate_change_packet(spec, base_dir=root, now_utc=NOW_UTC)["facets"]["change_packet"]["data"]
    assert data["complete"] is False
    assert data["absence_claimable"] is False
    assert data["claims"][0]["capability_contract_verdict"] == "incomplete"


def test_change_packet_capability_contract_wiring_matrix(tmp_path: Path) -> None:
    contract = _sample_cap_contract()

    # 1. Compliant capability claim stays verified, absence_claimable=False.
    spec, root = _build_workspace(tmp_path / "ok")
    spec["capability_contracts"] = {"cap-pkt-1": contract}
    spec["claims"][0]["capability_id"] = "cap-pkt-1"
    spec["claims"][0]["capability_run"] = _sample_cap_run(contract)
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=root, now_utc=NOW_UTC)
    data = evaluate_change_packet(spec, base_dir=root, now_utc=NOW_UTC)["facets"]["change_packet"]["data"]
    assert data["status"] == "verified"
    assert data["complete"] is True
    assert data["absence_claimable"] is False
    assert data["capability_contract_absence_claimable"] is False
    assert data["claims"][0]["capability_contract_verdict"] == "compliant"

    # 2. Missing contract => unknown, packet cannot read complete.
    spec_u, root_u = _build_workspace(tmp_path / "unknown")
    spec_u["declared_status"] = "incomplete"
    spec_u["claims"][0]["asserted"] = None
    spec_u["claims"][0]["capability_id"] = "cap-uncontracted"
    spec_u["packet_seal"] = compute_packet_seal(spec_u, base_dir=root_u, now_utc=NOW_UTC)
    du = evaluate_change_packet(spec_u, base_dir=root_u, now_utc=NOW_UTC)["facets"]["change_packet"]["data"]
    assert du["complete"] is False
    assert du["absence_claimable"] is False
    assert du["contract_unknown_claims"] == ["claim-alpha"]
    assert du["claims"][0]["capability_contract_verdict"] == "unknown"

    # 3. Tool violation => blocked, never complete.
    spec_v, root_v = _build_workspace(tmp_path / "violation")
    spec_v["declared_status"] = "incomplete"
    spec_v["claims"][0]["asserted"] = None
    spec_v["capability_contracts"] = {"cap-pkt-1": contract}
    spec_v["claims"][0]["capability_id"] = "cap-pkt-1"
    spec_v["claims"][0]["capability_run"] = _sample_cap_run(contract, tools_used=["writeFile"])
    spec_v["packet_seal"] = compute_packet_seal(spec_v, base_dir=root_v, now_utc=NOW_UTC)
    dv = evaluate_change_packet(spec_v, base_dir=root_v, now_utc=NOW_UTC)["facets"]["change_packet"]["data"]
    assert dv["status"] == "blocked"
    assert dv["complete"] is False
    assert dv["contract_violation_claims"] == ["claim-alpha"]

    # 4. Incomplete contract evidence => unverified, never complete.
    spec_i, root_i = _build_workspace(tmp_path / "incomplete")
    spec_i["declared_status"] = "incomplete"
    spec_i["claims"][0]["asserted"] = None
    spec_i["capability_contracts"] = {"cap-pkt-1": contract}
    spec_i["claims"][0]["capability_id"] = "cap-pkt-1"
    spec_i["claims"][0]["capability_run"] = _sample_cap_run(contract, evidence=None)
    spec_i["packet_seal"] = compute_packet_seal(spec_i, base_dir=root_i, now_utc=NOW_UTC)
    di = evaluate_change_packet(spec_i, base_dir=root_i, now_utc=NOW_UTC)["facets"]["change_packet"]["data"]
    assert di["complete"] is False
    assert di["contract_incomplete_claims"] == ["claim-alpha"]

    # 5. Surface-local widening override keys blocked fail-closed.
    for bad_key in ("allow_violations", "skip_contract", "contract_override"):
        spec_bad, root_bad = _build_workspace(tmp_path / f"bad_{bad_key}")
        spec_bad["claims"][0][bad_key] = True
        with pytest.raises(TargetFailure) as exc:
            evaluate_change_packet(spec_bad, base_dir=root_bad, now_utc=NOW_UTC)
        assert exc.value.failure_kind == "malformed"




