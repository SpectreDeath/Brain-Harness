---
schema: "harness_card/1"
name: "harness-ml-ops"
domain: "machine_learning"
icm_form: "pipeline"
version: "1.0.0"
cli: ".agents/skills/neural-network-from-scratch/scripts/mlops_cli.py"
capabilities: ["neural_backprop_calculus", "sparse_topk_optimization", "survival_censoring_analysis", "dataset_shard_planning", "compute_model_sizing", "ml_bundle_kg_projection"]
requires_ports: ["records/1", "json/any"]
provides_ports: ["pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-cloud-k8s", "harness-interface-studio", "harness-reverse-engineering"]
invariants: ["Pure-Stdlib Core Seam", "SHA-256 Content-Digest Provenance"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-ml-ops                                                                                                                                                                                                                                                                                │
│ Category: machine_learning                                                                                                                                                                                                                                                                           │
│ Version: 1.0.0                                                                                                                                                                                                                                                                                       │
│ Invocation: python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py                                                                                                                                                                                                                   │
│ Triggers: "ml", "mlp", "backprop", "gradient", "topk", "deepselect", "survival", "kaplan-meier"                                                                                                                                                                                                      │
│ Requires: "records/1", "json/any"                                                                                                                                                                                                                                                                    │
│ Provides: "pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"                                                                                                                                                                                                                              │
│ Target: Construct and verify matrix-calculus ML pipelines cleanly: dense MLP forward/backward propagation with finite-difference grad checks, DeepSeek Sparse Attention (DSA) TopK block bounds, Kaplan-Meier/Cox PH survival estimation, dataset shard planning, and VRAM/FLOPs model tier routing. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# ML Ops, Neural Calculus, Sparse TopK, Survival & Model Sizing Harness (`harness-ml-ops`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Construct and verify matrix-calculus ML pipelines cleanly: dense MLP forward/backward propagation with finite-difference grad checks, DeepSeek Sparse Attention (DSA) TopK block bounds, Kaplan-Meier/Cox PH survival estimation, dataset shard planning, and VRAM/FLOPs model tier routing.
- **Epistemic Stance:** Math and numerical gradient checks first: never guess gradient norms, censoring counts, or VRAM footprints; seal every stage into ev:<sha256> and mlopb:<sha256>.
- **ICM Form:** `pipeline` | **Core Package:** `mlops_core`

### Use Cases

- **Use Case 1:** Compute analytical and numerical gradients for MLP blocks, validate Xavier/He initializations, and seal loss/grad norms into ev:<sha256>.
- **Use Case 2:** Estimate DeepSelect TopK block bounds, Kaplan-Meier censored survival curves, Arrow/Parquet dataset shard budgets, and model VRAM/compute tier plans packed into mlopb:<sha256> and kg_triples/1.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Intake & Validate** | Validate bounded JSON inputs against `harness-ml-ops` contract limits | `validated_manifest` | Inputs validated under strict byte and count budgets |
| **Stage 2: Domain Analysis** | Execute pure-stdlib `mlops_core` domain evaluators for `machine_learning` | `domain_findings` | All analytical checks computed without ungrounded fabrication |
| **Stage 3: Safety & Boundary Gate** | Enforce non-mutation, secret redaction, and domain scope boundaries | `sealed_envelopes` | Zero redaction leaks and every envelope sealed with ev:<sha256> |
| **Stage 4: Bundle & KG Handoff** | Pack bundle/2 and emit typed kg_triples/1 for fleet composition | `kg_triples/1` | Bundle digest and typed output ports verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/default_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `run-pipeline` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py run-pipeline` | Execute end-to-end ML Ops pipeline and emit sealed mlopsb:<sha256> bundle and kg_triples/1. |
| `eval-mlp` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py eval-mlp` | Compute MLP analytical backprop and central finite-difference gradient check. |
| `topk-bounds` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py topk-bounds` | Compute DeepSeek Sparse Attention (DSA) TopK harmonic bounds and dispatch plan. |
| `eval-survival` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py eval-survival` | Fit Kaplan-Meier survival curves and two-group log-rank test over censored data. |
| `plan-dataset` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py plan-dataset` | Plan dataset shards, deterministic hash splits, and duplicate leakage checks. |
| `assess-compute` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py assess-compute` | Estimate weights, KV cache, and optimizer VRAM footprint and route thinking tier. |
| `spec-governor` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py spec-governor` | Evaluate adaptive speculative decoding cost/acceptance governor and optimal verify length. |
| `kv-offload` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py kv-offload` | Size worst-case per-rank pinned host KV pools and check MoE expert-union offload breakevens. |
| `inspect-bundle` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py inspect-bundle` | Verify mlopsb:<sha256> bundle integrity across sealed envelopes. |
| `kg-export` | `python .agents/skills/neural-network-from-scratch/scripts/mlops_cli.py kg-export` | Project verified ML Ops bundle into mlops_core.kg_triples/1. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse `harness-ml-ops` findings into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit `harness-ml-ops` provenance triples with formal ontology rules |

## Anti-Patterns

- **Do NOT use for `ui_interface_primitives`** — UI React/Gradio component trees or headless DOM primitives (use harness-interface-studio) (Delegate to `harness-interface-studio`)
- **Do NOT use for `binary_disassembly`** — ELF/PE binary disassembly or YARA malware analysis (use harness-reverse-engineering) (Delegate to `harness-reverse-engineering`)
- **Do NOT use for `k8s_drift_audit`** — Kubernetes cluster RBAC drift or Helm chart auditing (use harness-cloud-k8s) (Delegate to `harness-cloud-k8s`)

## Mandatory Invariants Checklist

- [ ] **Pure-Stdlib Core Seam**: Keep _tools/mlops_core purely Python stdlib with zero third-party or harness.* imports.
- [ ] **SHA-256 Content-Digest Provenance**: Seal every analytical output into ev:<sha256> and bundle/2 digests before export.
