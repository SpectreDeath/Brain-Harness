"""Markdown and audit-script templates for the 7-part spawned harness documentation bundle."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import re
from typing import Any, Protocol

_AUDIT_DOCS_SCRIPT = '''"""Standalone verification gate for spawned harness documentation, CARD.md, microkernel & pure-stdlib core contracts."""

from __future__ import annotations

import ast
import json
import pathlib
import re
import sys

REQUIRED_FILES = (
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    "CONTEXT.md",
    "CARD.md",
    "microkernel.json",
    "docs/USE_CASES.md",
    "docs/PROVENANCE.md",
    "docs/RUNBOOK.md",
    "dock.yaml",
)
VALID_PORTS = frozenset(
    {
        "kg_triples/1",
        "bundle/2",
        "envelope/1",
        "sarif/2.1.0",
        "geojson/1",
        "pipeline_report/1",
        "json/any",
    }
)
FORBIDDEN_CORE_IMPORTS = frozenset(
    {"harness", "requests", "httpx", "aiohttp", "numpy", "scipy", "pandas", "yaml", "subprocess", "ctypes", "pickle"}
)
SKIP_PARTS = frozenset({".git", ".harness", "__pycache__", ".venv", "node_modules"})
FENCE_RX = re.compile(r"```.*?```", re.DOTALL)
LINK_RX = re.compile(r"\\[[^\\]]*\\]\\((<[^>]+>|[^)\\s]+)\\)")
REQ_FIELD_STOP = ("external:", "target:", "provides:", "outputs:", "scope:", "constraints:")


def _check_card_requires(skills_dir: pathlib.Path, installed: set[str]) -> list[tuple[str, str]]:
    missing_deps: list[tuple[str, str]] = []
    for card in sorted(skills_dir.glob("*/CARD.md")):
        in_req = False
        for raw_line in card.read_text(encoding="utf-8", errors="replace").splitlines():
            clean = raw_line.strip().strip("│").strip()
            low = clean.lower()
            if low.startswith(("requires:", "require:")):
                in_req = True
                val = clean.split(":", 1)[1].strip()
            elif in_req:
                if (
                    not clean
                    or clean.startswith(("├", "─", "└", "```", "#"))
                    or any(low.startswith(p) for p in REQ_FIELD_STOP)
                    or re.match(r"^[A-Za-z][A-Za-z _-]+:", clean)
                ):
                    in_req = False
                    continue
                val = clean
            else:
                continue
            for m in re.finditer(r'"([^"]+)"|\\x27([^\\x27]+)\\x27', val):
                dep = m.group(1) or m.group(2)
                if dep and dep not in installed:
                    missing_deps.append((card.parent.name, dep))
    return missing_deps


def _check_microkernel(root: pathlib.Path) -> list[str]:
    errs: list[str] = []
    mk_path = root / "microkernel.json"
    try:
        mk = json.loads(mk_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Invalid microkernel.json: {exc}"]
    if mk.get("schema") != "harness_microkernel/1":
        errs.append("microkernel.json schema must equal 'harness_microkernel/1'")
    if not isinstance(mk.get("harness"), str) or not mk["harness"].strip():
        errs.append("microkernel.json missing non-empty 'harness'")
    snap = mk.get("snap_protocol") or {}
    for pk in ("requires", "provides"):
        ports = snap.get(pk) or []
        if not ports:
            errs.append(f"microkernel.json snap_protocol.{pk} must be non-empty")
        for p in ports:
            if p not in VALID_PORTS:
                errs.append(f"microkernel.json unknown port {p!r} in snap_protocol.{pk}")
    return errs


def _check_core_purity(root: pathlib.Path) -> list[str]:
    errs: list[str] = []
    tools_dir = root / "_tools"
    if not tools_dir.is_dir():
        return errs
    for core_dir in sorted(p for p in tools_dir.iterdir() if p.is_dir() and p.name.endswith("_core")):
        for py in sorted(core_dir.rglob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top in FORBIDDEN_CORE_IMPORTS:
                            errs.append(f"{py.relative_to(root)} imports forbidden module {top!r}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    if top in FORBIDDEN_CORE_IMPORTS:
                        errs.append(f"{py.relative_to(root)} imports forbidden module {top!r}")
    return errs


def main() -> int:
    root = pathlib.Path(".").resolve()
    missing = [r for r in REQUIRED_FILES if not (root / r).is_file() or not (root / r).read_text(encoding="utf-8").strip()]
    if missing:
        print(f"Missing or empty required docs: {missing}", file=sys.stderr)
        return 1

    mk_errs = _check_microkernel(root)
    if mk_errs:
        print(f"Microkernel validation failed: {mk_errs}", file=sys.stderr)
        return 1

    core_errs = _check_core_purity(root)
    if core_errs:
        print(f"Pure-stdlib core boundary violations: {core_errs}", file=sys.stderr)
        return 1

    card_txt = (root / "CARD.md").read_text(encoding="utf-8", errors="replace")
    if "harness_card/1" not in card_txt or "## Stage Progression Table" not in card_txt:
        print("Root CARD.md missing harness_card/1 frontmatter or Stage Progression Table", file=sys.stderr)
        return 1

    skills_dir = root / ".agents" / "skills"
    if skills_dir.is_dir():
        skill_dirs = [d for d in sorted(skills_dir.iterdir()) if d.is_dir() and (d / "SKILL.md").is_file()]
        missing_cards = [d.name for d in skill_dirs if not (d / "CARD.md").is_file()]
        if missing_cards:
            print(f"Missing companion CARD.md files: {missing_cards}", file=sys.stderr)
            return 1
        missing_deps = _check_card_requires(skills_dir, {d.name for d in skill_dirs})
        if missing_deps:
            print(f"Unbundled CARD.md Requires dependencies: {missing_deps}", file=sys.stderr)
            return 1

    broken: list[tuple[str, str]] = []
    for md in root.rglob("*.md"):
        if any(part in SKIP_PARTS for part in md.relative_to(root).parts):
            continue
        cleaned = FENCE_RX.sub("", md.read_text(encoding="utf-8", errors="replace"))
        for m in LINK_RX.finditer(cleaned):
            target = m.group(1).strip("<>").split("#")[0]
            if not target or target.startswith(("http://", "https://", "mailto:", "#")) or "{" in target:
                continue
            if not (md.parent / target).exists():
                broken.append((md.relative_to(root).as_posix(), target))

    if broken:
        print(f"Broken relative documentation links: {broken}", file=sys.stderr)
        return 1

    print("DOCS_AUDIT_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


_FENCE_SPLIT_RX = re.compile(r"(```.*?```)", re.DOTALL)
_SIBLING_LINK_RX = re.compile(r"\[([^\]]+)\]\((<[^>]+>|[^)\s]+)\)")
_EXT_SCRIPT_RX = re.compile(r"\.agents/skills/([a-z0-9-]+)/scripts/([A-Za-z0-9_.-]+)")
_REQ_STOP_PREFIXES = ("external:", "target:", "provides:", "outputs:", "scope:", "constraints:")


def sanitize_unbundled_skill_markdown(text: str, bundled_skills: set[str] | frozenset[str]) -> str:
    """Rewrite markdown links and cross-skill script invocations targeting unbundled siblings into external(Prime) citations."""
    parts = _FENCE_SPLIT_RX.split(text)

    def _replace_link(match: re.Match[str]) -> str:
        label = match.group(1)
        raw_target = match.group(2).strip("<>")
        target_path = raw_target.split("#", 1)[0]
        if target_path.startswith("../"):
            segs = [s for s in target_path.split("/") if s]
            if len(segs) >= 2 and segs[0] == "..":
                sibling = segs[1]
                if sibling not in bundled_skills:
                    clean_label = label.strip().strip("`")
                    if clean_label == sibling:
                        return f"`{sibling}` (external Prime skill)"
                    return f"{label} (`external(Prime): {sibling}`)"
        return match.group(0)

    def _replace_ext_script(match: re.Match[str]) -> str:
        sibling, script_name = match.group(1), match.group(2)
        if sibling not in bundled_skills:
            return f"<external Prime:{sibling}:{script_name}>"
        return match.group(0)

    for idx in range(0, len(parts), 2):
        parts[idx] = _SIBLING_LINK_RX.sub(_replace_link, parts[idx])
    return _EXT_SCRIPT_RX.sub(_replace_ext_script, "".join(parts))


def _format_card_field(label: str, items: list[str], inner_width: int) -> list[str]:
    prefix = f" {label}: "
    cont_indent = " " * len(prefix)
    max_body = max(20, inner_width - len(prefix) - 1)
    if not items:
        body = "none (self-contained)"
        pad = " " * max(0, inner_width - len(prefix) - len(body))
        return [f"│{prefix}{body}{pad}│"]
    tokens = [f'"{it}"' for it in items]
    lines_out: list[str] = []
    cur = ""
    first = True
    for i, tok in enumerate(tokens):
        sep = ", " if i < len(tokens) - 1 else ""
        piece = tok + sep
        if cur and len(cur) + 1 + len(piece) > max_body:
            lead = prefix if first else cont_indent
            pad = " " * max(0, inner_width - len(lead) - len(cur))
            lines_out.append(f"│{lead}{cur}{pad}│")
            cur = piece
            first = False
        else:
            cur = f"{cur} {piece}".strip() if cur else piece
    if cur:
        lead = prefix if first else cont_indent
        pad = " " * max(0, inner_width - len(lead) - len(cur))
        lines_out.append(f"│{lead}{cur}{pad}│")
    return lines_out


def sanitize_card_requires(text: str, bundled_skills: set[str] | frozenset[str]) -> str:
    """Partition CARD.md ASCII box Requires entries into bundled Requires and non-blocking External."""
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    box_width = 70
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("┌") and stripped.endswith("┐"):
            box_width = max(40, len(stripped) - 2)
        if stripped.startswith("│") and stripped.endswith("│"):
            inner = stripped[1:-1].strip()
            if inner.lower().startswith(("requires:", "require:")):
                raw_vals = [inner.split(":", 1)[1].strip()]
                j = i + 1
                while j < len(lines):
                    nxt = lines[j].strip()
                    if not (nxt.startswith("│") and nxt.endswith("│")):
                        break
                    nxt_inner = nxt[1:-1].strip()
                    nxt_low = nxt_inner.lower()
                    if (
                        not nxt_inner
                        or nxt_inner.startswith(("├", "─", "└"))
                        or any(nxt_low.startswith(p) for p in _REQ_STOP_PREFIXES)
                        or re.match(r"^[A-Za-z][A-Za-z _-]+:", nxt_inner)
                    ):
                        break
                    raw_vals.append(nxt_inner)
                    j += 1
                combined = " ".join(raw_vals)
                deps = [m.group(1) or m.group(2) for m in re.finditer(r'"([^"]+)"|\'([^\']+)\'', combined)]
                leftover = re.sub(r'"[^"]*"|\'[^\']*\'|[,\s]', "", combined)
                if deps and not leftover:
                    kept = [d for d in deps if d in bundled_skills]
                    external = [d for d in deps if d not in bundled_skills]
                    if external:
                        out.extend(_format_card_field("Requires", kept, box_width))
                        out.extend(_format_card_field("External", external, box_width))
                        i = j
                        continue
        out.append(line)
        i += 1
    trailing = "\n" if text.endswith("\n") else ""
    return "\n".join(out) + trailing


@dataclass(slots=True, frozen=True)
class FormLayoutMeta:
    header_frontmatter: str
    routes: tuple[str, ...]
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    check_line: str


FORM_LAYOUTS: dict[str, FormLayoutMeta] = {
    "pipeline": FormLayoutMeta(
        header_frontmatter="",
        routes=(
            "- Stage 01 Research: [stages/01_research/CONTEXT.md](stages/01_research/CONTEXT.md)",
            "- Stage 02 Draft: [stages/02_draft/CONTEXT.md](stages/02_draft/CONTEXT.md)",
            "- Stage 03 Delivery: [stages/03_delivery/CONTEXT.md](stages/03_delivery/CONTEXT.md)",
            "- Factory voice: [_shared/voice.md](_shared/voice.md)",
        ),
        inputs=("- Shared harness conventions: `_shared/voice.md`", "- Stage specs under `stages/`"),
        outputs=("- Verified stage outputs under `stages/*/output/` and `check.md` verdicts",),
        check_line="Run `harness icm audit .`, `harness icm links .`, and verify each stage `check.md`.",
    ),
    "record_library": FormLayoutMeta(
        header_frontmatter="",
        routes=(
            "- Active records index: [records/_index.md](records/_index.md)",
            "- Record template: [_templates/record-template.md](_templates/record-template.md)",
            "- Factory voice: [_shared/voice.md](_shared/voice.md)",
        ),
        inputs=("- Existing records shelf: `records/_index.md`", "- Template schema: `_templates/record-template.md`"),
        outputs=("- Uniform frontmatter cards in `records/` with rebuilt `records/_index.md`",),
        check_line="Run `harness icm index records --root .`, `harness icm audit .`, and `harness icm links .`.",
    ),
    "knowledge_bundle": FormLayoutMeta(
        header_frontmatter="",
        routes=(
            "- Concepts index: [concepts/_index.md](concepts/_index.md)",
            "- Concept template: [_templates/concept-template.md](_templates/concept-template.md)",
            "- Factory voice: [_shared/voice.md](_shared/voice.md)",
        ),
        inputs=("- Raw source excerpts: `sources/raw/`", "- Keep-out rules: `_meta/keep-out.txt`"),
        outputs=("- Verbatim-grounded concepts in `concepts/` and rebuilt `concepts/_index.md`",),
        check_line="Run `harness icm quotes .`, `harness icm audit .`, and `harness icm links .`.",
    ),
    "context_map": FormLayoutMeta(
        header_frontmatter="---\nconsumes: _shared/voice.md\n---\n\n",
        routes=(
            "- Domains index: [teams/_index.md](teams/_index.md)",
            "- Core domain contract: [teams/core-domain.md](teams/core-domain.md)",
            "- Factory voice: [_shared/voice.md](_shared/voice.md)",
        ),
        inputs=("- Shared boundary rules: `_shared/voice.md`", "- Domain contracts in `teams/`"),
        outputs=("- Verified cross-domain boundary specs under `teams/`",),
        check_line="Run `harness icm audit .` and `harness icm links .` after boundary edits.",
    ),
    "system_map": FormLayoutMeta(
        header_frontmatter="",
        routes=(
            "- System objects: [objects/_index.md](objects/_index.md)",
            "- System processes: [processes/_index.md](processes/_index.md)",
            "- Object template: [_templates/object-template.md](_templates/object-template.md)",
            "- Factory voice: [_shared/voice.md](_shared/voice.md)",
        ),
        inputs=("- Architecture baseline: `_shared/voice.md`", "- Mapped entities under `objects/` and `processes/`"),
        outputs=("- Updated noun/verb indexes in `objects/_index.md` and `processes/_index.md`",),
        check_line="Run `harness icm audit .` and `harness icm links .` after seam mapping updates.",
    ),
}


class BlueprintLike(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def domain(self) -> str: ...
    @property
    def title(self) -> str: ...
    @property
    def mission(self) -> str: ...
    @property
    def icm_form(self) -> str: ...
    @property
    def skills(self) -> tuple[str, ...]: ...
    @property
    def graph_source(self) -> str: ...
    @property
    def cohesion_score(self) -> float: ...
    @property
    def bridge_count(self) -> int: ...
    @property
    def score(self) -> float: ...
    @property
    def seeded_kis(self) -> Sequence[Any]: ...
    @property
    def excluded_unverified_kis(self) -> tuple[str, ...]: ...
    @property
    def use_cases(self) -> tuple[str, ...]: ...
    @property
    def out_of_scope(self) -> tuple[str, ...]: ...
    @property
    def prime_skill_count(self) -> int: ...
    @property
    def estimated_token_savings_pct(self) -> float: ...


_CORE_PKG_OVERRIDES: dict[str, str] = {
    "harness-electronics-lab": "elec_core",
    "harness-osint": "osint_core",
    "harness-reverse-engineering": "re_core",
    "harness-agent-reliability": "rel_core",
    "harness-arch-modernizer": "arch_core",
    "harness-cloud-k8s": "k8s_core",
    "harness-context-economizer": "ctx_core",
    "harness-data-lakehouse": "lake_core",
    "harness-docs-architect": "doc_core",
    "harness-geospatial-gis": "gis_core",
    "harness-kernel-plugin-dev": "kpd_core",
    "harness-knowledge-graph": "kg_core",
    "harness-literature-media-forge": "lit_core",
    "harness-memory-graph": "mem_core",
    "harness-mind-artifact-miner": "mind_core",
    "harness-ontology-spider": "ont_core",
    "harness-repo-distiller": "repo_core",
    "harness-repo-plugin-forge": "forge_core",
    "harness-runtime-governor": "gov_core",
    "harness-security-forensics": "sec_core",
    "harness-self-evolution": "evo_core",
    "harness-skill-factory": "skill_core",
    "harness-swarm-orchestrator": "swarm_core",
}


def derive_core_package(name: str, explicit: str = "") -> str:
    """Return a clean pure-stdlib core package name ending in ``_core`` for ``_tools/``."""
    clean = re.sub(r"[^a-z0-9_]", "_", explicit.strip().lower()).strip("_")
    if clean:
        return clean if clean.endswith("_core") else f"{clean}_core"
    if name in _CORE_PKG_OVERRIDES:
        return _CORE_PKG_OVERRIDES[name]
    slug = name.removeprefix("harness-")
    parts = [re.sub(r"[^a-z0-9]", "", p.lower()) for p in re.split(r"[-_]+", slug) if p]
    base = "_".join(parts[:2]) or "domain"
    if base[0].isdigit():
        base = f"h_{base}"
    return f"{base}_core"


def build_microkernel_payload(bp: BlueprintLike) -> dict[str, Any]:
    """Build a ``harness_microkernel/1`` contract payload aligned to the composition router."""
    core_pkg = derive_core_package(bp.name, str(getattr(bp, "core_package", "") or ""))
    cli_rel = str(getattr(bp, "cli_rel", "") or "").strip() or f"_tools/{core_pkg}/cli.py"
    caps = list(getattr(bp, "capabilities", ()) or ())
    if not caps:
        caps = [re.sub(r"[^a-z0-9_]+", "_", s.lower()).strip("_") for s in bp.skills if s != "icm-workspace-architect"]
        if not caps:
            caps = [re.sub(r"[^a-z0-9_]+", "_", bp.domain.lower()).strip("_") or "domain_pipeline"]
    req_ports = list(getattr(bp, "requires_ports", ()) or ("json/any",))
    prov_ports = list(getattr(bp, "provides_ports", ()) or ("pipeline_report/1", "bundle/2", "kg_triples/1"))
    stance = str(getattr(bp, "epistemic_stance", "") or "").strip() or (
        f"Deterministic evidence first: seal outputs in ev:<sha256> before promoting claims for {bp.domain}."
    )

    stages = [
        {
            "stage_num": 1,
            "name": "Intake & Validate",
            "objective": f"Validate bounded JSON inputs against `{bp.name}` contract limits",
            "primary_artifact": "validated_manifest",
            "consumes": [req_ports[0]],
            "completion_gate": "Inputs validated under strict byte and count budgets",
        },
        {
            "stage_num": 2,
            "name": "Domain Analysis",
            "objective": f"Execute pure-stdlib `{core_pkg}` domain evaluators for `{bp.domain}`",
            "primary_artifact": "domain_findings",
            "consumes": ["validated_manifest"],
            "completion_gate": "All analytical checks computed without ungrounded fabrication",
        },
        {
            "stage_num": 3,
            "name": "Safety & Boundary Gate",
            "objective": "Enforce non-mutation, secret redaction, and domain scope boundaries",
            "primary_artifact": "sealed_envelopes",
            "consumes": ["domain_findings"],
            "completion_gate": "Zero redaction leaks and every envelope sealed with ev:<sha256>",
        },
        {
            "stage_num": 4,
            "name": "Bundle & KG Handoff",
            "objective": "Pack bundle/2 and emit typed kg_triples/1 for fleet composition",
            "primary_artifact": "kg_triples/1",
            "consumes": ["sealed_envelopes"],
            "completion_gate": "Bundle digest and typed output ports verified",
        },
    ]

    snap_rules: list[dict[str, str]] = []
    if bp.name != "harness-knowledge-graph":
        snap_rules.append(
            {
                "target_harness": "harness-knowledge-graph",
                "port": "kg_triples/1",
                "relation": "FEEDS",
                "condition": f"Fuse `{bp.name}` findings into cross-domain Knowledge Graph",
                "producer_cmd": "kg-export",
                "consumer_cmd": "fuse",
            }
        )
    if bp.name != "harness-ontology-spider":
        snap_rules.append(
            {
                "target_harness": "harness-ontology-spider",
                "port": "kg_triples/1",
                "relation": "COMPLEMENTS",
                "condition": f"Audit `{bp.name}` provenance triples with formal ontology rules",
                "producer_cmd": "kg-export",
                "consumer_cmd": "query-dialog",
            }
        )

    refuse_rules = [
        {
            "capability": f"out_of_scope_{idx}",
            "keywords": [tok for tok in re.findall(r"[a-z0-9]{4,}", oos.lower())[:5]],
            "target_harness": None,
            "reason": oos,
        }
        for idx, oos in enumerate(bp.out_of_scope[:3], 1)
    ] or [
        {
            "capability": "prime_auto_merge",
            "keywords": ["main", "merge", "brain"],
            "target_harness": None,
            "reason": "Never auto-merge child learnings into Brain Harness main without spawn review.",
        }
    ]

    return {
        "schema": "harness_microkernel/1",
        "harness": bp.name,
        "version": "1.0.0",
        "cli": cli_rel,
        "core_package": core_pkg,
        "charter": {
            "domain": bp.domain,
            "icm_form": bp.icm_form,
            "purpose": bp.mission,
            "epistemic_stance": stance,
        },
        "capabilities": caps,
        "task_loop": {"stages": stages},
        "snap_protocol": {
            "requires": req_ports,
            "provides": prov_ports,
            "default_entrypoint": {
                "args": ["run-pipeline", "fixtures/default_manifest.json", "--detail", "complete"],
                "stdout_port": "pipeline_report/1",
                "extract": {
                    "bundle": {"path": "bundle", "port": "bundle/2"},
                    "kg_triples": {"path": "kg_triples", "port": "kg_triples/1"},
                },
            },
            "snap_rules": snap_rules,
        },
        "refuse_and_delegate": refuse_rules,
        "invariants": [
            {
                "name": "Pure-Stdlib Core Seam",
                "rule": f"Keep _tools/{core_pkg} purely Python stdlib with zero third-party or harness.* imports.",
                "is_blocking": True,
            },
            {
                "name": "Cryptographic Provenance",
                "rule": "Seal every analytical output into ev:<sha256> and bundle/2 digests before export.",
                "is_blocking": True,
            },
        ],
    }


def render_root_card(bp: BlueprintLike, microkernel: dict[str, Any]) -> str:
    """Render a Rule-37 dual-audience root CARD.md compatible with SkillCardParser and landscape indexing."""
    hname = str(microkernel["harness"])
    charter = microkernel["charter"]
    snap = microkernel["snap_protocol"]
    core_pkg = str(microkernel.get("core_package") or derive_core_package(hname))
    cli_rel = str(microkernel.get("cli") or f"_tools/{core_pkg}/cli.py")
    caps = [str(c) for c in microkernel["capabilities"]]
    req_ports = [str(p) for p in snap["requires"]]
    prov_ports = [str(p) for p in snap["provides"]]
    snap_targets = sorted({str(r["target_harness"]) for r in snap.get("snap_rules") or [] if r.get("target_harness")})
    delegates = sorted(
        {str(r["target_harness"]) for r in microkernel["refuse_and_delegate"] if r.get("target_harness")}
    )
    inv_names = [str(i["name"]) for i in microkernel["invariants"]]
    purpose_one_line = re.sub(r"\s+", " ", str(charter["purpose"])).strip()

    box_fields = [
        ("SKILL", hname),
        ("Category", str(charter["domain"])),
        ("Version", str(microkernel["version"])),
        ("Invocation", f"python {cli_rel}"),
        ("Triggers", ", ".join(f'"{c}"' for c in caps[:6])),
        ("Requires", ", ".join(f'"{p}"' for p in req_ports)),
        ("Provides", ", ".join(f'"{p}"' for p in prov_ports)),
        ("Target", purpose_one_line),
    ]
    raw_lines = [f"{k}: {v}" for k, v in box_fields]
    width = max(72, max(len(line) for line in raw_lines) + 2)
    box = ["```ascii", "┌" + ("─" * width) + "┐"]
    for row in raw_lines:
        box.append("│ " + row.ljust(width - 2) + " │")
    box.extend(["└" + ("─" * width) + "┘", "```"])

    lines: list[str] = [
        "---",
        'schema: "harness_card/1"',
        f"name: {json.dumps(hname)}",
        f"domain: {json.dumps(str(charter['domain']))}",
        f"icm_form: {json.dumps(str(charter['icm_form']))}",
        f"version: {json.dumps(str(microkernel['version']))}",
        f"cli: {json.dumps(cli_rel)}",
        f"capabilities: {json.dumps(caps)}",
        f"requires_ports: {json.dumps(req_ports)}",
        f"provides_ports: {json.dumps(prov_ports)}",
        f"snap_targets: {json.dumps(snap_targets)}",
        f"delegates_to: {json.dumps(delegates)}",
        f"invariants: {json.dumps(inv_names)}",
        "---",
        "",
        *box,
        "",
        f"# {bp.title} (`{hname}`) — Landscape Card",
        "",
        "## Mission & Epistemic Stance",
        "",
        f"- **Purpose:** {purpose_one_line}",
        f"- **Epistemic Stance:** {charter['epistemic_stance']}",
        f"- **ICM Form:** `{charter['icm_form']}` | **Core Package:** `{core_pkg}`",
        "",
        "## Stage Progression Table",
        "",
        "| Stage | Core Responsibility | Primary Artifact | Completion Gate |",
        "|---|---|---|---|",
    ]
    for st in microkernel["task_loop"]["stages"]:
        lines.append(
            f"| **Stage {st['stage_num']}: {st['name']}** | {st['objective']} | `{st['primary_artifact']}` | {st['completion_gate']} |"
        )
    lines.extend(
        [
            "",
            "## Agent CLI & Tool Surface",
            "",
            f"Entrypoint: `python {cli_rel}`",
            "",
            "| Command | Default / Inputs | Behavior |",
            "|---|---|---|",
            f"| `run-pipeline` | `python {cli_rel} run-pipeline fixtures/default_manifest.json --detail complete` | Emits `pipeline_report/1`, `bundle/2`, and `kg_triples/1`. |",
            f"| `inspect-bundle` | `python {cli_rel} inspect-bundle <BUNDLE_JSON>` | Verifies canonical SHA-256 checksums. |",
            f"| `kg-export` | `python {cli_rel} kg-export <BUNDLE_JSON>` | Emits `kg_triples/1` for downstream fusion. |",
            "",
            "## Snap-Together Protocol",
            "",
            "| Edge & Port | Peer Harness | Condition & Handshake |",
            "|---|---|---|",
        ]
    )
    for rule in snap.get("snap_rules") or []:
        lines.append(
            f"| `->{rule['relation']}` (`{rule['port']}`) | `{rule['target_harness']}` | "
            f"{rule['producer_cmd']} -> {rule['consumer_cmd']}: {rule['condition']} |"
        )
    lines.extend(["", "## Anti-Patterns", ""])
    for bd in microkernel["refuse_and_delegate"]:
        lines.append(f"- **Do NOT use for `{bd['capability']}`** — {bd['reason']}")
    lines.extend(["", "## Mandatory Invariants Checklist", ""])
    for inv in microkernel["invariants"]:
        lines.append(f"- [ ] **{inv['name']}**: {inv['rule']}")
    lines.append("")
    return "\n".join(lines)


def build_core_package_files(bp: BlueprintLike, microkernel: dict[str, Any]) -> dict[str, str]:
    """Generate a runnable pure-stdlib ``_tools/<core_pkg>/`` module seam and default manifest fixture."""
    core_pkg = str(microkernel["core_package"])
    tag = core_pkg.removesuffix("_core")
    bundle_prefix = f"{tag}b:"

    init_py = f'"""Pure Python stdlib core engine for {bp.name}."""\n\nfrom .pipeline import run_pipeline\n\n__all__ = ["run_pipeline"]\n'
    io_guard_py = '''"""Layer 0: Bounds, structured failures, canonical JSON & SHA-256 helpers (100% pure stdlib)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any


