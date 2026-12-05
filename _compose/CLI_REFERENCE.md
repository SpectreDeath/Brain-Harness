# CLI Reference — `_compose/compose_cli.py`

Entrypoint: `python _compose/compose_cli.py`

## Subcommands

- `build-catalog [-o catalog.json]` — discover all 22 `harness-*` packages, verify CLI/fixture entrypoints, and build deterministic `compose_core.catalog/1`.
- `route "<query>" [--top 5]` — rank matching harnesses using mission, tools, domain tags, and out-of-scope penalties, plus show direct snap-together edges.
- `list-connections [--from HARNESS] [--to HARNESS] [--port PORT]` — list typed `from -> to (port)` snap-together edges.
- `validate-recipe <recipe.json>` — verify step references, port compatibility, and Kahn topological ordering.
- `run <recipe.json> [--run-dir DIR] [--dry-run] [--detail summary|complete] [-o receipt.json]` — execute a recipe across isolated harness subprocesses.
- `inspect-receipt <receipt.json>` — verify `compb:<sha256>` integrity checksum on a saved run receipt.
