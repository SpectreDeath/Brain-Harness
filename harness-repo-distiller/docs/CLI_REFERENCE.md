# CLI Reference — `distill_cli.py`

Entrypoint: `.agents/skills/repo-triad-forge/scripts/distill_cli.py`

## Subcommands

- `run-pipeline <manifest> [--detail auto|summary|complete] [-o FILE]` — verify verbatim quotes, harvest trajectory motifs, stage dual KI, and pack `distill_core.bundle/2`.
- `verify-quotes <raw_dir> --quotes-json FILE` — check verbatim excerpt alignment against raw captured files.
- `harvest-trajectory <trajectory_json>` — extract overlapping action motifs and recovery counts.
- `stage-ki <ki_spec_json> [--verified]` — render reviewed dual-file KI (`.md` + `.meta.json`) payloads (defaults to `PENDING_REVIEW`).
- `inspect-bundle <bundle_file>` — verify `distill_core.bundle/2` and nested `ev:<sha256>` checksums.
- `kg-export <bundle_file>` — emit `distill_core.kg_triples/1` triples for downstream KG fusion.