@dataclass(slots=True, frozen=True)
class Budgets:
    max_bytes: int = 8 * 1024 * 1024


class TargetFailure(RuntimeError):
    def __init__(self, failure_kind: str, reason: str, *, operation: str = "") -> None:
        super().__init__(reason)
        self.failure_kind = failure_kind
        self.reason = reason
        self.operation = operation


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def bounded_read_json(path: str | Path, max_bytes: int = 8 * 1024 * 1024) -> Any:
    p = Path(path)
    if p.stat().st_size > max_bytes:
        raise TargetFailure("selection", f"File exceeds {max_bytes} bytes: {p}", operation="bounded_read_json")
    return json.loads(p.read_text(encoding="utf-8"))
'''
    envelope_py = f'''"""Layer 0: Tamper-evident `ev:<sha256>` analytical envelope helpers (pure stdlib)."""

from __future__ import annotations

from typing import Any

from .io_guard import canonical_json, sha256_hex, utc_now_iso


def make_envelope(
    *,
    target_path: str,
    detected_kind: str,
    facets: dict[str, Any],
    provider: str = "{core_pkg}",
) -> dict[str, Any]:
    body: dict[str, Any] = {{
        "schema": "{core_pkg}.envelope/1",
        "artifact": {{"path": target_path, "detected_kind": detected_kind}},
        "facets": facets,
        "signatures": [],
        "provider": provider,
        "source_provenance": {{"source_mode": "analytical", "fetched_at_utc": utc_now_iso()}},
    }}
    body["evidence_id"] = "ev:" + sha256_hex(canonical_json(body))
    return body
