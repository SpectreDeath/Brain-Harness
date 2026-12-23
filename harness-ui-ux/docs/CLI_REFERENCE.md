# harness-ui-ux CLI Reference

Entrypoint: `python .agents/skills/ui-ux-pattern-architect/scripts/ui_ux_cli.py`

| Command | Arguments | Behavior |
|---|---|---|
| `run-pipeline` | `<manifest> [--detail complete\|summary]` | Execute end-to-end UI/UX pipeline and emit sealed `uiuxb:<sha256>` bundle and `uiux_core.kg_triples/1`. |
| `list-patterns` | `[--query Q] [--category C] [--patterns-dir DIR]` | Search the inert JSON interaction pattern index. |
| `lookup-pattern` | `<pattern_id> [--patterns-dir DIR]` | Fetch pattern metadata and markdown guidance text by ID. |
| `check-a11y` | `<spec> [--strict] [--gate]` | Run touch-target, keyboard, and reduced-motion gates; exit `1` on failure when `--gate` is set. |
| `inventory-roots` | `<roots_file>` | Scan declared roots read-only in place for design tokens and components. |
| `inspect-bundle` | `<bundle>` | Verify `uiuxb:<sha256>` bundle integrity across sealed envelopes. |
| `kg-export` | `<bundle>` | Project verified UI/UX bundle into `uiux_core.kg_triples/1`. |
