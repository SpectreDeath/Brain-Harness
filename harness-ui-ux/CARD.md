---
schema: "harness_card/1"
name: "harness-ui-ux"
domain: "ui_ux_design_systems"
icm_form: "reference_and_gate"
version: "1.0.0"
cli: ".agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py"
capabilities: ["ui_pattern_reference_lookup", "a11y_touch_target_gate", "a11y_keyboard_gate", "a11y_reduced_motion_gate", "design_token_inventory", "component_inventory_in_place"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-cloud-k8s", "harness-electronics-lab", "harness-interface-studio"]
invariants: ["Pure-Stdlib Core Seam", "Pattern Index Data Only", "Failing Accessibility Gates", "Read-Only Declared Roots"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-ui-ux                                                                                                                                                                                                                                         │
│ Category: ui_ux_design_systems                                                                                                                                                                                                                               │
│ Version: 1.0.0                                                                                                                                                                                                                                               │
│ Invocation: python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py                                                                                                                                                                               │
│ Triggers: "ui", "ux", "patterns", "accessibility", "a11y", "touch-target", "keyboard", "reduced-motion"                                                                                                                                                      │
│ Requires: "json/any"                                                                                                                                                                                                                                         │
│ Provides: "pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"                                                                                                                                                                                      │
│ Target: Provide a pure-stdlib UI/UX interaction pattern reference library (data parsed, never executed), failing accessibility gates (touch targets, keyboard, reduced motion), and read-only in-place design-token/component inventory from declared roots. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# UI/UX Pattern Library, Accessibility Gates & Design-Token Inventory Harness (`harness-ui-ux`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Provide a pure-stdlib UI/UX interaction pattern reference library (data parsed, never executed), failing accessibility gates (touch targets, keyboard, reduced motion), and read-only in-place design-token/component inventory from declared roots.
- **Epistemic Stance:** Deterministic UI/UX verification first: treat pattern indexes as inert JSON data, fail gates explicitly on accessibility violations, read declared roots in place without mutation, and seal outputs into ev:<sha256> and uiuxb:<sha256>.
- **ICM Form:** `reference_and_gate` | **Core Package:** `uiux_core`

### Use Cases

- **Use Case 1:** Look up interaction pattern guidance files (`patterns/index.json` + `patterns/guidance/*.md`) before building UI components.
- **Use Case 2:** Run failing accessibility gates (`touch_targets`, `keyboard`, `reduced_motion`) and inventory design tokens/components from declared roots read-only in place, sealed into `uiuxb:<sha256>` and exported to `harness-knowledge-graph` via `kg_triples/1`.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Pattern Reference Lookup** | Load and validate patterns/index.json strictly as inert JSON data and resolve guidance markdown | `pattern_library` | Schema validated, zero disallowed keys, guidance paths confined |
| **Stage 2: Accessibility Gates** | Evaluate touch-target, keyboard, and reduced-motion checks as failing gates | `a11y_gate_report` | Every violation reported with structured code and gate_passed verdict |
| **Stage 3: Declared-Root Inventory** | Scan declared roots read-only in place for design tokens and components under budgets | `design_inventory` | No escaping symlinks, secret-like token values redacted, SHA-256 digests attached |
| **Stage 4: Bundle & KG Handoff** | Seal uiuxb:<sha256> bundle and export uiux_core.kg_triples/1 for fleet composition | `kg_triples/1` | Bundle digest and typed kg_triples/1 output verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/default_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `run-pipeline` | `python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py run-pipeline` | Execute end-to-end UI/UX pipeline and emit sealed uiuxb:<sha256> bundle. |
| `list-patterns` | `python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py list-patterns` | Search the inert JSON interaction pattern index. |
| `lookup-pattern` | `python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py lookup-pattern` | Fetch pattern metadata and markdown guidance by pattern ID. |
| `check-a11y` | `python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py check-a11y` | Run touch-target, keyboard, and reduced-motion accessibility gates. |
| `inventory-roots` | `python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py inventory-roots` | Scan declared roots read-only in place for design tokens and components. |
| `inspect-bundle` | `python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py inspect-bundle` | Verify uiuxb:<sha256> bundle integrity across sealed envelopes. |
| `kg-export` | `python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py kg-export` | Project verified UI/UX bundle into uiux_core.kg_triples/1. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse `harness-ui-ux` pattern, accessibility gate, and design-token findings into Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Validate `harness-ui-ux` provenance triples with formal ontology rules |

## Anti-Patterns

- **Do NOT use for `gradio_streaming_desktop_ax`** — Gradio DAG validation, streaming SSE/CORS audits, HyperFrames timelines, or desktop AX trees (use harness-interface-studio) (Delegate to `harness-interface-studio`)
- **Do NOT use for `k8s_rbac_drift`** — Kubernetes RBAC or cluster drift auditing (use harness-cloud-k8s) (Delegate to `harness-cloud-k8s`)
- **Do NOT use for `electronics_mna_pcb`** — Electronics circuit MNA simulation or PCB DFM auditing (use harness-electronics-lab) (Delegate to `harness-electronics-lab`)

## Mandatory Invariants Checklist

- [ ] **Pure-Stdlib Core Seam**: Keep _tools/uiux_core and ui_ux_cli.py strictly Python stdlib with zero third-party or harness.* imports.
- [ ] **Pattern Index Data Only**: Parse patterns/index.json strictly with json.loads and reject disallowed executable keys or path escapes.
- [ ] **Failing Accessibility Gates**: check-a11y --gate must exit non-zero when touch-target, keyboard, or reduced-motion checks fail.
- [ ] **Read-Only Declared Roots**: Inventory only declared roots in place without writes, copies, or escaping symlinks.
