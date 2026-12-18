# UI Behavior Primitives, Reactive AI Interfaces, Streaming & Desktop Accessibility Harness (`harness-interface-studio`)

## Mission

Design and audit zero-dependency headless UI behavior primitives, WAI-ARIA/SSR/RTL tri-modal contracts, Gradio Blocks reactive DAG topologies, Vercel/Gemini streaming endpoints & CORS guards, HyperFrames motion timelines, and cross-platform desktop accessibility trees.

## Use Cases

- **Use Case 1:** Audit headless primitive slots (controlled vs default collisions, live keys, WebMCP redaction/confirmation guards) and tri-modal WAI-ARIA/SSR/RTL contracts.
- **Use Case 2:** Validate Gradio reactive Blocks DAGs without global state leaks, audit Gemini/Vercel SSE/CORS routes, compile HyperFrames 16:9 GSAP timelines, and verify desktop accessibility refs sealed into ifcb:<sha256>.

## Out of Scope

- Do NOT use for Neural backpropagation calculus, Cox survival models, or DeepSelect TopK kernels (use harness-ml-ops)
- Do NOT use for Electronics circuit MNA simulation or PCB DFM auditing (use harness-electronics-lab)
- Do NOT use for Kubernetes RBAC or passive OSINT network recon (use harness-cloud-k8s or harness-osint)

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `26aaa8f` |
| Spawn ID | `spawn-harness-interface-studio-2` |
| Graph Source | `brain-harness-unspawned-cluster (skills=6)` |
| ICM Form | `system_map` |

## Quick Start

Run standalone CLI, doc verification, and tests from this harness directory:

```powershell
python .agents/skills/ui-behavior-primitive-architect/scripts/iface_cli.py run-pipeline fixtures/default_manifest.json --detail complete
python _tools/audit_docs.py
python -m pytest -q tests
```

Deep references: [CONTEXT.md](CONTEXT.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `ui-behavior-primitive-architect` | [SKILL.md](.agents/skills/ui-behavior-primitive-architect/SKILL.md) | [CARD.md](.agents/skills/ui-behavior-primitive-architect/CARD.md) |
| `gradio-app-architect` | [SKILL.md](.agents/skills/gradio-app-architect/SKILL.md) | [CARD.md](.agents/skills/gradio-app-architect/CARD.md) |
| `gemini-vercel-streaming-chatbot` | [SKILL.md](.agents/skills/gemini-vercel-streaming-chatbot/SKILL.md) | [CARD.md](.agents/skills/gemini-vercel-streaming-chatbot/CARD.md) |
| `hyperframes-video-architect` | [SKILL.md](.agents/skills/hyperframes-video-architect/SKILL.md) | [CARD.md](.agents/skills/hyperframes-video-architect/CARD.md) |
| `agent-desktop-operator` | [SKILL.md](.agents/skills/agent-desktop-operator/SKILL.md) | [CARD.md](.agents/skills/agent-desktop-operator/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-gradio-app-architect` | Gradio Production AI Interface Engineering (Eva J Patel / freeCodeCamp 2026) | `developer_experience` | `IMPORTED_UNVERIFIED` |
| `ki-vercel-ui-sdk-aria-ssr-rtl-verification` | Vercel UI SDK: Tri-Modal UI Verification — WAI-ARIA APG Key Checks, Clock/DOM-Isolated SSR & Mirrored RTL Parity | `software_engineering` | `IMPORTED_UNVERIFIED` |
| `ki_self_20260917_04` | Gradio Production Architecture: Decoupled Logic, Session State Isolation, Multimodal Pipelines, and Hugging Face Deployment | `developer_experience/ui` | `IMPORTED_UNVERIFIED` |
| `ki_20260830_kimi_02` | 4-Layer Isomorphic Transcript Data Engine with Granularity Subscriptions | `developer_experience` | `IMPORTED_UNVERIFIED` |
| `ki-agora-workbench-datalake-policy-object-transfer` | Agora Workbench: Data Lake Authorization Scope Enforcement & Bounded v2 Streaming Object Transfer | `agent_orchestration` | `IMPORTED_UNVERIFIED` |
| `ki-vercel-ui-sdk-agent-webmcp-bridge` | Vercel UI SDK: Agent Bridge (snapshot/act/query), Retired-Ref Hysteresis, Guarded DOM Marks & WebMCP Tools | `agent_orchestration` | `IMPORTED_UNVERIFIED` |
