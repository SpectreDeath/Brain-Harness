---
name: ui-ux-pattern-architect
description: Pure-stdlib UI/UX pattern library lookup, failing accessibility gates (touch targets, keyboard, reduced motion), and read-only declared-root design-token/component inventory.
---

# UI/UX Pattern Architect

Look up interaction pattern guidance before building UI, run failing accessibility gates (`check-a11y --gate`), and inventory design tokens/components from declared roots read-only in place.

## Commands

```powershell
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py list-patterns
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py lookup-pattern dialog
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py check-a11y fixtures/a11y_pass_sample.json --gate
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py run-pipeline fixtures/default_manifest.json --detail complete
```
