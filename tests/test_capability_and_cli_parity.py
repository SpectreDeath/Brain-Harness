"""Mechanical parity tests for capability ontology, port contracts, and CLI/skill docs."""

from __future__ import annotations

import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.landscape_kg import CAPABILITY_ONTOLOGY  # noqa: E402


def test_all_declared_microkernel_capabilities_in_ontology() -> None:
    missing: list[str] = []
    for mk_path in sorted(REPO_ROOT.glob("harness-*/microkernel.json")):
        mk = json.loads(mk_path.read_text(encoding="utf-8"))
        for cap in mk.get("capabilities", []):
            if cap not in CAPABILITY_ONTOLOGY:
                missing.append(f"{mk_path.parent.name}:{cap}")
    assert missing == [], f"Capabilities missing from CAPABILITY_ONTOLOGY: {missing}"


def test_microkernel_ports_match_port_contracts() -> None:
    contracts_doc = json.loads((REPO_ROOT / "_compose" / "port_contracts.json").read_text(encoding="utf-8"))
    harnesses_contracts = contracts_doc.get("harnesses", {})
    drifts: list[str] = []
    for mk_path in sorted(REPO_ROOT.glob("harness-*/microkernel.json")):
        hname = mk_path.parent.name
        if hname not in harnesses_contracts:
            continue
        mk = json.loads(mk_path.read_text(encoding="utf-8"))
        mk_prov = set(mk.get("snap_protocol", {}).get("provides", []))
        c_prov = set(harnesses_contracts[hname].get("produces", []))
        if "envelope/1" in c_prov and "envelope/1" not in mk_prov:
            drifts.append(f"{hname}: missing envelope/1 in microkernel.json")
    assert drifts == [], f"Port contract drifts: {drifts}"


def test_no_stale_prime_or_deleted_script_references_in_docs() -> None:
    deleted_scripts = (
        "ai_native_harness.py",
        "modernization_orchestrator.py",
        "bridge_forge_driver.py",
        "multimedia_distiller.py",
        "graph_pipeline_driver.py",
        "swarm_optimizer_driver.py",
        "media_pipeline_engine.py",
        "media_pipeline_cli.py",
        "paperless_client.py",
        "okf_engine.py",
        "facet_engine.py",
        "rea_toolkit_engine.py",
        "rol_engine.py",
    )
    bad_refs: list[str] = []
    for doc in sorted(REPO_ROOT.glob("harness-*/.agents/skills/*/SKILL.md")) + sorted(
        REPO_ROOT.glob("harness-*/.agents/skills/*/CARD.md")
    ):
        txt = doc.read_text(encoding="utf-8", errors="ignore")
        if "harness.services." in txt:
            bad_refs.append(f"{doc.relative_to(REPO_ROOT)}:harness.services.")
        for s in deleted_scripts:
            if s in txt:
                bad_refs.append(f"{doc.relative_to(REPO_ROOT)}:{s}")
    for rb in sorted(REPO_ROOT.glob("harness-*/docs/RUNBOOK.md")):
        txt = rb.read_text(encoding="utf-8", errors="ignore")
        if "harness spawn" in txt or "Re-Materializing From Prime" in txt:
            bad_refs.append(f"{rb.relative_to(REPO_ROOT)}:prime_boilerplate")
    assert bad_refs == [], f"Stale references found: {bad_refs}"
