---
title: Meta-Harness & Evolve-the-Harness Knowledge Graph Fusion
status: verified
description: Cross-harness knowledge graph fusing lit_core distilled literature/transcript triples with structured Meta-Harness (arXiv:2603.28052) and Harvey LAB evidence.
---

# Meta-Harness & Evolve-the-Harness Knowledge Graph

## Primary Grounding
- **Video:** `video:yt_yZS9o1nhwBw` (`https://youtu.be/yZS9o1nhwBw`) — "Don't Train the Model, Evolve the Harness"
- **Primary Paper:** `paper:joelniklaus_harness_optimization` (`https://huggingface.co/spaces/joelniklaus/harness-optimization`)
- **Framework Paper:** `paper:arxiv_2603_28052_meta_harness` (`https://arxiv.org/abs/2603.28052`)
- **Theory:** `concept:mismanaged_geniuses_hypothesis` (`https://alexzhang13.github.io/blog/2026/mgh/`)

## Fused Graph Artifacts
- **Input Triples:** [evolve_harness_triples.json](../sources/raw/evolve_harness_triples.json)
- **Fused Graph Envelope:** [evolve_harness_fused_kg.json](../sources/raw/evolve_harness_fused_kg.json)
- **Sealed Bundle (`kg_core.bundle/2`):** [evolve_harness_kg_bundle.json](../sources/raw/evolve_harness_kg_bundle.json) (`kgb:6ae88f9acaaa2acd6a8da44f4e3bcd64f97e6693014d1adfe5fac65903cc32c5`)

## Check
Run `python _tools/audit_docs.py` and `pytest -q -p no:cacheprovider`.
