"""Wave 4 tests: investigation card template/generator, Mermaid HTML DAG brief & XSS escaping."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
SCRIPTS_DIR = HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"
sys.path.insert(0, str(TOOLS_DIR))

from osint_core import case_bundle, entity_pivots, infra_recon, triage  # noqa: E402


def _load_cli(script_name: str, mod_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(mod_name, SCRIPTS_DIR / script_name)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_case_card_generation_mermaid_dag_and_xss_escape(tmp_path: Path) -> None:
    rdap_p = tmp_path / "rdap.json"
    rdap_p.write_text(json.dumps({"objectClassName": "domain", "ldhName": "example.org", "nameservers": [{"ldhName": "ns1.example.org"}]}), encoding="utf-8")
    note_p = tmp_path / "note.txt"
    note_p.write_text("Link https://example.org/report", encoding="utf-8")

    e1 = infra_recon.inspect_rdap(rdap_p)
    e2 = entity_pivots.extract_osint_indicators(note_p)
    corr = entity_pivots.correlate_entity_pivots([e1, e2])
    bundle = case_bundle.pack_case_bundle([e1, e2, corr], case_metadata={"case_id": "OSINT-W4"})

    md = case_bundle.render_case_record_markdown(bundle, case_id="OSINT-W4", title="Example Org Case")
    assert "case_id: OSINT-W4" in md
    assert "Verified Primary Observations (`VERIFIED`)" in md
    assert "Pivot Hypotheses (`HYPOTHESIS [UNVERIFIED]`)" in md
    assert "shared_domain=example.org" in md

    cli_tr = _load_cli("osint_triage.py", "osint_tr_w4")
    bnd_p = tmp_path / "bundle.json"
    card_p = tmp_path / "case-w4.md"
    bnd_p.write_text(json.dumps(bundle), encoding="utf-8")
    res = CliRunner().invoke(cli_tr.cli, ["case-card", str(bnd_p), "--case-id", "OSINT-W4", "-o", str(card_p)])
    assert res.exit_code == 0, res.output
    assert card_p.is_file() and "OSINT-W4" in card_p.read_text(encoding="utf-8")

    # HTML brief renders Mermaid DAG and escapes XSS payloads
    html_p = tmp_path / "brief.html"
    triage.triage_target(note_p, html_out=html_p)
    body = html_p.read_text(encoding="utf-8")
    assert 'class="mermaid"' in body

    xss_env = json.loads(json.dumps(e2))
    xss_env["artifact"]["path"] = "<script>alert(1)</script>"
    escaped = triage.render_osint_brief_html(xss_env)
    assert "<script>alert(1)</script>" not in escaped
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in escaped