'''
    pipeline_py = f'''"""Pure-stdlib pipeline emitting pipeline_report/1, bundle/2 & kg_triples/1."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure, bounded_read_json, canonical_json, sha256_hex, utc_now_iso


def verify_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    expected = "{bundle_prefix}" + sha256_hex(
        canonical_json({{"harness": payload.get("harness"), "envelopes": payload.get("envelopes", [])}})
    )
    bid = payload.get("bundle_id", "")
    if bid != expected:
        raise TargetFailure("integrity", f"Bundle checksum mismatch: {{bid}} != {{expected}}", operation="inspect_bundle")
    return {{"valid": True, "bundle_id": bid, "envelope_count": len(payload.get("envelopes") or [])}}


def export_kg_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    hname = str(bundle.get("harness") or "{bp.name}")
    triples = [
        {{"subject": hname, "predicate": "emits_bundle", "object": str(bundle.get("bundle_id") or "")}},
        {{"subject": hname, "predicate": "domain", "object": "{bp.domain}"}},
    ]
    return {{"schema": "{core_pkg}.kg_triples/1", "harness": hname, "triples": triples, "triple_count": len(triples)}}


def run_pipeline(manifest_path: str | Path) -> dict[str, Any]:
    manifest = bounded_read_json(manifest_path)
    env = make_envelope(
        target_path=str(manifest_path),
        detected_kind="{core_pkg}_analysis",
        facets={{"summary": {{"state": "available", "data": {{"manifest": manifest, "domain": "{bp.domain}"}}}}}},
    )
    envelopes = [env]
    bundle_id = "{bundle_prefix}" + sha256_hex(canonical_json({{"harness": "{bp.name}", "envelopes": envelopes}}))
    bundle = {{
        "schema": "{core_pkg}.bundle/2",
        "harness": "{bp.name}",
        "bundle_id": bundle_id,
        "created_at_utc": utc_now_iso(),
        "envelopes": envelopes,
    }}
    return {{
        "schema": "{core_pkg}.pipeline_report/1",
        "harness": "{bp.name}",
        "bundle_id": bundle_id,
        "envelope_count": len(envelopes),
        "bundle": bundle,
        "kg_triples": export_kg_triples(bundle),
    }}
'''
    cli_py = f'''"""Pure-stdlib CLI entrypoint for {bp.name}."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from {core_pkg}.io_guard import bounded_read_json  # noqa: E402
