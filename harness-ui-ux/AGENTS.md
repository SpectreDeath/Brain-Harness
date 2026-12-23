# harness-ui-ux

UI/UX Pattern Reference Library, Failing Accessibility Gates & Declared-Root Design-Token/Component Inventory (`domain=ui_ux_design_systems`, ICM form: `reference_and_gate`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- CLI Reference: [docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (1)
- `ui-ux-pattern-architect`: [.agents/skills/ui-ux-pattern-architect/SKILL.md](.agents/skills/ui-ux-pattern-architect/SKILL.md)

## Domain Rules
- Parse `patterns/index.json` strictly as inert JSON data; never execute code from pattern metadata.
- Keep `check-a11y --gate` capable of failing non-zero on touch-target, keyboard, or reduced-motion violations.
- Scan only declared roots read-only in place; reject escaping symlinks and redact secret-like token values.
- Keep `_tools/uiux_core` and `ui_ux_cli.py` 100% Python stdlib only.
