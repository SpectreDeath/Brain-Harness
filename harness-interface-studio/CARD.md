---
schema: "harness_card/1"
name: "harness-interface-studio"
domain: "interface_engineering"
icm_form: "system_map"
version: "1.0.0"
cli: ".agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py"
capabilities: ["ui_primitive_aria_audit", "webmcp_bridge_guard", "gradio_dag_validation", "streaming_sse_cors_audit", "hyperframes_timeline_compiler", "desktop_ax_tree_routing"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-cloud-k8s", "harness-electronics-lab", "harness-ml-ops"]
invariants: ["Pure-Stdlib Core Seam", "SHA-256 Content-Digest Provenance"]
---

```ascii
┌───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-interface-studio                                                                                                                                                                                                                                                       │
│ Category: interface_engineering                                                                                                                                                                                                                                                       │
│ Version: 1.0.0                                                                                                                                                                                                                                                                        │
│ Invocation: python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py                                                                                                                                                                                                │
│ Triggers: "ui", "aria", "ssr", "rtl", "webmcp", "gradio", "streaming", "cors"                                                                                                                                                                                                         │
│ Requires: "json/any"                                                                                                                                                                                                                                                                  │
│ Provides: "pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"                                                                                                                                                                                                               │
│ Target: Design and audit zero-dependency headless UI behavior primitives, WAI-ARIA/SSR/RTL tri-modal contracts, Gradio Blocks reactive DAG topologies, Vercel/Gemini streaming endpoints & CORS guards, HyperFrames motion timelines, and cross-platform desktop accessibility trees. │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# UI Behavior Primitives, Reactive AI Interfaces, Streaming & Desktop Accessibility Harness (`harness-interface-studio`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Design and audit zero-dependency headless UI behavior primitives, WAI-ARIA/SSR/RTL tri-modal contracts, Gradio Blocks reactive DAG topologies, Vercel/Gemini streaming endpoints & CORS guards, HyperFrames motion timelines, and cross-platform desktop accessibility trees.
- **Epistemic Stance:** Deterministic UI contracts first: verify controlled/default exclusivity, zero SSR globals, acyclic Blocks DAGs, bounded confirm prompts, and seal every verdict into ev:<sha256> and ifcb:<sha256>.
- **ICM Form:** `system_map` | **Core Package:** `iface_core`

### Use Cases

- **Use Case 1:** Audit headless primitive slots (controlled vs default collisions, live keys, WebMCP redaction/confirmation guards) and tri-modal WAI-ARIA/SSR/RTL contracts.
- **Use Case 2:** Validate Gradio reactive Blocks DAGs without global state leaks, audit Gemini/Vercel SSE/CORS routes, compile HyperFrames 16:9 GSAP timelines, and verify desktop accessibility refs sealed into ifcb:<sha256>.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Intake & Validate** | Validate bounded JSON inputs against `harness-interface-studio` contract limits | `validated_manifest` | Inputs validated under strict byte and count budgets |
| **Stage 2: Domain Analysis** | Execute pure-stdlib `iface_core` domain evaluators for `interface_engineering` | `domain_findings` | All analytical checks computed without ungrounded fabrication |
| **Stage 3: Safety & Boundary Gate** | Enforce non-mutation, secret redaction, and domain scope boundaries | `sealed_envelopes` | Zero redaction leaks and every envelope sealed with ev:<sha256> |
| **Stage 4: Bundle & KG Handoff** | Pack bundle/2 and emit typed kg_triples/1 for fleet composition | `kg_triples/1` | Bundle digest and typed output ports verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/default_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `run-pipeline` | `python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py run-pipeline` | Execute end-to-end Interface Studio pipeline and emit sealed ifaceb:<sha256> bundle. |
| `audit-primitive` | `python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py audit-primitive` | Audit headless UI primitive WAI-ARIA/SSR/RTL & WebMCP boundary invariants. |
| `audit-gradio` | `python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py audit-gradio` | Validate Gradio Blocks reactive DAG acyclicity and session state isolation. |
| `audit-stream` | `python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py audit-stream` | Audit Gemini/Vercel SSE streaming route, CORS allowlist, and key isolation. |
| `compile-timeline` | `python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py compile-timeline` | Validate HyperFrames 16:9 GSAP storyboard durations and compile frame cursor. |
| `route-desktop` | `python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py route-desktop` | Allocate qualified @snap:eN accessibility refs and redact secret controls. |
| `inspect-bundle` | `python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py inspect-bundle` | Verify ifaceb:<sha256> bundle integrity across sealed envelopes. |
| `kg-export` | `python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py kg-export` | Project verified Interface Studio bundle into iface_core.kg_triples/1. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse `harness-interface-studio` findings into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit `harness-interface-studio` provenance triples with formal ontology rules |

## Anti-Patterns

- **Do NOT use for `ml_backprop_survival`** — Neural backpropagation calculus, Cox survival models, or DeepSelect TopK kernels (use harness-ml-ops) (Delegate to `harness-ml-ops`)
- **Do NOT use for `electronics_mna_pcb`** — Electronics circuit MNA simulation or PCB DFM auditing (use harness-electronics-lab) (Delegate to `harness-electronics-lab`)
- **Do NOT use for `k8s_rbac_drift`** — Kubernetes RBAC or passive OSINT network recon (use harness-cloud-k8s or harness-osint) (Delegate to `harness-cloud-k8s`)

## Mandatory Invariants Checklist

- [ ] **Pure-Stdlib Core Seam**: Keep _tools/iface_core purely Python stdlib with zero third-party or harness.* imports.
- [ ] **SHA-256 Content-Digest Provenance**: Seal every analytical output into ev:<sha256> and bundle/2 digests before export.