from {core_pkg}.pipeline import export_kg_triples, run_pipeline, verify_bundle  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="{bp.name}", description="{bp.mission}")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run-pipeline")
    p_run.add_argument("manifest")
    p_run.add_argument("--detail", default="complete")
    p_ins = sub.add_parser("inspect-bundle")
    p_ins.add_argument("bundle")
    p_kg = sub.add_parser("kg-export")
    p_kg.add_argument("bundle")
    args = parser.parse_args(argv)
    if args.cmd == "run-pipeline":
        out = run_pipeline(args.manifest)
    elif args.cmd == "inspect-bundle":
        out = verify_bundle(bounded_read_json(args.bundle))
    else:
        raw = bounded_read_json(args.bundle)
        out = export_kg_triples(raw.get("bundle", raw))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    default_manifest = (
        json.dumps(
            {
                "schema": f"{core_pkg}.manifest/1",
                "harness": bp.name,
                "domain": bp.domain,
                "capabilities": list(microkernel["capabilities"]),
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )

    return {
        f"_tools/{core_pkg}/__init__.py": init_py,
        f"_tools/{core_pkg}/io_guard.py": io_guard_py,
        f"_tools/{core_pkg}/envelope.py": envelope_py,
        f"_tools/{core_pkg}/pipeline.py": pipeline_py,
        f"_tools/{core_pkg}/cli.py": cli_py,
        "fixtures/default_manifest.json": default_manifest,
    }


def render_minimal_card(skill: str) -> str:
    return (
        f"# {skill} — Summary Card\n\n"
        "```text\n"
        "┌────────────────────────────────────────────────────────────┐\n"
        f"│ SKILL: {skill:<52}│\n"
        "│ TYPE:  Domain Harness Companion Card                       │\n"
        "└────────────────────────────────────────────────────────────┘\n"
        "```\n\n"
        "## Mandatory Invariants Checklist\n"
        "- [ ] Keep active step context bounded under 8,000 tokens.\n"
        "- [ ] Stage candidate learnings via `harness spawn propose`; never auto-adopt.\n"
    )


def render_root_context(bp: BlueprintLike) -> str:
    layout = FORM_LAYOUTS.get(bp.icm_form, FORM_LAYOUTS["pipeline"])
    routes = "\n".join(layout.routes)
    inputs = "\n".join(layout.inputs)
    outputs = "\n".join(layout.outputs)
    return (
        f"{layout.header_frontmatter}"
        f"# {bp.name} — ICM Operational Contract\n\n"
        f"Form: `{bp.icm_form}` | Domain: `{bp.domain}`\n\n"
        "## Navigation\n"
        f"{routes}\n"
        "- Overview & scope: [README.md](README.md)\n\n"
        "## Inputs\n"
        f"{inputs}\n\n"
        "## Do NOT load\n"
        "- Do NOT load unbundled Prime skills outside `.agents/skills/`\n"
        "- Do NOT load raw archives outside the active step contract\n\n"
        "## Outputs\n"
        f"{outputs}\n\n"
        "## Check\n"
        f"{layout.check_line}\n"
    )


def render_readme(bp: BlueprintLike, *, prime_commit: str, spawn_id: str, created_utc: str = "") -> str:
    del created_utc  # Intentionally omitted from hashed README so docs_sha256 is deterministic across runs.
    uc_lines = "\n".join(f"- **Use Case {i}:** {uc}" for i, uc in enumerate(bp.use_cases, 1))
    oos_lines = "\n".join(f"- Do NOT use for {item}" for item in bp.out_of_scope)
    if bp.skills:
        skill_rows = "\n".join(
            f"| `{s}` | [SKILL.md](.agents/skills/{s}/SKILL.md) | [CARD.md](.agents/skills/{s}/CARD.md) |"
            for s in bp.skills
        )
        skill_block = "| Skill | Spec | Companion Card |\n|---|---|---|\n" + skill_rows
    else:
        skill_block = "No domain skills bundled; uses root `AGENTS.md` routing only."

    if bp.seeded_kis:
        ki_rows = "\n".join(f"| `{k.ki_id}` | {k.title} | `{k.domain}` | `{k.isnad_status}` |" for k in bp.seeded_kis)
        ki_block = "| KI ID | Title | Domain | Isnad |\n|---|---|---|---|\n" + ki_rows
    else:
        ki_block = "No `VERIFIED` KIs seeded at spawn time."

    return (
        f"# {bp.title} (`{bp.name}`)\n\n"
        "## Mission\n\n"
        f"{bp.mission}\n\n"
        "## Use Cases\n\n"
        f"{uc_lines}\n\n"
        "## Out of Scope\n\n"
        f"{oos_lines}\n\n"
        "## Lineage\n\n"
        "| Field | Value |\n|---|---|\n"
        f"| Prime Commit | `{prime_commit}` |\n"
        f"| Spawn ID | `{spawn_id or 'materialized-direct'}` |\n"
        f"| Graph Source | `{bp.graph_source}` |\n"
        f"| ICM Form | `{bp.icm_form}` |\n\n"
        "## Quick Start\n\n"
        "Run from this harness directory (or via Prime's `.venv\\Scripts\\harness.exe` if not on PATH):\n\n"
        "```powershell\n"
        f"harness dock inspect .\n"
        f"harness dock run {bp.name} validate\n"
        f"harness dock run {bp.name} audit-docs\n"
        f"harness dock run {bp.name} icm-audit\n"
        f"harness dock run {bp.name} icm-links\n"
        "harness icm audit .\n"
        "harness icm links .\n"
        "```\n\n"
        "Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.\n\n"
        "Deep references: [CONTEXT.md](CONTEXT.md), [Worked Use Cases](docs/USE_CASES.md), "
        "[Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).\n\n"
        "## Skills\n\n"
        f"{skill_block}\n\n"
        "## Seeded Knowledge Items\n\n"
        f"{ki_block}\n"
    )


def render_use_cases(bp: BlueprintLike) -> str:
    sections: list[str] = [
        f"# Worked Use Cases: `{bp.name}`",
        "",
        "Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Runbook](RUNBOOK.md)",
        "",
    ]
    for i, uc in enumerate(bp.use_cases, 1):
        sections.extend(
            [
                f"## Scenario {i}",
                "",
                f"- **Trigger / Input:** {uc}",
                f"- **Command / Stage Sequence:** Inspect [../CONTEXT.md](../CONTEXT.md), execute step workflow under `{bp.icm_form}`, and record structured outputs on disk.",
                "- **Expected Artifact:** Verified output artifact in the harness workspace folder matching ICM shelf/stage schema.",
                f"- **Pass/Fail Check:** `harness icm audit .`, `harness icm links .`, and `harness dock run {bp.name} audit-docs` pass with zero errors.",
                "",
            ]
        )
    sections.extend(
        [
            f"## Scenario {len(bp.use_cases) + 1}: Cold-Agent & Drift Verification",
            "",
            "- **Trigger / Input:** Cold agent or scheduled governance audit on the materialized directory.",
            f"- **Command / Stage Sequence:** Read [../AGENTS.md](../AGENTS.md) and [../CONTEXT.md](../CONTEXT.md), then run `harness dock run {bp.name} validate`, `harness dock run {bp.name} audit-docs`, and `harness spawn check-drift .`.",
            "- **Expected Artifact:** `DOCK_HARNESS_OK`, `DOCS_AUDIT_OK`, and JSON drift report with `drifted: false`.",
            "- **Pass/Fail Check:** Exit code 0 across all validation commands.",
            "",
        ]
    )
    return "\n".join(sections)


def render_provenance(bp: BlueprintLike, *, prime_commit: str, created_utc: str = "") -> str:
    del created_utc  # Intentionally omitted from hashed provenance so docs_sha256 is deterministic across runs.
    if bp.seeded_kis:
        ki_rows = "\n".join(
            f"| `{k.ki_id}` | {k.title} | `{k.domain}` | `{k.status}` | `{k.isnad_status}` |" for k in bp.seeded_kis
        )
        seeded_section = "| KI ID | Title | Domain | Status | Isnad |\n|---|---|---|---|---|\n" + ki_rows
    else:
        seeded_section = "None seeded at spawn time."

    if bp.excluded_unverified_kis:
        excluded_section = "\n".join(
            f"- `{kid}` — excluded because `isnad_status` != `VERIFIED`" for kid in bp.excluded_unverified_kis
        )
    else:
        excluded_section = "None — zero unverified KIs returned for this query scope."

    return (
        f"# Graph & Knowledge Provenance: `{bp.name}`\n\n"
        "Links: [README](../README.md) | [Operational Contract](../CONTEXT.md)\n\n"
        "## Graph Lineage\n\n"
        f"- **Graph Source:** `{bp.graph_source}`\n"
        f"- **Cohesion Score:** `{bp.cohesion_score:.4f}`\n"
        f"- **Cross-Cluster Bridges:** `{bp.bridge_count}`\n"
        f"- **Composite Blueprint Score:** `{bp.score:.4f}`\n"
        f"- **Prime Commit:** `{prime_commit}`\n\n"
        "## Token Budget Savings\n\n"
        f"- **Prime Workspace Baseline:** `{bp.prime_skill_count}` skills\n"
        f"- **Spawned Domain Harness:** `{len(bp.skills)}` skills\n"
        f"- **Estimated Catalog Skill Reduction:** `{bp.estimated_token_savings_pct:.2f}%`\n\n"
        "## Seeded Knowledge Items\n\n"
        f"{seeded_section}\n\n"
        "## Excluded Unverified Candidates\n\n"
        f"{excluded_section}\n"
    )


def render_runbook(bp: BlueprintLike) -> str:
    return (
        f"# Operations Runbook: `{bp.name}`\n\n"
        "Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Provenance](PROVENANCE.md)\n\n"
        "## Lifecycle & Inspection\n\n"
        "```powershell\n"
        "harness dock inspect .\n"
        "harness dock list\n"
        "```\n\n"
        "## Verification\n\n"
        "All commands below run either from `Brain Harness` or directly inside this harness directory "
        "(invoke Prime `.venv\\Scripts\\harness.exe` if `harness` is not on global `PATH`):\n\n"
        "```powershell\n"
        f"harness dock run {bp.name} validate\n"
        f"harness dock run {bp.name} audit-docs\n"
        f"harness dock run {bp.name} icm-audit\n"
        f"harness dock run {bp.name} icm-links\n"
        "harness icm audit .\n"
        "harness icm links .\n"
        "harness icm quotes .\n"
        "harness spawn check-drift .\n"
        "```\n\n"
        "## Re-Materializing From Prime\n\n"
        "When upstream skills or docs change on `Brain Harness`, run `harness spawn review` first to verify "
        "the canonical SHA-256 digest before running `harness spawn run --materialize ... --approve-dock`.\n\n"
        "## Merge-Back & Adoption\n\n"
        "1. Stage candidate insights only with empirical evidence:\n"
        '   `harness spawn propose <SPAWN_ID> --task-id <TASK> --cue "..." --lesson "..." --evidence "..."`\n'
        "2. Review and explicitly approve or reject from Prime:\n"
        "   `harness spawn adopt <PROPOSAL_ID>` or `harness spawn reject <PROPOSAL_ID>`\n\n"
        "> **Guardrail:** Never silently auto-adopt child learnings and never raw `git merge` a trimmed "
        "domain harness branch into `Brain Harness` `main`.\n"
    )


def render_voice(bp: BlueprintLike) -> str:
    """Render domain-specific _shared/voice.md replacing generic scaffold boilerplate."""
    skill_bullets = "\n".join(f"- `{s}`" for s in bp.skills) or "- No bundled skills"
    oos_bullets = (
        "\n".join(f"- Do NOT perform: {item}" for item in bp.out_of_scope) or "- Stay strictly inside declared scope."
    )
    return (
        f"# Factory Voice & Domain Guidelines: `{bp.name}`\n\n"
        f"- **Domain:** `{bp.domain}` (`{bp.icm_form}`)\n"
        f"- **Mission:** {bp.mission}\n\n"
        "## Bundled Capabilities\n"
        f"{skill_bullets}\n\n"
        "## Hard Boundaries\n"
        f"{oos_bullets}\n"
        "- Stay within `<8,000` tokens per active step and cite files/command outputs verbatim.\n"
        "- Stage candidate learnings via `harness spawn propose`; never auto-adopt or load unbundled Prime skills.\n"
    )


def render_stage_context(bp: BlueprintLike, stage_idx: int, stage_name: str) -> str:
    """Render domain-specific pipeline stage CONTEXT.md contract (<= 40 lines)."""
    stage_goals = {
        1: ("Research & Baseline Audit", bp.use_cases[0] if bp.use_cases else bp.mission),
        2: ("Synthesis, Drafting & Validation", bp.use_cases[1] if len(bp.use_cases) > 1 else bp.mission),
        3: (
            "Delivery & Gate Verification",
            f"Verify stage outputs, run dock gates, and deliver final {bp.domain} verdict.",
        ),
    }
    goal_title, goal_desc = stage_goals.get(stage_idx, (stage_name, bp.mission))
    skill_list = ", ".join(f"`{s}`" for s in bp.skills)
    lines = [
        f"# {stage_name} Contract — `{bp.name}`",
        "",
        f"One job: {goal_title} for `{bp.domain}`.",
        "",
        "## Scope",
        f"{goal_desc}",
        f"Allowed skills: {skill_list}.",
        "",
        "## Inputs",
        "- Domain voice & boundaries: `../../_shared/voice.md`",
    ]
    if stage_idx > 1:
        prev = ["01_research", "02_draft"][stage_idx - 2]
        lines.append(f"- Upstream stage output: `../{prev}/output/output.md`")
    lines.extend(
        [
            "",
            "## Process",
            "1. Read `../../_shared/voice.md` and verify all stage inputs exist.",
            f"2. Run the bundled `.agents/skills/*/scripts/` tools appropriate to stage {stage_idx}.",
            "3. Record reproducible artifact details (no machine-local user paths) in `output/output.md`.",
            "",
            "## Outputs",
            "- `output/output.md` — structured findings and deterministic metrics.",
            "",
            "## Check",
            "Verify `output/output.md` is non-empty and passes domain checks; write `check.md` starting with `pass: <reason>` or `fail: <reason>`.",
        ]
    )
    return "\n".join(lines) + "\n"


_SMOKE_TEST_SCRIPT = '''"""Baseline syntax, CLI --help, and import smoke tests for bundled skill scripts."""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys


HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"


def _discover_skill_scripts() -> list[Path]:
    if not SKILLS_DIR.is_dir():
        return []
    return sorted(p for p in SKILLS_DIR.glob("*/scripts/*.py") if "__pycache__" not in p.parts)


def test_skill_scripts_parse_cleanly() -> None:
    scripts = _discover_skill_scripts()
    for script in scripts:
        ast.parse(script.read_text(encoding="utf-8"), filename=str(script))


def test_skill_scripts_cli_or_import_smoke() -> None:
    for script in _discover_skill_scripts():
        source = script.read_text(encoding="utf-8", errors="replace")
        has_cli_framework = any(tok in source for tok in ("argparse", "click", "typer"))
        if "__main__" in source and has_cli_framework:
            proc = subprocess.run([sys.executable, str(script), "--help"], cwd=str(script.parent), capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{script.relative_to(HARNESS_ROOT)} --help failed: {proc.stderr or proc.stdout}"
        elif "__main__" in source and "sys.argv" not in source:
            proc = subprocess.run([sys.executable, str(script)], cwd=str(script.parent), capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{script.relative_to(HARNESS_ROOT)} failed: {proc.stderr or proc.stdout}"
        elif (script.parent / "__init__.py").is_file() and (
            script.stem == "__init__" or "from ." in source or "import ." in source
        ):
            pkg_parent = str(script.parent.parent)
            mod_name = "scripts" if script.stem == "__init__" else f"scripts.{script.stem}"
            code = f"import importlib, sys; sys.path.insert(0, {pkg_parent!r}); importlib.import_module({mod_name!r})"
            proc = subprocess.run([sys.executable, "-c", code], cwd=str(script.parent.parent), capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{script.relative_to(HARNESS_ROOT)} import failed: {proc.stderr}"
        else:
            code = (
                "import importlib.util, sys; "
                f"sys.path.insert(0, {str(script.parent)!r}); "
                f"spec = importlib.util.spec_from_file_location('smoke_mod', {str(script)!r}); "
                "mod = importlib.util.module_from_spec(spec); "
                "sys.modules['smoke_mod'] = mod; "
                "spec.loader.exec_module(mod)"
            )
            proc = subprocess.run([sys.executable, "-c", code], cwd=str(script.parent), capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{script.relative_to(HARNESS_ROOT)} import failed: {proc.stderr}"
'''
