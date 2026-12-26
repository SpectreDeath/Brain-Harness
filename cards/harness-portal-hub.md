---
schema: "harness_card/1"
name: "harness-portal-hub"
domain: "portal_and_connectors"
icm_form: "system_map"
version: "1.0.0"
cli: ".agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py"
capabilities: ["local_and_cloud_storage_portal", "sqlite_readonly_sql_portal", "database_and_silo_connector_audit", "mcp_server_gateway_bridge", "acp_a2a_agent_handoff", "portal_registry_and_kg_projection", "kinetic_typed_action_gate", "mcp_acp_transport_audit", "session_local_mcp_fail_closed", "lazy_mcp_cli_manifest", "subprocess_env_scrubbing", "external_mcp_gateway_port", "typed_api_surface_discovery", "quota_aware_model_gateway"]
requires_ports: ["action_proposal/1", "json/any"]
provides_ports: ["pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1", "records/1", "mcp_gateway/1"]
snap_targets: ["harness-data-viz", "harness-knowledge-graph", "harness-ontology-spider", "harness-stylometry-forensics"]
delegates_to: ["harness-electronics-lab", "harness-reverse-engineering"]
invariants: ["Pure-Stdlib Core Seam", "SHA-256 Content-Digest Provenance"]
---

```ascii
┌─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-portal-hub                                                                                                                                                                                                                                                                                                                                           │
│ Category: portal_and_connectors                                                                                                                                                                                                                                                                                                                                     │
│ Version: 1.0.0                                                                                                                                                                                                                                                                                                                                                      │
│ Invocation: python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py                                                                                                                                                                                                                                                                               │
│ Triggers: "portal", "connector", "database", "sqlite", "postgres", "cloud-storage", "s3", "gcs"                                                                                                                                                                                                                                                                     │
│ Requires: "action_proposal/1", "json/any"                                                                                                                                                                                                                                                                                                                           │
│ Provides: "pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1", "records/1", "mcp_gateway/1"                                                                                                                                                                                                                                                               │
│ Target: Serve as the single universal connector hub for all spawned harnesses: live read-only ingestion for local files (incl. synced local cloud-drive paths) and SQLite; audit/spec-only evaluators for external DB (PostgreSQL/MySQL), object-store (S3/GCS), REST/GraphQL, MCP JSON-RPC 2.0, and ACP/A2A handoffs sealed into ev:<sha256> and portalb:<sha256>. │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Portal-Hub Universal Data, MCP & ACP/A2A Connector Harness (`harness-portal-hub`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Serve as the single universal connector hub for all spawned harnesses: live read-only ingestion for local files (incl. synced local cloud-drive paths) and SQLite; audit/spec-only evaluators for external DB (PostgreSQL/MySQL), object-store (S3/GCS), REST/GraphQL, MCP JSON-RPC 2.0, and ACP/A2A handoffs sealed into ev:<sha256> and portalb:<sha256>.
- **Epistemic Stance:** Read-only, credential-redacted, and schema-sealed first: never leak DSN passwords, API keys, or allow mutating SQL; seal every fetched record, MCP bridge verdict, and ACP handoff into ev:<sha256> and portalb:<sha256>.
- **ICM Form:** `system_map` | **Core Package:** `portal_core`

### Use Cases

- **Use Case 1:** Connect local files (incl. synced local cloud-drive paths) and SQLite databases live read-only into normalized, credential-redacted JSON envelopes consumable by any spawned harness. External DB (PostgreSQL/MySQL), object-store (S3/GCS), REST, GraphQL, and MCP connector families are **audit/spec-only** (not live connectors).
- **Use Case 2:** Audit and route MCP JSON-RPC 2.0 servers/sidecars/gateways and ACP/A2A v1.0 agent-to-agent handoffs with hop-cycle guards, pre-pagination policy auth, and kg_triples/1 provenance.
- **External MCP Gateway (Connect in Place):** `connections.json` declares `conn:kuku-remote` (`kind: "mcp_gateway"`, `in_place: true`, `vendored: false`, upstream `https://github.com/kukuvm/kuku-remote`) with fail-closed loopback/bounds/quarantine checks and typed `mcp_gateway/1` port emission (`bind-mcp` / `adapt --output-port mcp_gateway/1`). Health checks are non-mutating and honestly report `unreachable` when no local gateway is listening on `127.0.0.1:17581`.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Intake & Validate** | Validate bounded JSON inputs against `harness-portal-hub` contract limits | `validated_manifest` | Inputs validated under strict byte and count budgets |
| **Stage 2: Domain Analysis** | Execute pure-stdlib `portal_core` domain evaluators for `portal_and_connectors` | `domain_findings` | All analytical checks computed without ungrounded fabrication |
| **Stage 3: Safety & Boundary Gate** | Enforce non-mutation, secret redaction, and domain scope boundaries | `sealed_envelopes` | Zero redaction leaks and every envelope sealed with ev:<sha256> |
| **Stage 4: Bundle & KG Handoff** | Pack bundle/2 and emit typed kg_triples/1 for fleet composition | `kg_triples/1` | Bundle digest and typed output ports verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/default_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `run-pipeline` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py run-pipeline` | Execute end-to-end Portal-Hub pipeline and emit sealed portalb:<sha256> bundle and kg_triples/1. |
| `fetch-source` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py fetch-source` | Read local files, CSV/JSON/JSONL tables, or mounted cloud drive folders safely. |
| `query-sqlite` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py query-sqlite` | Execute read-only SELECT/WITH/PRAGMA query against a SQLite database. |
| `audit-connector` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py audit-connector` | Audit DB/cloud-silo connector spec, redact DSN secrets, and check driver availability. |
| `audit-mcp` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py audit-mcp` | Audit MCP server transport, loopback sidecar locks, Gateway cascades & worker routing. |
| `mcp-frame` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py mcp-frame` | Construct and validate a bounded JSON-RPC 2.0 MCP envelope. |
| `validate-agent-card` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py validate-agent-card` | Validate an ACP/A2A Agent Card for protocol conformance and typed port contracts. |
| `route-acp` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py route-acp` | Validate and seal an ACP/A2A agent-to-agent task handoff against cycles and hop limits. |
| `register-portal` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py register-portal` | Persist a credential-scrubbed connector, MCP, or ACP endpoint to the portal registry. |
| `list-portals` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py list-portals` | List registered data sources, MCP bridges, and ACP/A2A agent peers. |
| `inspect-bundle` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py inspect-bundle` | Verify portalb:<sha256> bundle integrity across sealed envelopes. |
| `audit-actions` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py audit-actions` | Audit typed kinetic action verbs to block raw write SQL and unguarded undo tiers. |
| `eval-action` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py eval-action` | Evaluate a proposed typed kinetic action against permissions, parameters & risk tier. |
| `fetch-http` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py fetch-http` | Perform an SSRF-guarded, credential-scrubbed read-only HTTP/GraphQL fetch. |
| `mcp-call` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py mcp-call` | Dispatch a live JSON-RPC 2.0 MCP call over stdio or streamable_http. |
| `acp-dispatch` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py acp-dispatch` | Validate an ACP/A2A handoff and execute it against a confined sibling harness CLI. |
| `kg-export` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py kg-export` | Project verified Portal-Hub bundle into portal_core.kg_triples/1. |
| `audit-env-policy` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py audit-env-policy` | Audit subprocess shell_environment_policy and preview dropped secret keys. |
| `audit-session-mcp` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py audit-session-mcp` | Audit session-local ACP/MCP server bindings for fail-closed isolation and busy rejections. |
| `lazy-mcp-manifest` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py lazy-mcp-manifest` | Generate a compact CLI-mediated MCP stub manifest with zero upfront tool-schema bloat. |
| `bind-root` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py bind-root` | Declare a bounded external root directory in connections.json for in-place reads. |
| `probe` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py probe` | Probe a workspace-confined file, SQLite DB, or directory. |
| `discover` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py discover` | Discover candidate data sources under a workspace directory. |
| `bind` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py bind` | Bind a named conn:<name> entry into connections.json. |
| `bind-mcp` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py bind-mcp` | Declare an external MCP gateway connection in place (fail-closed bounds). |
| `adapt` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py adapt` | Adapt a verified conn:<name> into records/1, json/any, or kg_triples/1. |
| `verify` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py verify` | Verify existence, confinement, and SHA-256 of a bound connection. |
| `serve` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py serve` | Serve bounded read-only data from a verified workspace connection. |
| `health` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py health` | Check health and integrity of all registered connections. |
| `connections-list` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py connections-list` | List declared external roots and bound connections. |
| `connections-show` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py connections-show` | Show metadata and live health status for a bound connection. |
| `connections-remove` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py connections-remove` | Remove a binding from connections.json without deleting underlying data. |
| `connections-export` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py connections-export` | Export roots and bindings with secret-shaped keys stripped recursively (note: root paths grant read access when trusted locally). |
| `connections-import` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py connections-import` | Import connection bindings fail-closed: external roots and out-of-workspace targets are quarantined until locally bound via bind-root or bind. |
| `connections-map` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py connections-map` | Derive a live kg_triples/1 wiring map from the registry and health checks. |
| `discover-api` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py discover-api` | Derive typed API surface ports from declared OpenAPI-like JSON and HTML forms (no live network). |
| `route-model` | `python .agents/skills/agora-mcp-workbench-architect/scripts/portal_cli.py route-model` | Evaluate quota-aware model gateway routing manifest and emit sealed routing decisions bound to budget ledger debits (no live inference calls). |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse `harness-portal-hub` findings into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit `harness-portal-hub` provenance triples with formal ontology rules |
| `->FEEDS` (`records/1`) | `harness-stylometry-forensics` | run-pipeline -> ingest-records: Audit ingested records for linguistic, watermark & veracity anomalies |
| `->COMPLEMENTS` (`records/1`) | `harness-data-viz` | run-pipeline -> run-pipeline: Profile distributions, correlations, and SVG/Vega-Lite charts over ingested records |
| `<-FEEDS` (`action_proposal/1`) | `harness-ontology-spider` | Gate ontology-verified typed action proposals through Portal-Hub approval policy |

