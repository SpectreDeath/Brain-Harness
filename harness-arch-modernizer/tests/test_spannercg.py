"""Unit, CDC-lite incremental, query API, coverage-honesty, and negative tests for ``arch_core.spannercg``."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_SCRIPT = HARNESS_ROOT / ".agents" / "skills" / "architecture-deepening-workflow" / "scripts" / "arch_cli.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from arch_core import (  # noqa: E402
    SPANNERCG_QUERY_SCHEMA,
    SPANNERCG_SCHEMA,
    SPANNERCG_STATE_SCHEMA,
    SpannercgBudgets,
    TargetFailure,
    export_knowledge_graph_triples,
    index_code_graph,
    inspect_arch_bundle,
    load_code_graph_state,
    pack_arch_bundle,
    query_code_graph,
    query_symbol,
    query_what_imports,
    query_who_calls,
    run_spannercg_pipeline,
)


def _write_py(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_symbols_imports_calls_and_relative_imports(tmp_path: Path) -> None:
    root = tmp_path / "pkg_root"
    _write_py(root / "pkg_a" / "__init__.py", "")
    _write_py(
        root / "pkg_a" / "base_node.py",
        "BASE_LIMIT = 42\n"
        "\n"
        "class NodeBase:\n"
        "    def helper(self, x: int) -> int:\n"
        "        return x + BASE_LIMIT\n"
        "\n"
        "    def run(self, x: int) -> int:\n"
        "        return self.helper(x)\n",
    )
    _write_py(
        root / "pkg_a" / "worker_node.py",
        "from .base_node import NodeBase\n"
        "\n"
        "async def run_async(val: int) -> int:\n"
        "    node = NodeBase()\n"
        "    return node.run(val)\n",
    )

    env = index_code_graph(root, root_label="pkg_root")
    cg = env["facets"]["spannercg"]["data"]
    assert cg["schema"] == SPANNERCG_SCHEMA
    assert cg["execution_performed"] is False
    assert cg["network_access"] is False
    assert cg["parsed_file_count"] == 3
    assert cg["unparsed_file_count"] == 0
    assert cg["absence_claimable"] is False

    sym_qnames = {s["qname"] for s in cg["symbols"]}
    assert "pkg_a.base_node.BASE_LIMIT" in sym_qnames
    assert "pkg_a.base_node.NodeBase" in sym_qnames
    assert "pkg_a.base_node.NodeBase.helper" in sym_qnames
    assert "pkg_a.worker_node.run_async" in sym_qnames

    # Relative import resolved cleanly
    imp_res = query_what_imports(env, "pkg_a.base_node")
    assert imp_res["schema"] == SPANNERCG_QUERY_SCHEMA
    assert imp_res["answer_state"] == "found"
    assert imp_res["absence_claimable"] is False
    assert imp_res["importers"][0]["to_target"] == "pkg_a.base_node.NodeBase"
    assert imp_res["importers"][0]["resolved_internal"] is True

    # Self method call resolved cleanly
    call_res = query_who_calls(env, "helper")
    assert call_res["answer_state"] == "found"
    assert call_res["callers"][0]["callee"] == "pkg_a.base_node.NodeBase.helper"
    assert call_res["callers"][0]["resolution"] == "self_method"

    # Symbol lookup returns definition and callers
    sym_res = query_symbol(env, "NodeBase")
    assert sym_res["answer_state"] == "found"
    assert len(sym_res["definitions"]) == 1
    assert any(c["caller"] == "pkg_a.worker_node.run_async" for c in sym_res["callers"])

    # Missing symbol query reports unknown, never claims absence
    missing_res = query_who_calls(env, "nonexistent_target")
    assert missing_res["match_count"] == 0
    assert missing_res["answer_state"] == "unknown"
    assert missing_res["absence_claimable"] is False


def test_cdc_lite_incremental_reindex_add_modify_remove_reuse(tmp_path: Path) -> None:
    root = tmp_path / "cdc_root"
    state_file = tmp_path / "state.json"
    _write_py(root / "mod_a.py", "def alpha():\n    return 1\n")
    _write_py(root / "mod_b.py", "import mod_a\ndef beta():\n    return mod_a.alpha()\n")

    first = index_code_graph(root, state_path=state_file, root_label="cdc_root")
    c1 = first["facets"]["spannercg"]["data"]["cdc"]
    assert c1["added_count"] == 2
    assert c1["reused_count"] == 0
    assert c1["reparsed_count"] == 2
    state_doc = load_code_graph_state(state_file)
    assert state_doc["schema"] == SPANNERCG_STATE_SCHEMA

    # Re-index unchanged: all reused, zero reparsed
    second = index_code_graph(root, state_path=state_file, root_label="cdc_root")
    c2 = second["facets"]["spannercg"]["data"]["cdc"]
    assert c2["unchanged"] is True
    assert c2["reused_count"] == 2
    assert c2["reparsed_count"] == 0
    assert c2["tree_sha256"] == c1["tree_sha256"]

    # Modify mod_b, add mod_c, remove mod_a
    _write_py(root / "mod_b.py", "def beta():\n    return 99\n")
    _write_py(root / "mod_c.py", "import mod_b\ndef gamma():\n    return mod_b.beta()\n")
    (root / "mod_a.py").unlink()

    third = index_code_graph(root, state_path=state_file, root_label="cdc_root")
    c3 = third["facets"]["spannercg"]["data"]["cdc"]
    assert c3["unchanged"] is False
    assert c3["added_files"] == ["mod_c.py"]
    assert c3["modified_files"] == ["mod_b.py"]
    assert c3["removed_files"] == ["mod_a.py"]
    assert c3["reused_count"] == 0
    assert c3["reparsed_count"] == 2

    # Removed module no longer present
    assert "mod_a" not in third["facets"]["spannercg"]["data"]["modules"]
    assert query_what_imports(third, "mod_a")["match_count"] == 0
    assert query_what_imports(third, "mod_a")["absence_claimable"] is False


def test_data_parsed_never_executed(tmp_path: Path) -> None:
    root = tmp_path / "canary_root"
    canary = tmp_path / "EXECUTED_CANARY.txt"
    _write_py(
        root / "side_effect.py",
        f"import pathlib\n"
        f"pathlib.Path({str(canary)!r}).write_text('boom', encoding='utf-8')\n"
        f"raise RuntimeError('should never execute')\n",
    )

    env = index_code_graph(root, root_label="canary_root")
    cg = env["facets"]["spannercg"]["data"]
    assert not canary.exists()
    assert cg["execution_performed"] is False
    assert cg["parsed_file_count"] == 1
    assert cg["unparsed_file_count"] == 0


def test_negative_syntax_error_coverage_honesty(tmp_path: Path) -> None:
    root = tmp_path / "syn_root"
    _write_py(root / "valid_node.py", "def ok_fn():\n    return 1\n")
    _write_py(root / "broken_node.py", "def broken_fn(:\n    pass\n")

    env = index_code_graph(root, root_label="syn_root")
    facet = env["facets"]["spannercg"]
    cg = facet["data"]

    assert facet["coverage"]["status"] == "partial"
    assert facet["coverage"]["absence_claimable"] is False
    assert cg["parsed_file_count"] == 1
    assert cg["unparsed_file_count"] == 1
    assert cg["absence_claimable"] is False
    assert "unparsed_files_present" in cg["absence_reasons"]
    assert cg["unparsed_files"][0]["path"] == "broken_node.py"
    assert cg["unparsed_files"][0]["state"] == "unknown"
    assert cg["unparsed_files"][0]["reason"] == "syntax_error"

    q = query_who_calls(env, "missing_symbol")
    assert q["answer_state"] == "unknown"
    assert q["absence_claimable"] is False
    assert q["unparsed_file_count"] == 1


def test_negative_symlink_escape_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = tmp_path / "outside_secret.py"
    _write_py(outside, "SECRET_TOKEN = 'do-not-read'\n")
    root = tmp_path / "declared_root"
    _write_py(root / "safe_mod.py", "def safe_fn():\n    return 1\n")
    link = root / "escape_link.py"

    symlink_created = False
    try:
        os.symlink(outside, link)
        symlink_created = True
    except OSError:
        # Windows without Developer Mode/admin cannot create OS symlinks; simulate link check deterministically.
        _write_py(link, "# placeholder\n")
        orig_islink = os.path.islink
        orig_realpath = os.path.realpath

        target_abs = os.path.normcase(os.path.abspath(link))

        def _fake_islink(p: os.PathLike[str] | str) -> bool:
            if os.path.normcase(os.path.abspath(p)) == target_abs:
                return True
            return orig_islink(p)

        def _fake_realpath(p: os.PathLike[str] | str, *, strict: bool = False) -> str:
            if os.path.normcase(os.path.abspath(p)) == target_abs:
                return str(outside.resolve())
            return orig_realpath(p, strict=strict)

        monkeypatch.setattr(os.path, "islink", _fake_islink)
        monkeypatch.setattr(os.path, "realpath", _fake_realpath)

    with pytest.raises(TargetFailure) as exc:
        index_code_graph(root, root_label="declared_root")
    assert exc.value.failure_kind == "access"
    assert "path_escape" in exc.value.reason
    assert "do-not-read" not in exc.value.reason
    if symlink_created:
        assert os.path.islink(link)


def test_negative_oversized_file_marked_unknown(tmp_path: Path) -> None:
    root = tmp_path / "size_root"
    _write_py(root / "small_mod.py", "def small_fn():\n    return 1\n")
    _write_py(root / "huge_mod.py", "x = 1\n" * 200)

    budgets = SpannercgBudgets(max_bytes=128)
    env = index_code_graph(root, budgets=budgets, root_label="size_root")
    facet = env["facets"]["spannercg"]
    cg = facet["data"]

    assert facet["coverage"]["status"] == "partial"
    assert cg["parsed_file_count"] == 1
    assert cg["unparsed_file_count"] == 1
    assert cg["absence_claimable"] is False
    up = cg["unparsed_files"][0]
    assert up["path"] == "huge_mod.py"
    assert up["state"] == "unknown"
    assert up["reason"] == "oversized"


def test_dynamic_calls_and_all_unparsed_honesty(tmp_path: Path) -> None:
    dyn_root = tmp_path / "dyn_root"
    _write_py(
        dyn_root / "dyn_mod.py",
        "def dispatch(obj, name):\n    return getattr(obj, name)()\n",
    )
    dyn_env = index_code_graph(dyn_root)
    assert dyn_env["facets"]["spannercg"]["coverage"]["status"] == "partial"
    assert dyn_env["facets"]["spannercg"]["data"]["dynamic_call_count"] >= 1
    assert "dynamic_calls_present" in dyn_env["facets"]["spannercg"]["data"]["absence_reasons"]

    bad_only = tmp_path / "bad_only"
    _write_py(bad_only / "only_bad.py", "def oops(:\n")
    bad_env = index_code_graph(bad_only)
    assert bad_env["facets"]["spannercg"]["coverage"]["status"] == "unknown"
    assert bad_env["facets"]["spannercg"]["data"]["absence_claimable"] is False


def test_budgets_state_manifest_and_bundle_integrity(tmp_path: Path) -> None:
    with pytest.raises(TargetFailure):
        SpannercgBudgets(max_files=True)  # type: ignore[arg-type]
    with pytest.raises(TargetFailure):
        SpannercgBudgets(max_bytes=0)

    bad_state = tmp_path / "bad_state.json"
    bad_state.write_text('{"schema": "wrong/1", "files": {}}', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc_state:
        load_code_graph_state(bad_state)
    assert exc_state.value.failure_kind == "malformed"

    # Manifest root_dir escape refused
    esc_manifest = tmp_path / "esc_manifest.json"
    esc_manifest.write_text(
        json.dumps({"case_id": "ESC-1", "root_dir": "../outside"}),
        encoding="utf-8",
    )
    with pytest.raises(TargetFailure) as exc_esc:
        run_spannercg_pipeline(esc_manifest)
    assert exc_esc.value.failure_kind == "access"

    # Bundle tamper detection + KG triple export
    env = index_code_graph(HARNESS_ROOT / "fixtures" / "spannercg_root", root_label="spannercg_root")
    bundle = pack_arch_bundle([env], case_id="CG-TEST-1")
    assert inspect_arch_bundle(bundle, verify=True)["envelope_count"] == 1
    triples = export_knowledge_graph_triples(bundle)
    preds = {t["predicate"] for t in triples["triples"]}
    assert "spannercg_index" in preds
    assert "spannercg_defines_symbol" in preds
    assert "spannercg_imports" in preds
    assert "spannercg_calls" in preds
    assert "spannercg_absence_claimable" in preds

    bundle["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_arch_bundle(bundle, verify=True)

    # Empty query rejected
    with pytest.raises(TargetFailure):
        query_code_graph(env)


def test_spannercg_cli_commands_and_pipeline(tmp_path: Path) -> None:
    state_file = tmp_path / "cg_state.json"
    idx_out = tmp_path / "cg_index.json"
    root = HARNESS_ROOT / "fixtures" / "spannercg_root"

    p_idx = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "codegraph-index", str(root), "--state-file", str(state_file), "-o", str(idx_out)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_idx.returncode == 0, p_idx.stderr
    assert state_file.is_file()
    assert idx_out.is_file()

    p_q = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "codegraph-query", str(idx_out), "--callers", "compute_value", "--imports", "module_alpha"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_q.returncode == 0, p_q.stderr
    q_doc = json.loads(p_q.stdout)
    assert q_doc["results"]["who_calls"]["match_count"] == 2
    assert q_doc["results"]["what_imports"]["match_count"] == 2
    assert q_doc["absence_claimable"] is False

    p_pipe = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "codegraph-pipeline", str(HARNESS_ROOT / "fixtures" / "spannercg_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_pipe.returncode == 0, p_pipe.stderr
    rep = json.loads(p_pipe.stdout)
    assert rep["case_id"] == "SPANNERCG-DEMO-001"
    assert rep["spannercg_summary"]["execution_performed"] is False


def test_negative_forged_cdc_state_record_rejected_and_reparsed(tmp_path: Path) -> None:
    root = tmp_path / "seal_root"
    state_file = tmp_path / "sealed_state.json"
    _write_py(root / "mod_a.py", "def real_fn():\n    return 1\n")

    first = index_code_graph(root, state_path=state_file, root_label="seal_root")
    assert first["facets"]["spannercg"]["data"]["cdc"]["added_count"] == 1
    state_doc = load_code_graph_state(state_file)
    assert isinstance(state_doc["files"]["mod_a.py"].get("record_seal"), str)

    # Forge an injected symbol inside cached state while leaving content sha256 untouched.
    forged_doc = json.loads(state_file.read_text(encoding="utf-8"))
    forged_doc["files"]["mod_a.py"]["symbols"].append(
        {
            "qname": "mod_a.forged_symbol",
            "name": "forged_symbol",
            "kind": "function",
            "module": "mod_a",
            "file": "mod_a.py",
            "lineno": 999,
            "end_lineno": 999,
            "is_public": True,
            "params": [],
            "decorators": [],
        }
    )
    state_file.write_text(json.dumps(forged_doc), encoding="utf-8")

    # Direct state loader fails closed on integrity mismatch.
    with pytest.raises(TargetFailure) as exc_int:
        load_code_graph_state(state_file)
    assert exc_int.value.failure_kind == "integrity"
    assert exc_int.value.integrity_check == "record_seal"

    # Incremental index rejects the forged record, reparses from disk, and re-seals state.
    repaired = index_code_graph(root, state_path=state_file, root_label="seal_root")
    cg = repaired["facets"]["spannercg"]["data"]
    sym_qnames = {s["qname"] for s in cg["symbols"]}
    assert "mod_a.real_fn" in sym_qnames
    assert "mod_a.forged_symbol" not in sym_qnames
    assert cg["cdc"]["reused_count"] == 0
    assert cg["cdc"]["reparsed_count"] == 1
    assert cg["cdc"]["seal_invalidated_files"] == ["mod_a.py"]
    assert "cdc_seal_mismatch:mod_a.py" in cg["warnings"]
    assert load_code_graph_state(state_file)["files"]["mod_a.py"]["record_seal"]

    # Stripping record_seal entirely is also rejected and reparsed.
    unsealed_doc = json.loads(state_file.read_text(encoding="utf-8"))
    unsealed_doc["files"]["mod_a.py"].pop("record_seal", None)
    unsealed_doc["files"]["mod_a.py"]["symbols"].append({"qname": "mod_a.unsealed_ghost", "name": "unsealed_ghost", "kind": "function", "module": "mod_a", "file": "mod_a.py", "lineno": 1, "end_lineno": 1, "is_public": True})
    with pytest.raises(TargetFailure) as exc_missing:
        state_file.write_text(json.dumps(unsealed_doc), encoding="utf-8")
        load_code_graph_state(state_file)
    assert exc_missing.value.failure_kind == "integrity"

    via_dict = index_code_graph(root, previous_state=unsealed_doc, root_label="seal_root")
    dict_syms = {s["qname"] for s in via_dict["facets"]["spannercg"]["data"]["symbols"]}
    assert "mod_a.unsealed_ghost" not in dict_syms
    assert via_dict["facets"]["spannercg"]["data"]["cdc"]["seal_invalidated_files"] == ["mod_a.py"]


def test_empty_root_absence_claimable_false(tmp_path: Path) -> None:
    empty_root = tmp_path / "empty_root"
    empty_root.mkdir()

    env = index_code_graph(empty_root, root_label="empty_root")
    facet = env["facets"]["spannercg"]
    cg = facet["data"]

    assert cg["parsed_file_count"] == 0
    assert cg["unparsed_file_count"] == 0
    assert facet["state"] == "unknown"
    assert facet["coverage"]["status"] == "unknown"
    assert facet["coverage"]["absence_claimable"] is False
    assert cg["absence_claimable"] is False
    assert "empty_root_no_python_files" in cg["absence_reasons"]

    q_env = query_who_calls(env, "any_symbol")
    assert q_env["coverage_status"] == "unknown"
    assert q_env["answer_state"] == "unknown"
    assert q_env["absence_claimable"] is False

    q_raw = query_who_calls(cg, "any_symbol")
    assert q_raw["coverage_status"] == "unknown"
    assert q_raw["answer_state"] == "unknown"
    assert q_raw["absence_claimable"] is False


def test_negative_absence_claimable_false_across_all_surfaces(tmp_path: Path) -> None:
    # 1. Fully-parsed clean root: coverage is complete, but facet/data/query/KG all report absence_claimable=False.
    clean_root = tmp_path / "clean_root"
    _write_py(clean_root / "alpha.py", "def compute(x: int) -> int:\n    return x + 1\n")
    clean_env = index_code_graph(clean_root, root_label="clean_root")
    clean_facet = clean_env["facets"]["spannercg"]
    assert clean_facet["coverage"]["status"] == "complete"
    assert clean_facet["coverage"]["omitted_count"] == 0
    assert clean_facet["coverage"]["absence_claimable"] is False
    assert clean_facet["state"] == "available"
    assert clean_facet["data"]["absence_claimable"] is False
    q_clean = query_who_calls(clean_env, "missing_symbol")
    assert q_clean["absence_claimable"] is False
    assert q_clean["answer_state"] == "unknown"
    clean_bundle = pack_arch_bundle([clean_env], case_id="CLEAN-ABSENCE-1")
    clean_triples = export_knowledge_graph_triples(clean_bundle)["triples"]
    abs_triples = [t for t in clean_triples if t["predicate"] == "spannercg_absence_claimable"]
    assert abs_triples and all(t["object"] == "false" for t in abs_triples)

    # 2. Partial / truncated root (max_files=1 over 2 files): facet/data/query all report absence_claimable=False.
    part_root = tmp_path / "part_root"
    _write_py(part_root / "a.py", "def fa() -> int:\n    return 1\n")
    _write_py(part_root / "b.py", "def fb() -> int:\n    return 2\n")
    part_env = index_code_graph(part_root, budgets=SpannercgBudgets(max_files=1), root_label="part_root")
    part_facet = part_env["facets"]["spannercg"]
    assert part_facet["coverage"]["status"] == "partial"
    assert part_facet["coverage"]["truncated"] is True
    assert part_facet["coverage"]["omitted_count"] == 1
    assert part_facet["coverage"]["absence_claimable"] is False
    assert part_facet["data"]["absence_claimable"] is False
    assert query_who_calls(part_env, "fb")["absence_claimable"] is False

    # 3. Empty root: facet/data/query all remain absence_claimable=False.
    empty_root = tmp_path / "empty_root_check"
    empty_root.mkdir()
    empty_env = index_code_graph(empty_root, root_label="empty_root_check")
    empty_facet = empty_env["facets"]["spannercg"]
    assert empty_facet["coverage"]["status"] == "unknown"
    assert empty_facet["coverage"]["absence_claimable"] is False
    assert empty_facet["data"]["absence_claimable"] is False
    assert query_who_calls(empty_env, "anything")["absence_claimable"] is False


def test_negative_skipped_symlink_and_ignored_dir_count_against_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Contained symlinked .py file: counted as skipped/unparsed, coverage NOT complete, absence_claimable False.
    sym_root = tmp_path / "sym_contained_root"
    target = _write_py(sym_root / "target_mod.py", "def target_fn() -> int:\n    return 1\n")
    link = sym_root / "alias_mod.py"
    try:
        os.symlink(target, link)
    except OSError:
        _write_py(link, "# placeholder\n")
        orig_islink = os.path.islink
        orig_realpath = os.path.realpath
        link_abs = os.path.normcase(os.path.abspath(link))

        def _fake_islink(p: os.PathLike[str] | str) -> bool:
            if os.path.normcase(os.path.abspath(p)) == link_abs:
                return True
            return orig_islink(p)

        def _fake_realpath(p: os.PathLike[str] | str, *, strict: bool = False) -> str:
            if os.path.normcase(os.path.abspath(p)) == link_abs:
                return str(target.resolve())
            return orig_realpath(p, strict=strict)

        monkeypatch.setattr(os.path, "islink", _fake_islink)
        monkeypatch.setattr(os.path, "realpath", _fake_realpath)

    sym_env = index_code_graph(sym_root, root_label="sym_contained_root")
    sym_facet = sym_env["facets"]["spannercg"]
    sym_cg = sym_facet["data"]
    assert sym_cg["parsed_file_count"] == 1
    assert sym_cg["skipped_file_count"] == 1
    assert sym_cg["unparsed_file_count"] == 1
    assert sym_facet["coverage"]["status"] == "partial"
    assert sym_facet["coverage"]["omitted_count"] == 1
    assert sym_facet["coverage"]["absence_claimable"] is False
    assert sym_cg["absence_claimable"] is False
    assert "skipped_files_present" in sym_cg["absence_reasons"]
    assert sym_cg["unparsed_files"][0]["reason"] == "symlink"
    assert sym_cg["unparsed_files"][0]["path"] == "alias_mod.py"
    assert sym_cg["unparsed_files"][0]["state"] == "unknown"
    assert query_who_calls(sym_cg, "missing")["coverage_status"] == "partial"

    # 2. Ignored dir containing .py file: counted as skipped/unparsed, coverage NOT complete.
    ign_root = tmp_path / "ign_root"
    _write_py(ign_root / "app_mod.py", "def app_fn() -> int:\n    return 2\n")
    _write_py(ign_root / ".venv" / "pkg" / "hidden_mod.py", "def hidden_fn() -> int:\n    return 3\n")
    _write_py(ign_root / "node_modules" / "dep" / "extra.py", "def extra_fn() -> int:\n    return 4\n")
    ign_env = index_code_graph(ign_root, root_label="ign_root")
    ign_facet = ign_env["facets"]["spannercg"]
    ign_cg = ign_facet["data"]
    assert ign_cg["parsed_file_count"] == 1
    assert ign_cg["skipped_file_count"] == 2
    assert ign_cg["unparsed_file_count"] == 2
    assert ign_facet["coverage"]["status"] == "partial"
    assert ign_facet["coverage"]["omitted_count"] == 2
    assert ign_facet["coverage"]["absence_claimable"] is False
    assert ign_cg["absence_claimable"] is False
    reasons = {(u["path"], u["reason"]) for u in ign_cg["unparsed_files"]}
    assert (".venv/pkg/hidden_mod.py", "ignored_dir") in reasons
    assert ("node_modules/dep/extra.py", "ignored_dir") in reasons

    # 3. Clean root with neither symlinks nor ignored-dir .py files: coverage complete, absence still False.
    clean_root = tmp_path / "pure_clean_root"
    _write_py(clean_root / "main_mod.py", "def main_fn() -> int:\n    return 5\n")
    clean_env = index_code_graph(clean_root, root_label="pure_clean_root")
    clean_facet = clean_env["facets"]["spannercg"]
    clean_cg = clean_facet["data"]
    assert clean_cg["parsed_file_count"] == 1
    assert clean_cg["skipped_file_count"] == 0
    assert clean_cg["unparsed_file_count"] == 0
    assert clean_facet["coverage"]["status"] == "complete"
    assert clean_facet["coverage"]["omitted_count"] == 0
    assert clean_facet["coverage"]["absence_claimable"] is False
    assert clean_cg["absence_claimable"] is False
