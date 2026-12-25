# CLI Reference — `_compose/compose_cli.py`

Entrypoint: `python _compose/compose_cli.py`

## Subcommands

- `build-catalog [-o catalog.json]` — discover all 29 `harness-*` packages, verify CLI/fixture entrypoints, and build deterministic `compose_core.catalog/1`.
- `route "<query>" [--top 5]` — rank matching harnesses using mission, tools, domain tags, and out-of-scope penalties, plus show direct snap-together edges.
- `list-connections [--from HARNESS] [--to HARNESS] [--port PORT]` — list typed `from -> to (port)` snap-together edges.
- `validate-recipe <recipe.json>` — verify step references, port compatibility, and Kahn topological ordering.
- `check-effects <recipe.json> [--strict|--no-strict] [--surface prod|test]` — audit step `needs{services}`/`fails{errors}` effect declarations (blood-effects checker), refuse undeclared effects in strict mode and fake overrides on `prod`, and report missing `fails` as `unknown` (`absence_claimable: false`).
- `run <recipe.json> [--run-dir DIR] [--dry-run] [--scrub-secrets] [--detail summary|complete] [--record-memory] [--memory-file PATH] [-o receipt.json]` — execute a recipe across isolated harness subprocesses (with optional `*KEY*`/`*SECRET*`/`*TOKEN*` env scrubbing, and optional recording of the episode into `cards/snap_memory.json`).
- `inspect-receipt <receipt.json> [--run-dir DIR]` — verify `compb:<sha256>` integrity checksum and on-disk step artifacts on a saved run receipt.
- `microkernel-check [--harness NAME]` — validate `harness-*/microkernel.json` contracts, task loops, ports, and boundary delegations.
- `build-cards [--verify]` — compile all 29 `Rule-37` `CARD.md` files + root `cards/harness-*.md` mirrors and `cards/_index.md` (or verify SHA-256 parity).
- `build-landscape [--seed-memory]` — compile `cards/landscape_graph.json`, `cards/landscape.dialog`, and `cards/landscape_graph.cypher` (optionally seeding `cards/snap_memory.json`).
- `build-fts-index [--db PATH]` — build the SQLite FTS5 BM25 catalog index (`.compose_state/catalog.sqlite`) across all 29 harnesses.
- `search-fts "<query>" [--top 5] [--db PATH]` — query the SQLite FTS5 catalog index with field weights.
- `verify-fts-parity [--db PATH]` — verify SQLite FTS5 index parity against `catalog.json` and live microkernels.
- `decide "<query>" [--strategy md_grep|md_bm25|onto_graph_decision|onto_graph_memory] [--emit-recipe] [--disable-taxonomy] [--disable-inhibitory] [--disable-memory] [--half-life 14.0]` — synthesize harnesses, pruned boundaries, bridges, and executable recipes.
- `experiment "<query>" [--top 3] [--execute] [--record-memory] [--memory-file PATH] [--run-dir DIR]` — side-by-side microscope comparing all 4 strategies on any prompt (with optional live recipe execution).
- `record-episode --query "<q>" --chain h1,h2 [--ports p1] [--tags t1] [--outcome ok|fail]` — log an execution episode to `cards/snap_memory.json`.
- `benchmark-landscape [--scenarios PATH] [--strategies CSV] [--disable-inhibitory] [--disable-taxonomy] [--disable-memory] [--execute-recipes] [--html PATH] [-o report.json]` — run the 35-scenario A/B/C/D evaluation & feature ablations (plus optional live recipe execution verification).
- `audit-recipes [--stale-days 30.0] [--dup-threshold 0.80] [--fail-on-broken]` — audit all `recipes/*.json` for DAG validity, standardized `meta` schema coverage, fixture existence, freshness (`FRESH`/`AGING`/`STALE`/`BROKEN`), duplication, and unpromoted Snap Memory candidates.
- `refresh-recipes [--recipe ID]... [--dry-run] [--record-memory]` — execute recipes cleanly, verify `compb:<sha256>` receipts, and stamp fresh `meta.last_verified_utc` / `meta.last_receipt_id` headers.
- `promote-episode <episode_id> [--recipe-id ID] [--tier experimental|canonical|mission] [--force]` — synthesize a verified Snap Memory episode into a deduplicated, schema-valid recipe JSON file.
- `inspect-settings` — display active resolved runtime settings and budgets from environment/config defaults.
- `test-fleet [--harness NAME]` — execute standalone pytest suites across one or all 29 harnesses.
- `dashboard [--host 127.0.0.1] [--port 8765] [--approval-store PATH] [--no-open]` — launch the 8-tab localhost testing dashboard (`http://127.0.0.1:8765`) for benchmarks, prompt microscope, pytest suites, card/graph exploration, snap memory, stylometry, **Snap Studio & 5-Check Ontology Triage** (`GET /api/recipes/audit`, `POST /api/studio/synthesize-run` + SVG DAG viewer & deduplication hints), and the persisted **Human Approval Inbox** (`POST /api/approvals/submit`, `/api/approvals/decide`).
- `watch-roots [--connections PATH] [--state-file PATH] [--receipt PATH]... [--purge-removed]` — poll declared external roots (CDC-lite) and flag affected receipts `STALE`; exits `2` on root errors/quarantined, `1` on truncated/changed/removed-unpurged/stale/unknown, `0` when all clean.
- `check-root-freshness <RECEIPT_FILE> [--connections PATH]` — check whether a receipt remains `FRESH` against live declared roots; exits `0` only on `FRESH`, `1` on `STALE`/`UNKNOWN`, `2` on malformed registry/receipt.
