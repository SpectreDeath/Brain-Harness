# UI/UX Pattern Library, Accessibility Gates & Design-Token Inventory Harness (`harness-ui-ux`)

## Mission

Provide a pure-stdlib UI/UX interaction pattern reference library (data parsed, never executed), failing accessibility gates (touch targets, keyboard, reduced motion), and read-only in-place design-token/component inventory from declared roots.

## Use Cases

- **Use Case 1:** Look up interaction pattern guidance files (`patterns/index.json` + `patterns/guidance/*.md`) before building UI components.
- **Use Case 2:** Run failing accessibility gates (`touch_targets`, `keyboard`, `reduced_motion`) and inventory design tokens/components from declared roots read-only in place, sealed into `uiuxb:<sha256>` and exported to `harness-knowledge-graph` via `kg_triples/1`.

## Out of Scope

- Do NOT use for Gradio DAG validation, streaming SSE/CORS audits, HyperFrames timelines, or desktop AX trees (use harness-interface-studio)
- Do NOT use for Kubernetes RBAC or cluster drift auditing (use harness-cloud-k8s)
- Do NOT use for Electronics circuit MNA simulation or PCB DFM auditing (use harness-electronics-lab)

## Lineage

| Field | Value |
|---|---|
| Spawn ID | `spawn-harness-ui-ux-1` |
| ICM Form | `reference_and_gate` |
| Dependencies | Python 3.11+ stdlib only (zero new dependencies) |

## Quick Start

Run standalone CLI, doc verification, and tests from this harness directory:

```powershell
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py run-pipeline fixtures/default_manifest.json --detail complete
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py check-a11y fixtures/a11y_pass_sample.json --gate
python _tools/audit_docs.py
python -m pytest -q tests
```

Deep references: [CONTEXT.md](CONTEXT.md), [Worked Use Cases](docs/USE_CASES.md), [Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md), [CLI Reference](docs/CLI_REFERENCE.md).

## Skills

- `ui-ux-pattern-architect`: [.agents/skills/ui-ux-pattern-architect/SKILL.md](.agents/skills/ui-ux-pattern-architect/SKILL.md)
