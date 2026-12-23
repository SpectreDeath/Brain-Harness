"""Unit and adversarial tests for the stdlib-only `_tools/re_core` seam."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS_ROOT / "_tools"))

from re_core import BudgetExceededError, Budgets, TargetFailure, guarded  # noqa: E402
from re_core import directory_identity as di  # noqa: E402
from re_core import envelope as env  # noqa: E402
from re_core import html_brief as hb  # noqa: E402
from re_core import io_guard as io  # noqa: E402

# ---------------------------------------------------------------- io_guard: TargetFailure

EXPECTED_KINDS = {
    "selection": ("invalid_request", "invalid_input", "change_first"),
    "unrecognized": ("unsupported_target", "unsupported_target", "never"),
    "unsupported": ("unsupported_target", "unsupported_target", "never"),
    "malformed": ("unsupported_target", "unsupported_target", "never"),
    "truncated": ("unsupported_target", "unsupported_target", "never"),
    "integrity": ("target_integrity_mismatch", "integrity_mismatch", "never"),
    "conflict": ("input_conflict", "invalid_input", "change_first"),
    "changed": ("artifact_changed", "integrity_mismatch", "same_call"),
    "access": ("access_denied", "unavailable", "change_first"),
    "io": ("host_io_failed", "execution_failure", "never"),
}


@pytest.mark.parametrize("kind", sorted(EXPECTED_KINDS))
def test_target_failure_kind_maps_to_rea_code_category_retry(kind: str) -> None:
    code, category, retry_class = EXPECTED_KINDS[kind]
    failure = TargetFailure(kind, "because", operation="op", format="elf", offset=4, field="e_phoff")
    payload = failure.to_dict()
    assert (payload["code"], payload["category"], payload["retry_class"]) == (code, category, retry_class)
    assert "retry" not in payload
    assert payload["retryable"] is (retry_class == "same_call")
    assert payload["details"]["failure_kind"] == kind
    assert payload["details"]["format"] == "elf" and payload["details"]["offset"] == 4


def test_io_failure_is_retryable_only_when_transient() -> None:
    assert TargetFailure("io", "x", transient=True).retry_class == "same_call"
    assert TargetFailure("io", "x", transient=True).retryable is True
    assert TargetFailure("io", "x").retry_class == "never"


def test_unknown_failure_kind_is_rejected() -> None:
    with pytest.raises(ValueError):
        TargetFailure("nonsense", "x")


def test_target_failure_to_dict_sanitizes_machine_paths_and_omits_none() -> None:
    payload = TargetFailure("malformed", "bad", path=Path(os.path.abspath(os.sep)) / "very" / "deep" / "evil.bin").to_dict()
    assert payload["details"]["path"] == "evil.bin"
    assert "offset" not in payload["details"]
    assert io.find_machine_paths(json.dumps(payload)) == []


def test_truncated_failure_reports_available_and_required_bytes() -> None:
    with pytest.raises(TargetFailure) as excinfo:
        io.require_bytes(b"\x00" * 6, 4, 8, format="pe", field="optional_header")
    d = excinfo.value.to_dict()["details"]
    assert d["failure_kind"] == "truncated" and d["available_bytes"] == 2 and d["required_bytes"] == 8
    assert d["field"] == "optional_header" and d["offset"] == 4


def test_unpack_at_and_read_cstring_never_raise_raw_errors() -> None:
    assert io.unpack_at("<H", b"\x01\x02", 0, format="x") == (0x0201,)
    for bad in (lambda: io.unpack_at("<I", b"\x01", 0, format="x"), lambda: io.unpack_at("<I", b"\x01" * 8, -1, format="x")):
        with pytest.raises(TargetFailure):
            bad()
    assert io.read_cstring(b"abc\x00def", 0, format="x") == "abc"
    with pytest.raises(TargetFailure) as unterminated:
        io.read_cstring(b"abcdef", 0, format="x")
    assert unterminated.value.failure_kind == "malformed"
    with pytest.raises(TargetFailure) as outside:
        io.read_cstring(b"abc", 99, format="x")
    assert outside.value.failure_kind == "truncated"


# ---------------------------------------------------------------- io_guard: budgets & reads


def test_budget_exceeded_reports_parameter_effective_and_required() -> None:
    err = BudgetExceededError("max_bytes", 10, 99, operation="inspect")
    d = err.to_dict()
    assert d["code"] == "resource_constraint"
    assert "retry" not in d and d["retry_class"] == "change_first"
    assert d["details"]["limit"] == {
        "control_kind": "parameter",
        "parameter": "max_bytes", "effective_value": 10, "required_value": 99,
        "refusal": "limit", "control": "--max-bytes",
    }
    assert "99" in d["message"] and "--max-bytes" in d["message"]

    unknown_req = BudgetExceededError("max_members", 5, operation="oci-layout").to_dict()
    assert "required_value" not in unknown_req["details"]["limit"]


def test_budgets_require_only_raises_when_over_allowance() -> None:
    budgets = Budgets(max_members=5)
    budgets.require("max_members", 5)
    with pytest.raises(BudgetExceededError) as excinfo:
        budgets.require("max_members", 6)
    assert excinfo.value.required_value == 6 and excinfo.value.effective_value == 5


def test_bounded_read_bytes_success_and_budget_refusal(tmp_path: Path) -> None:
    target = tmp_path / "a.bin"
    target.write_bytes(b"x" * 100)
    assert io.bounded_read_bytes(target, 100) == b"x" * 100
    with pytest.raises(BudgetExceededError) as excinfo:
        io.bounded_read_bytes(target, 99)
    assert excinfo.value.required_value == 100 and excinfo.value.parameter == "max_bytes"


def test_bounded_read_bytes_selection_failures(tmp_path: Path) -> None:
    with pytest.raises(TargetFailure) as missing:
        io.bounded_read_bytes(tmp_path / "nope", 10)
    assert missing.value.failure_kind == "selection"
    with pytest.raises(TargetFailure) as directory:
        io.bounded_read_bytes(tmp_path, 10)
    assert directory.value.failure_kind == "selection"


def test_bounded_read_detects_file_changed_during_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "mut.bin"
    target.write_bytes(b"abcd")
    real = io._stat_target
    calls = {"n": 0}

    class FakeStat:
        def __init__(self, base: os.stat_result, size: int) -> None:
            self.st_mode, self.st_size, self.st_mtime_ns = base.st_mode, size, base.st_mtime_ns + 1

    def flaky(path: Path, operation: str):  # noqa: ANN202
        calls["n"] += 1
        base = real(path, operation)
        return base if calls["n"] == 1 else FakeStat(base, base.st_size)

    monkeypatch.setattr(io, "_stat_target", flaky)
    with pytest.raises(TargetFailure) as excinfo:
        io.bounded_read_bytes(target, 100)
    assert excinfo.value.failure_kind == "changed" and excinfo.value.retry_class == "same_call"
    assert excinfo.value.integrity_check == "read-coverage"


def test_sha256_file_matches_hashlib_and_honors_budget(tmp_path: Path) -> None:
    import hashlib

    target = tmp_path / "h.bin"
    target.write_bytes(b"hello" * 1000)
    assert io.sha256_file(target, 10_000) == hashlib.sha256(b"hello" * 1000).hexdigest()
    with pytest.raises(BudgetExceededError):
        io.sha256_file(target, 10)


def test_sanitize_path_and_machine_path_detection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    inside = tmp_path / "sub" / "f.wasm"
    inside.parent.mkdir()
    inside.write_bytes(b"x")
    assert io.sanitize_path(inside) == "sub/f.wasm"
    outside = tmp_path.parent / "outside_secret_name.bin"
    assert io.sanitize_path(outside) == "outside_secret_name.bin"
    assert io.sanitize_path("<evm_bytecode_hex>") == "<evm_bytecode_hex>"
    assert io.find_machine_paths(r"see C:\Users\bob\x and /home/alice/y and \\srv\share\z")
    assert io.find_machine_paths("fixtures/sample.wasm") == []


def test_guarded_emits_structured_json_error_and_exits_one(capsys: pytest.CaptureFixture[str]) -> None:
    @guarded
    def boom() -> None:
        raise TargetFailure("malformed", "bad header", format="elf")

    @guarded
    def over() -> None:
        raise BudgetExceededError("max_records", 1, 5)

    for fn, expect in ((boom, "unsupported_target"), (over, "resource_constraint")):
        with pytest.raises(SystemExit) as excinfo:
            fn()
        assert excinfo.value.code == 1
        assert json.loads(capsys.readouterr().err)["error"]["code"] == expect


# ---------------------------------------------------------------- envelope


def test_unavailable_facet_requires_reason() -> None:
    with pytest.raises(ValueError):
        env.FacetAvailability(False)
    with pytest.raises(ValueError):
        env.FacetAvailability(False, "   ")
    assert env.FacetAvailability(False, "provider missing").to_dict() == {"available": False, "reason": "provider missing"}


@pytest.mark.parametrize(
    ("status", "truncated", "omitted", "claimable"),
    [("complete", False, 0, True), ("complete", True, 0, False), ("complete", False, 1, False),
     ("partial", False, 0, False), ("unknown", False, 0, False)],
)
def test_absence_claimability_truth_table(status: str, truncated: bool, omitted: int, claimable: bool) -> None:
    assert env.CoverageDeclaration("root", status, truncated, omitted).absence_claimable is claimable


def test_classify_facet_never_claims_absence_without_complete_coverage() -> None:
    ok, cov_ok = env.FacetAvailability(True), env.CoverageDeclaration.complete()
    assert env.classify_facet(ok, cov_ok, 0) == "absent"
    assert env.classify_facet(ok, cov_ok, 3) == "available"
    assert env.classify_facet(ok, env.CoverageDeclaration.partial(2), 0) == "unknown"
    assert env.classify_facet(env.FacetAvailability(False, "r"), cov_ok, 0) == "unknown"


def test_make_facet_unavailable_is_unknown_with_no_data() -> None:
    facet = env.make_facet("cfg", [1], availability=env.FacetAvailability(False, "not exported"))
    assert facet["state"] == "unknown" and facet["data"] is None and facet["availability"]["reason"] == "not exported"
    assert facet["coverage"]["absence_claimable"] is False


def test_build_envelope_is_deterministic_rea_shaped_and_normalizes_to_dossier() -> None:
    def build() -> dict:
        artifact = env.make_artifact(str(HARNESS_ROOT / "fixtures" / "sample_minimal.wasm"), "ab" * 32, 36, "wasm", "WASM")
        facets = {
            "exports": env.make_facet("exports", [{"name": "add"}], coverage=env.CoverageDeclaration.complete("root")),
            "cfg": env.make_facet("cfg", None, availability=env.FacetAvailability(False, "skipped")),
        }
        sigs = [env.make_signature("wasm_export", "add", {"index": 0})]
        return env.build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="unit")

    first, second = build(), build()
    assert first == second and first["evidence_id"].startswith("ev:") and len(first["evidence_id"]) == 67
    assert first["artifact"]["path"] == "fixtures/sample_minimal.wasm" or ":" not in first["artifact"]["path"]
    assert env.is_dissection_envelope(first)
    dossier = env.normalize_to_dossier(first)
    assert dossier["facet_availability"]["cfg"] == {"available": False, "reason": "skipped"}
    assert dossier["facet_availability"]["strings_names"] == {"available": True}
    # An unobserved facet (unknown coverage) must downgrade the whole dossier so absence is never claimed.
    assert dossier["coverage"]["status"] == "partial"
    clean = build()
    clean["facets"].pop("cfg")
    assert env.normalize_to_dossier(clean)["coverage"]["status"] == "complete"


    # Omitted coverage defaults to unknown (never silently claims complete/absence_claimable)
    unscoped = env.make_facet("empty_unscoped", [], item_count=0)
    assert unscoped["coverage"]["status"] == "unknown"
    assert unscoped["coverage"]["absence_claimable"] is False
    assert unscoped["state"] == "unknown"


def test_normalize_to_dossier_passes_plain_dossiers_through_untouched() -> None:
    dossier = json.loads((HARNESS_ROOT / "fixtures" / "dossier_ghidra.json").read_text(encoding="utf-8"))
    assert env.normalize_to_dossier(dossier) is dossier


def test_parse_facet_map_is_lenient_but_always_explains_unavailability() -> None:
    parsed = env.parse_facet_map({
        "a": {"availability": {"available": False, "reason": None}},
        "b": {"available": False},
        "c": {"state": "unknown"},
        "d": {"state": "absent"},
        "e": True,
        "f": {},
    })
    for name in ("a", "b", "c", "f"):
        assert parsed[name].available is False and parsed[name].reason
    assert parsed["d"].available is True and parsed["e"].available is True


def test_extract_facet_availability_reads_stage_one_dissection_envelope() -> None:
    payload = json.loads((HARNESS_ROOT / "stages" / "01_research" / "output" / "rea_inspect.json").read_text(encoding="utf-8"))
    assert set(env.extract_facet_availability(payload)) == {"wasm_sections", "wasm_exports"}
    assert env.extract_facet_availability("not a dict") == {}


# ---------------------------------------------------------------- directory identity


def _write_tree(root: Path) -> None:
    (root / "a").mkdir(parents=True)
    (root / "a" / "one.txt").write_bytes(b"1")
    (root / "empty").mkdir()
    (root / "two.bin").write_bytes(b"\x00\x01")


def test_empty_directory_matches_published_rea_vector(tmp_path: Path) -> None:
    assert di.digest_records([]) == di.EMPTY_ROOT_SHA256
    ident = di.compute_directory_identity(tmp_path)
    assert ident.status == "complete" and ident.sha256 == di.EMPTY_ROOT_SHA256 and ident.member_count == 0


def test_identity_is_location_mtime_and_creation_order_independent(tmp_path: Path) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    _write_tree(one)
    (two / "a").mkdir(parents=True)
    (two / "two.bin").write_bytes(b"\x00\x01")
    (two / "empty").mkdir()
    (two / "a" / "one.txt").write_bytes(b"1")
    os.utime(two / "two.bin", (1, 1))
    assert di.compute_directory_identity(one).sha256 == di.compute_directory_identity(two).sha256


def test_identity_changes_on_content_name_kind_or_empty_subdir(tmp_path: Path) -> None:
    base = tmp_path / "base"
    _write_tree(base)
    baseline = di.compute_directory_identity(base).sha256
    for mutate in (
        lambda r: (r / "two.bin").write_bytes(b"\x00\x02"),
        lambda r: (r / "two.bin").rename(r / "three.bin"),
        lambda r: (r / "empty").rmdir(),
        lambda r: (r / "newdir").mkdir(),
    ):
        clone = tmp_path / f"clone{id(mutate)}"
        shutil.copytree(base, clone)
        mutate(clone)
        assert di.compute_directory_identity(clone).sha256 != baseline


def test_symlink_records_target_bytes_and_is_never_followed(tmp_path: Path) -> None:
    link = di.DirectoryRecord(b"l", di.KIND_SYMLINK, target=b"../outside")
    other = di.DirectoryRecord(b"l", di.KIND_SYMLINK, target=b"../elsewhere")
    assert di.digest_records([link]) != di.digest_records([other])
    assert di.encode_records([link]).endswith((10).to_bytes(8, "big") + b"../outside")

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"v1")
    tree = tmp_path / "tree"
    tree.mkdir()
    try:
        os.symlink(outside, tree / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        return  # privilege-less host: the pure record-level assertions above already cover encoding
    before = di.compute_directory_identity(tree)
    (outside / "secret.txt").write_bytes(b"v2-changed")
    after = di.compute_directory_identity(tree)
    assert before.sha256 == after.sha256 and before.member_count == 1


def test_partial_walk_has_no_digest_and_unknown_subject(tmp_path: Path) -> None:
    for i in range(5):
        (tmp_path / f"f{i}").write_bytes(b"x")
    ident = di.compute_directory_identity(tmp_path, max_members=2)
    assert ident.status == "partial" and ident.sha256 is None
    assert ident.root_digest["status"] == "partial" and ident.root_digest["limitations"]
    assert ident.subject == {"kind": "unknown", "reason": "not-observed"}
    byte_capped = di.compute_directory_identity(tmp_path, max_file_bytes=0)
    assert byte_capped.status == "partial" and byte_capped.sha256 is None


def test_directory_identity_rejects_files_as_selection_failure(tmp_path: Path) -> None:
    f = tmp_path / "f"
    f.write_bytes(b"x")
    with pytest.raises(TargetFailure) as excinfo:
        di.compute_directory_identity(f)
    assert excinfo.value.failure_kind == "selection"


# ---------------------------------------------------------------- html brief

XSS = "<script>alert(1)</script>\"]-->evil[\""


def test_html_brief_escapes_every_dynamic_value() -> None:
    page = hb.render_page(
        XSS, sections=[
            hb.meta_grid([(XSS, XSS)]), hb.bar_chart({XSS: 2}), hb.heat_grid({XSS: 1}),
            hb.table([XSS], [[XSS]], code_columns=frozenset({0})), hb.mermaid_block(f'flowchart LR\n A["{hb.mermaid_label(XSS)}"]'),
        ], mermaid=True,
    )
    assert "<script>alert(1)</script>" not in page
    assert page.count("<script") == 2  # only the two trusted mermaid loader scripts
    assert "#0d1117" in page and "mermaid" in page


def test_mermaid_label_neutralizes_quote_and_bracket_breakouts() -> None:
    label = hb.mermaid_label('x"] --> evil["y\n(z)')
    assert not any(ch in label for ch in '"[]()\n')
    assert len(hb.mermaid_label("a" * 500)) == 80
