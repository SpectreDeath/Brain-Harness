# ML Ops, Neural Calculus, Sparse TopK, Survival & Model Sizing Harness (`harness-ml-ops`)

## Mission

Construct and verify matrix-calculus ML pipelines cleanly: dense MLP forward/backward propagation with finite-difference grad checks, DeepSeek Sparse Attention (DSA) TopK block bounds, Kaplan-Meier/Cox PH survival estimation, dataset shard planning, and VRAM/FLOPs model tier routing.

## Use Cases

- **Use Case 1:** Compute analytical and numerical gradients for MLP blocks, validate Xavier/He initializations, and seal loss/grad norms into ev:<sha256>.
- **Use Case 2:** Estimate DeepSelect TopK block bounds, Kaplan-Meier censored survival curves, Arrow/Parquet dataset shard budgets, and model VRAM/compute tier plans packed into mlopb:<sha256> and kg_triples/1.

## Out of Scope

- Do NOT use for UI React/Gradio component trees or headless DOM primitives (use harness-interface-studio)
- Do NOT use for ELF/PE binary disassembly or YARA malware analysis (use harness-reverse-engineering)
- Do NOT use for Kubernetes cluster RBAC drift or Helm chart auditing (use harness-cloud-k8s)

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `26aaa8f` |
| Spawn ID | `spawn-harness-ml-ops-1` |
| Graph Source | `brain-harness-unspawned-cluster (skills=6)` |
| ICM Form | `pipeline` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-ml-ops validate
harness dock run harness-ml-ops audit-docs
harness dock run harness-ml-ops icm-audit
harness dock run harness-ml-ops icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `neural-network-from-scratch` | [SKILL.md](.agents/skills/neural-network-from-scratch/SKILL.md) | [CARD.md](.agents/skills/neural-network-from-scratch/CARD.md) |
| `deepselect-topk-optimizer` | [SKILL.md](.agents/skills/deepselect-topk-optimizer/SKILL.md) | [CARD.md](.agents/skills/deepselect-topk-optimizer/CARD.md) |
| `survival-analysis` | [SKILL.md](.agents/skills/survival-analysis/SKILL.md) | [CARD.md](.agents/skills/survival-analysis/CARD.md) |
| `hf-datasets-engineer` | [SKILL.md](.agents/skills/hf-datasets-engineer/SKILL.md) | [CARD.md](.agents/skills/hf-datasets-engineer/CARD.md) |
| `compute-model-assessor` | [SKILL.md](.agents/skills/compute-model-assessor/SKILL.md) | [CARD.md](.agents/skills/compute-model-assessor/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_20260831_sme_02` | Agentic Neural Network (ANN) Textual Backpropagation & Momentum Smoothing | `agent_orchestration` | `VERIFIED` |
| `ki_deepselect_cluster_partitioning` | Threadblock Cluster Multi-SM Sequence Partitioning for Wave-Quantization Resilience | `scientific_computing` | `VERIFIED` |
| `ki_self_20260831_03` | 4-Stage Candidate Block Validation for Textual Backprop Loops | `developer_experience` | `VERIFIED` |
| `ki-hf-datasets-arrow-streaming` | PyArrow Memory-Mapped Zero-Copy Execution, Lazy Generator Streaming & xxhash Deterministic Caching in Hugging Face Datasets | `data_engineering` | `VERIFIED` |
| `ki_20261110_google_research_gnn_and_scientific_ml` | Graph-Native Program Representations & Differentiable Scientific ML | `machine_learning` | `VERIFIED` |
| `ki_google_research_scann_anisotropic_vq` | Google Research ScaNN: Three-Phase Vector Search, Anisotropic Quantization & SOAR Overretrieval | `data_engineering` | `VERIFIED` |
