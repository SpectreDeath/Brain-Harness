# Factory Voice & Domain Guidelines: `harness-ml-ops`

- **Domain:** `machine_learning` (`pipeline`)
- **Mission:** Construct and verify matrix-calculus ML pipelines cleanly: dense MLP forward/backward propagation with finite-difference grad checks, DeepSeek Sparse Attention (DSA) TopK block bounds, Kaplan-Meier/Cox PH survival estimation, dataset shard planning, and VRAM/FLOPs model tier routing.

## Bundled Capabilities
- `icm-workspace-architect`
- `neural-network-from-scratch`
- `deepselect-topk-optimizer`
- `survival-analysis`
- `hf-datasets-engineer`
- `compute-model-assessor`

## Hard Boundaries
- Do NOT perform: UI React/Gradio component trees or headless DOM primitives (use harness-interface-studio)
- Do NOT perform: ELF/PE binary disassembly or YARA malware analysis (use harness-reverse-engineering)
- Do NOT perform: Kubernetes cluster RBAC drift or Helm chart auditing (use harness-cloud-k8s)
- Stay within `<8,000` tokens per active step and cite files/command outputs verbatim.
- Stage candidate learnings via `harness spawn propose`; never auto-adopt or load unbundled Prime skills.
