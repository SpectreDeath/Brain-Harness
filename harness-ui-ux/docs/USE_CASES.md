# Worked Use Cases (`harness-ui-ux`)

## 1. Pre-Build Pattern Lookup
Agents inspect interaction pattern guidance before implementing UI controls:
```powershell
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py list-patterns --category overlay
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py lookup-pattern dialog
```

## 2. Failing Accessibility Gates
Validate touch targets (24px AA / 44px `--strict`), keyboard interaction, and reduced-motion compliance:
```powershell
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py check-a11y fixtures/a11y_pass_sample.json --gate
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py check-a11y fixtures/a11y_pass_sample.json --strict --gate
```
The second invocation exits with status `1` because `inline-help` is `28x28px` (< `44px`).

## 3. Declared-Root Design-Token & Component Inventory
Scan declared roots read-only in place and emit SHA-256-provenanced tokens and components:
```powershell
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py inventory-roots fixtures/default_manifest.json
```

## 4. Pipeline & Knowledge Graph Handoff
```powershell
python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py run-pipeline fixtures/default_manifest.json --detail complete
```
Exports `uiuxb:<sha256>` (`bundle/2`) and `uiux_core.kg_triples/1` for fusion into `harness-knowledge-graph`.