## Anti-Patterns

- **Do NOT use for `binary_disassembly`** — Native ELF/PE binary disassembly or YARA malware analysis (use harness-reverse-engineering) (Delegate to `harness-reverse-engineering`)
- **Do NOT use for `electronics_mna_pcb`** — Electrical circuit MNA simulation or PCB DFM checks (use harness-electronics-lab) (Delegate to `harness-electronics-lab`)
- **Do NOT use for `destructive_sql_or_credential_leak`** — Direct destructive SQL writes, unredacted credential export, or bypassing RBAC/auth policies (Hard Refusal)

## Mandatory Invariants Checklist

- [ ] **Pure-Stdlib Core Seam**: Keep _tools/portal_core purely Python stdlib with zero third-party or harness.* imports.
- [ ] **SHA-256 Content-Digest Provenance**: Seal every analytical output into ev:<sha256> and bundle/2 digests before export.

## Declared Limitations & De-Scopes

- **Typed API surface discovery scope (`discover-api`)**: Parses declared OpenAPI-like JSON (`paths`, `webhooks`, `callbacks`, `servers`, local `#/` `$ref`, webhook-only 3.1 specs) and HTML forms (`<form>`, `<button>`/`<input>` `formaction`/`formmethod` overrides) strictly as inert data with **no live network** calls and **no script execution**.
- **Unknown/incomplete invariant**: Anything unparsed, unknown, missing, or undeclared (empty surface, summary-only path items, missing/null/empty `security`, missing/partial `x-bounds`, unknown/non-standard HTTP methods including `TRACE`/`CONNECT` even with `x-mutating: false`, templated/relative/empty `servers`, missing/non-`3.x` `openapi` version, missing/incomplete `info`, missing HTML `method`/`action`, nested/unclosed forms, runtime callback expressions, unknown/typo'd keys, or unresolved `$ref`s) stays `unknown`/`incomplete` and never reads `complete`, `read_only_bounded`, or `absence_claimable`. Concrete `servers` URLs bind target hosts into typed ports, seals, and KG `has_server_host` triples; when `servers` is omitted, target host binding is unspecified/relative-only. Unknown ports are never exported to KG as `fully_typed`.
- **External `$ref` non-fetching**: External `$ref` targets are never fetched or opened and always remain unresolved/unknown; circular and dangling local `$ref` targets also block completeness.
- **Unkeyed checksums (declared residual)**: `apis:` surface seals, `ev:` envelopes, `portalb:` bundles, and `compb:` composition receipts are unkeyed SHA-256 tamper-evident checksums (not keyed cryptographic signatures); a fully re-sealed, self-consistent forgery without a secret key is out of scope unless keyed signing is introduced.
- **Out-of-scope surfaces (de-scoped)**: Dynamic JS routes, undocumented runtime handlers, live server-side auth/rate-limit enforcement, and non-OpenAPI/non-HTML-form specs (GraphQL SDL, gRPC `.proto`, WSDL, HAR) are out of scope.
- **De-scoped OpenAPI edge residuals**: `servers: null` (treated as absent/unspecified host binding), invalid/out-of-range port numbers in `servers` URLs (e.g. `:99999`), and strict OpenAPI `3.x` minor-version allowlisting (e.g. `openapi: "3.999"` accepted by `^3\.\d+(?:\.\d+)?$`) are explicitly de-scoped.
- **Quota-aware model gateway (`route-model` & `conn:fleet-model-gateway`)**: Declares frontier, executor, and local looped (`llama.cpp`-style) endpoints behind `portal_core.model_gateway/1` in place (`vendored: false`) with **no live inference call path** in this item; OpenAI-compatible/loopback shapes are declared inert data only and health checks honestly report `unreachable` when no local server is listening (same model as `conn:kuku-remote`). Local looped model loop counts (`1`–`4`, default `2`) are **startup-bound** on the runtime (restart or second instance required to change — never pretended to be per-request). Empty endpoint lists default-deny all routing; unknown budget, spend, or stale/missing health stay `unknown`/`null` (never `0` or free); `cap_metered` debits require a valid receipt digest; allowlists are enforced across every hop of the fallback chain; `mgrd:` routing seals are unkeyed SHA-256 tamper-evident checksums (cross-process replay persistence beyond declared `prior_decision_ids` / ledger state is out of scope). Routing decisions may carry an optional `step_budget` declared bound (`max_steps` in `1..10000`, `soft_warn_fraction` in `(0, 0.95]`); missing/unknown or exhausted step budget sets `governed_run: false`, and exhausted step budgets refuse routing with `step_budget_exhausted`.
- **Compiled policy verification (`policy_compile` wiring)**: Wired surfaces enforcing `_compose.policy_compile` verification: `kuku_mcp_gateway` (`portal_core.connections.check_mcp_gateway_tool_allowed` / `check_mcp_gateway_policy_status`, sharing `canonicalize_tool_name`, `is_mutating_tool_name`, and `is_tool_denied_by_verbs`) and `model_gateway` (`portal_core.model_gateway.evaluate_model_gateway` / `verify_routing_decision`). When no compiled policy is bound, both report `policy_status: "unknown"` and `absence_claimable: false` (never "no restrictions"); when bound or required, mismatch/missing/drift/cross-surface/re-sealed artifacts and widening surface-local overrides fail closed. Unwired `portal-hub` surfaces (de-scoped in writing): `portal_mcp_bridge`, `portal_kinetic_actions`, `portal_acp_bridge`. Unkeyed SHA-256 seals (`polc:`/`polr:`/`pold:`) provide tamper-evidence, not cryptographic authentication; matching hash proves installed == source, never safety.
- **Time-window bounds (`time_window` wiring on `model_gateway`)**: `portal_core.model_gateway.evaluate_model_gateway` checks the declared `time_window_bound` (direct or from compiled policy) before start (`as_of_utc`) AND before every governed routing decision (`requests[i].as_of_utc` or manifest `as_of_utc`). Outside-authorized, blackout, and unknown verdicts emit `decision: "paused"` (never `"routed"`, `debit_allowed: false`, `governed_run: false`) with derived `resume_at` and a sealed `twp:` `pause_state`. When `require_time_window: true` and no bound is declared, requests pause with `time_window_unknown_required`. Surface-local overrides whose `bound_hash` differs from the active/compiled bound fail closed. Unwired `portal-hub` surfaces (de-scoped in writing): `kuku_mcp_gateway`, `portal_mcp_bridge`, `portal_kinetic_actions`, `portal_acp_bridge`. Unkeyed seals (`twb:`/`twd:`/`twp:`/`mgrd:`) provide tamper-evidence, not keyed cryptographic authentication; `absence_claimable` is strictly `false` always.
- **Model-identity fingerprint (`_compose.model_fingerprint`, Trend2 #1 Item 1)**: Offline core that derives distribution features, ranking, and an interval verdict (subjective-logic opinion b/d/u/a; `identity_status` in `corroborated|mismatch|uncertain|unknown`) from RAW captured integers (1..355 over randomized-language rounds) against a pinned reference bank (`mfb:` digest + version recorded in every verdict). Evidence with an interval, never identity by nearest match: bank absent/digest mismatch/claimed model not in bank/one-model bank/stale/future/replayed-binding/below-floor sampling/degenerate distribution all yield `unknown`; corroboration needs the interval **lower bound** to clear a floored threshold, a floored posterior, no near-tie, and no tokenizer disagreement; disconfirmation weight is floored >= 1.0; tokenizer usage is an independent second channel (agreement never upgrades or proves, disagreement downgrades, missing is recorded `unknown` and widens the interval). Policy floors cannot be weakened; unknown keys (including `trust_label` / `skip_fingerprint` / `accept_nearest`) block; null policy values fall back to bounded defaults. Exact duplicate rounds are detected and not counted. Seal `mfp:` is unkeyed SHA-256 (tamper-evident, not a signature); `verify_fingerprint_verdict` re-derives from raw responses + bank and rejects supplied/re-sealed verdicts that disagree. `absence_claimable` is always `false`: a matching fingerprint never proves no substitution between probes. Declared limits: closed-set ranking only (model outside bank is unknown, not identified); a tuned endpoint can mimic a distribution; **live probing is out of scope** (offline recorded captures only; probing costs caps/tokens and needs a bounds decision); bank provenance is declared, not attested and no external reference bank is vendored without a declared-root/digest decision recorded here; `as_of` is caller-supplied (staleness hiding bounded only when verify gets an independent `now`); transition feature is in-round-order sensitive (informational, not used in ranking). Concept mined from `Ikaleio/dubias`; independent implementation, no code copied. Fixtures are synthetic generic labels (Subject-N).
