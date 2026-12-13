# CLI Reference — `_compose/compose_cli.py`

Entrypoint: `python _compose/compose_cli.py`

## Subcommands

- `build-catalog [-o catalog.json]` — discover all 26 `harness-*` packages, verify CLI/fixture entrypoints, and build deterministic `compose_core.catalog/1`.
- `route "<query>" [--top 5]` — rank matching harnesses using mission, tools, domain tags, and out-of-scope penalties, plus show direct snap-together edges.
- `list-connections [--from HARNESS] [--to HARNESS] [--port PORT]` — list typed `from -> to (port)` snap-together edges.
- `validate-recipe <recipe.json>` — verify step references, port compatibility, and Kahn topological ordering.
- `run <recipe.json> [--run-dir DIR] [--dry-run] [--scrub-secrets] [--detail summary|complete] [--record-memory] [--memory-file PATH] [-o receipt.json]` — execute a recipe across isolated harness subprocesses (with optional `*KEY*`/`*SECRET*`/`*TOKEN*` env scrubbing, and optional recording of the episode into `cards/snap_memory.json`).
- `inspect-receipt <receipt.json>` — verify `compb:<sha256>` integrity checksum on a saved run receipt.
- `microkernel-check [--harness NAME]` — validate `harness-*/microkernel.json` contracts, task loops, ports, and boundary delegations.
- `build-cards [--verify]` — compile all 26 `Rule-37` `CARD.md` files + root `cards/harness-*.md` mirrors and `cards/_index.md` (or verify SHA-256 parity).
- `build-landscape [--seed-memory]` — compile `cards/landscape_graph.json`, `cards/landscape.dialog`, and `cards/landscape_graph.cypher` (optionally seeding `cards/snap_memory.json`).
- `decide "<query>" [--strategy md_grep|md_bm25|onto_graph_decision|onto_graph_memory] [--emit-recipe] [--disable-taxonomy] [--disable-inhibitory] [--disable-memory] [--half-life 14.0]` — synthesize harnesses, pruned boundaries, bridges, and executable recipes.
- `experiment "<query>" [--top 3] [--execute] [--record-memory] [--memory-file PATH] [--run-dir DIR]` — side-by-side microscope comparing all 4 strategies on any prompt (with optional live recipe execution).
- `record-episode --query "<q>" --chain h1,h2 [--ports p1] [--tags t1] [--outcome ok|fail]` — log an execution episode to `cards/snap_memory.json`.
- `benchmark-landscape [--scenarios PATH] [--strategies CSV] [--disable-inhibitory] [--disable-taxonomy] [--disable-memory] [--html PATH] [-o report.json]` — run the 34-scenario A/B/C/D evaluation & feature ablations.
- `audit-recipes [--stale-days 30.0] [--dup-threshold 0.80] [--fail-on-broken]` — audit all `recipes/*.json` for DAG validity, standardized `meta` schema coverage, fixture existence, freshness (`FRESH`/`AGING`/`STALE`/`BROKEN`), duplication, and unpromoted Snap Memory candidates.
- `refresh-recipes [--recipe ID]... [--dry-run] [--record-memory]` — execute recipes cleanly, verify `compb:<sha256>` receipts, and stamp fresh `meta.last_verified_utc` / `meta.last_receipt_id` headers.
- `promote-episode <episode_id> [--recipe-id ID] [--tier experimental|canonical|mission] [--force]` — synthesize a verified Snap Memory episode into a deduplicated, schema-valid recipe JSON file.
- `dashboard [--host 127.0.0.1] [--port 8765] [--approval-store PATH] [--no-open]` — launch the 7-tab localhost testing dashboard (`http://127.0.0.1:8765`) for benchmarks, prompt microscope, pytest suites, card/graph exploration, snap memory, **Snap Studio & 5-Check Ontology Triage** (`GET /api/recipes/audit`, `POST /api/studio/synthesize-run` + SVG DAG viewer & deduplication hints), and the persisted **Human Approval Inbox** (`POST /api/approvals/submit`, `/api/approvals/decide`).
