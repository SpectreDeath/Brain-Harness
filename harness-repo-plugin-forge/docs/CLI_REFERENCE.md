# CLI Reference — `rpf_cli.py`

Entrypoint: `.agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py`

## Subcommands

- `run-pipeline <manifest> [--detail auto|summary|complete] [-o FILE]` — execute 4-axis audit, plugin contract check, bridge pruning, and pack `rpf_core.bundle/2`.
- `audit-repo <repo_dir>` — score repository across 4 axes while pruning noise subtrees.
- `validate-plugin <plugin_json>` — verify `ServiceKey` declarations and zero-fork boundary constraints.
- `prune-bridge <bridge_json>` — filter noisy external/test paths from candidate bridge trajectories.
- `inspect-bundle <bundle_file>` — verify `rpf_core.bundle/2` and nested `ev:<sha256>` checksums.
- `kg-export <bundle_file>` — emit `rpf_core.kg_triples/1` triples for downstream KG fusion.
