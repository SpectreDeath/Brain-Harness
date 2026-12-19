# CLI Reference — `mind_cli.py`

Entrypoint: `.agents/skills/mind-reader/scripts/mind_cli.py`

## Subcommands

- `run-pipeline <manifest> [--detail auto|summary|complete] [-o FILE]` — run read-only sandbox salvage, timeline mining, Questio gate verification, and pack `mind_core.bundle/2`.
- `salvage-sandbox <sandbox_dir>` — inventory reusable scripts/notes and quarantine secret patterns.
- `mine-conversations <CONVERSATIONS_DIR>` — reflect read-only on an Antigravity conversations directory (`.db` SQLite WAL + `.pb`).
- `mine-timeline <timeline_json>` — sort brain/plan evolution events deterministically.
- `questio-gate <questio_json>` — validate dialectical reflection completeness before mutation.
- `inspect-bundle <bundle_file>` — verify `mind_core.bundle/2` and nested `ev:<sha256>` checksums.
- `kg-export <bundle_file>` — emit `mind_core.kg_triples/1` triples for downstream KG fusion.
