---
title: Don't Train the Model, Evolve the Harness (Meta-Harness + LAB Ingestion)
status: verified
description: Distilled findings from Alejandro AO video yZS9o1nhwBw, Joel Niklaus LAB harness-optimization whitepaper, and Meta-Harness (arXiv:2603.28052).
---

# Don't Train the Model, Evolve the Harness

## Primary Sources
- **Video:** Alejandro AO — *Don't Train the Model, Evolve the Harness* (`https://youtu.be/yZS9o1nhwBw`, 404 timed cues in [yZS9o1nhwBw_evolve_the_harness.vtt](../sources/raw/yZS9o1nhwBw_evolve_the_harness.vtt))
- **Primary Study:** Joel Niklaus — *Don't Train the Model, Evolve the Harness* ([joel_niklaus_evolve_the_harness.md](../sources/raw/joel_niklaus_evolve_the_harness.md), `https://huggingface.co/spaces/joelniklaus/harness-optimization`)
- **Framework Whitepaper:** Lee et al. — *Meta-Harness: End-to-End Optimization of Model Harnesses* ([meta_harness_2603_28052.md](../sources/raw/meta_harness_2603_28052.md), `https://arxiv.org/abs/2603.28052`)

## Key Findings (Verbatim & Whitepaper Grounded)
1. **Zero Weight Updates:** Automated harness optimization freezes model weights completely and searches over wrapper code, tool definitions, prompts, and output gates. On Harvey's Legal Agent Benchmark (LAB), `deepseek-ai/DeepSeek-V4-Pro` improved from `0% -> 5.0%` all-pass (`63.4% -> 80.1%` pooled criterion pass) on the 100-task held-out test set.
2. **Mismanaged Geniuses Hypothesis:** With identical model weights and judge on LAB held-out test, different open wrappers scored `3.5%` (`mini-swe-agent`), `23.2%` (`Goose`), `45.4%` (`Pi`), `63.4%` (vanilla LAB), up to `80.1%` (evolved frontier).
3. **Filesystem Experience over Lossy Summaries (`arXiv:2603.28052`):** Meta-Harness gives a coding-agent proposer direct filesystem access to prior candidate code, scores, and up to 10M tokens/iter of raw execution traces, beating hand-engineered baselines on online classification (`+7.7` pts over ACE with `4x` fewer tokens), IMO retrieval math (`+4.7` pts across 5 held-out models), and TerminalBench-2 (`76.4%` Opus 4.6, `#1` Haiku 4.5 at `37.6%`).
4. **Code Mechanisms Beat & Out-Transfer Prompts:** `5` of the top `6` discovered LAB mechanisms were deterministic code (`deliverable_landing_gate`, `deliverable_reassembly_gate`, `matter_audit_allwork`, `toolcall_json_repair`). Code robustness transferred across model families (`Nemotron-3 Ultra`, `DeepSeek V4 Flash`), whereas DeepSeek prompt playbooks did not transfer across families.

## Ingested Artifacts
- Packed Lit Bundle (`lit_core.bundle/2`): [evolve_harness_lit_bundle.json](../sources/raw/evolve_harness_lit_bundle.json) (`litb:bfbf46e8f883d358346a437fe4eec51230f57491073ef94056eac15ba05ef484`, `8/8` claims `VERIFIED`)
- Vault Knowledge Item: `ki_evolve_the_harness_20261209` under `.harness/knowledge/ki_evolve_the_harness_20261209/`
