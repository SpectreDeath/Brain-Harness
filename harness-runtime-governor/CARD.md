---
schema: "harness_card/1"
name: "harness-runtime-governor"
domain: "agent_orchestration"
icm_form: "context_map"
version: "1.0.0"
cli: ".agents/skills/shim-harness-governor/scripts/gov_cli.py"
capabilities: ["session_tree_audit", "permission_tier_check", "symlink_sandbox_guard", "antagonistic_review_gate", "shim_command_precedence", "tempfile_user_lifecycle_hooks", "private_git_alternates_snapshots", "repo_instruction_trust_gate", "patchbay_session_graph", "fleet_budget_ledger", "evidence_change_packet", "destructive_command_guard", "isolated_task_workspace", "untrusted_output_shield", "blood_effects_gate", "negative_control_evidence", "step_budget_governor", "operator_steering_inbox", "policy_compile_canonical_hash"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-context-economizer", "harness-self-evolution"]
invariants: ["Fail-Closed Containment", "Deterministic Precedence"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-runtime-governor                                                                                                                                                              │
│ Category: agent_orchestration                                                                                                                                                                │
│ Version: 1.0.0                                                                                                                                                                               │
│ Invocation: python .agents/skills/shim-harness-governor/scripts/gov_cli.py                                                                                                                   │
│ Triggers: "runtime", "permissions", "sandbox", "session", "precedence", "shim", "governance"                                                                                                 │
│ Requires: "json/any"                                                                                                                                                                         │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                                                                                                    │
│ Target: Govern portable 3-tier terminal coding agent loops, 4-tier tool permissions with symlink sandboxes, Elephant-Goldfish 5-stage antagonistic review gates, and 6-layer context stacks. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Agent Loop Layering, 4-Tier Permission Sandboxes & Bifurcated Context Governor Harness (`harness-runtime-governor`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Govern portable 3-tier terminal coding agent loops, 4-tier tool permissions with symlink sandboxes, Elephant-Goldfish 5-stage antagonistic review gates, and 6-layer context stacks.
- **Epistemic Stance:** Fail-closed runtime safety: enforce symlink workspace confinement, deterministic-first command precedence, and session tree acyclicity.
- **ICM Form:** `context_map` | **Core Package:** `gov_core`

### Use Cases

- **Use Case 1:** Architect branchable JSONL session tree DAGs, provider-safe tool history repair, and 4-tier permission sandboxes.
- **Use Case 2:** Enforce Elephant-Goldfish bifurcated context specs, 5-stage antagonistic review gates, and 6-layer context stacks.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Audit Session Tree** | Verify branchable JSONL session DAG integrity | `session_audit` | No corrupt nodes or dangling parent pointers |
| **Stage 2: Check Permissions** | Evaluate 4-tier tool permissions and symlink containment | `permission_verdict` | Canonicalized workspace paths confined statically; realpath symlink check when root exists |
| **Stage 3: Antagonistic Review** | Run 5-stage Elephant-Goldfish review checks | `review_verdict` | Spec drift and scope violations flagged |
| **Stage 4: Export Governance KG** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Governance audit trail sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/shim-harness-governor/scripts/gov_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/gov_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `audit-session` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py audit-session` | Validate branchable JSONL session DAG and detect/repair orphaned tool calls. |
| `check-permissions` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py check-permissions` | Evaluate tool/path requests against 4-tier permissions and path-jail boundaries. |
| `audit-review` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py audit-review` | Verify 5-stage Elephant-Goldfish review and 6-layer context stack. |
| `guard-loop` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py guard-loop` | Check session events for token runaway, retry loops, branch divergence, and loopback/SSH pivots. |
| `inspect-bundle` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `audit-separation` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py audit-separation` | Audit three-party consequential authorization, objection conflict-of-interest/dissent, and append-only logs. |
| `kg-export` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py run-pipeline` | Run the end-to-end runtime governor pipeline. |
| `audit-hooks` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py audit-hooks` | Audit user-only lifecycle hooks and tempfile stdio configuration. |
| `check-repo-trust` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py check-repo-trust` | Enforce per-folder trust gating for repo instructions/skills and block repo hooks/MCP. |
| `snapshot-checkpoint` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py snapshot-checkpoint` | Create a zero-pollution git snapshot checkpoint in an external alternates store. |
| `snapshot-diff` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py snapshot-diff` | List files modified between snapshot commits or against the working tree. |
| `snapshot-restore` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py snapshot-restore` | Restore working tree to BEFORE_SHA unless concurrent human edits conflict. |
| `patchbay-graph` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py patchbay-graph` | Build a fail-closed Patchbay session graph from receipts, detect repeated work & emit KG triples. |
| `patchbay-replay` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py patchbay-replay` | Export deterministic, data-only Patchbay replay/scrub frames for dashboard rendering. |
| `budget-ledger` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py budget-ledger` | Evaluate fleet budgets against receipt-bound debits with honest balance & coverage reporting. |
| `change-packet` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py change-packet` | Verify a sha-sealed evidence-carrying change packet with honest claim & coverage reporting. |
| `guard-destructive` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py guard-destructive` | Classify commands fail-closed and require approval tokens bound to exact command+target (never executes). |
| `task-workspace` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py task-workspace` | Run isolated task workspace lifecycle bound to receipts in an ephemeral copy (not a sandbox). |
| `workspace-create` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py workspace-create` | Snapshot a declared root into an isolated workspace outside the root and emit a create receipt. |
| `workspace-diff` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py workspace-diff` | Emit an evidence-packet-compatible git unified diff between baseline and work/. |
| `workspace-promote` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py workspace-promote` | Sync only explicitly owned workspace changes back to the declared root with a promote receipt. |
| `workspace-restore` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py workspace-restore` | Restore a declared root to its snapshot state using a single-use verified receipt. |
| `workspace-discard` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py workspace-discard` | Discard isolated work/ and baseline/ copies without touching the root and emit a discard receipt. |
| `shield-output` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py shield-output` | Wrap untrusted outputs in sealed injection-shield envelopes (classifier, not sandbox). |
| `verify-shield-envelope` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py verify-shield-envelope` | Verify a sealed untrusted-output envelope against optional received content and expiry. |
| `blood-effects` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py blood-effects` | Run blood-effects needs/fails checker, boundary fake swap, and property-test gate. |
| `verify-replay-token` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py verify-replay-token` | Verify a property-test replay token bound to a sealed blef:/compb: receipt. |
| `negative-control` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py negative-control` | Evaluate sealed negative-control evidence claim bundles and export KG triples without upgrading verdicts. |
| `verify-claim-bundle` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py verify-claim-bundle` | Verify a sealed ncb: negative-control claim bundle and re-derive its verdict. |
| `step-budget` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py step-budget` | Evaluate per-run step-budget visibility, wrap-up signaling, tool stripping at cap, and graceful termination with KG export. |
| `verify-step-budget` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py verify-step-budget` | Verify a sealed stpb: step-budget ledger (or envelope) and independently re-derive every verdict. |
| `steering-inbox` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py steering-inbox` | Evaluate operator steering inbox boundary delivery, provenance, expiry, shield verdicts & policy-conflict refusal with KG export. |
| `verify-steering-inbox` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py verify-steering-inbox` | Verify a sealed stib: steering-inbox ledger (or envelope) and independently re-derive every verdict. |
| `policy-compile` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py policy-compile` | Compile policy sources per surface, detect drift fail-closed & export KG triples verbatim. |
| `verify-policy` | `python .agents/skills/shim-harness-governor/scripts/gov_cli.py verify-policy` | Verify a compiled policy artifact against surface ID, canonical hash, timestamps, and optional source. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-runtime-governor triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-runtime-governor triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `compass_evolution`** — HarnessCompass evolutionary loops belong to harness-self-evolution. (Delegate to `harness-self-evolution`)
- **Do NOT use for `token_budget_pruning`** — Headroom tool compression and prompt pruning belong to harness-context-economizer. (Delegate to `harness-context-economizer`)

## Mandatory Invariants Checklist

- [ ] **Fail-Closed Containment**: Reject any tool path resolving outside authorized workspace roots.
- [ ] **Deterministic Precedence**: Allowlisted deterministic handlers resolve before LLM fallback.

## Declared Limitations & De-Scopes

- **Change packet diff scope (`change-packet`)**: covers **git unified diff only** (`diff --git`, `---`/`+++`, `rename`/`copy` headers). `Binary files`, `diff --cc` combined merge diffs, and `Index:` header forms are out of scope (declared residual) and are never claimed complete. Packet claims without a passing negative control read `partial`/`incomplete` with the missing control named in limitations (a passing negative control reads `blocked`). `pktb:` seals are unkeyed SHA-256 tamper-evident checksums, not keyed signatures.
- **Destructive-command guard scope (`guard-destructive`)**: cloud-provider delete CLIs (`aws`, `az`, `gcloud`, etc.) are de-scoped (enforce via cloud IAM/SCP policies). Declared residual forms outside static rules: `echo x>file` (unspaced redirect after non-delimiter), non-root `chown -R`, `terraform -chdir=... destroy`, and `docker rm -v` / other `docker ... prune` subcommands beyond `docker volume rm/remove/prune` and `docker system prune`. `appr:` tokens are unkeyed SHA-256 tamper-evident bindings, not keyed signatures.
- **Isolated task workspace scope (`task-workspace`, `workspace-*`)**: copy-and-sync directory isolation only — **not a security sandbox or container**, and must not be claimed as one. `wsman:`/`wsrec:` seals are unkeyed SHA-256 tamper-evident checksums (against accidental edits), not keyed cryptographic signatures. Diff output covers git unified text diffs only (binary/non-UTF-8 files are marked out of scope). Empty roots report `coverage.status = unknown` with `absence_claimable = false`; ignored directories (including symlinked subdirectories inside ignored directories, closing the spannercg residual) and budget-truncated snapshots report `coverage.status = partial` with `absence_claimable = false`, and truncation blocks `promote`.
- **Untrusted-output envelope & injection shield scope (`shield-output`, `verify-shield-envelope`)**: deterministic pattern/encoding classifier only — **not a security sandbox or guarantee** against novel obfuscated or semantic prompt injections (`absence_claimable` is always `false`). `uenv:`/`ushield:`/`ev:`/`govb:`/`compb:` seals are unkeyed SHA-256 tamper-evident checksums, not keyed cryptographic signatures. Quarantine flags and visibly fences flagged/unknown content (never silently deletes it) inside a byte-length- and hash-bound data-not-instructions frame. Duplicate content across sources keeps separate provenance and never merges trust classes upward. Static HTML hidden text (`display:none`, `hidden`, `aria-hidden="true"`, etc.) is flagged when reported by `webxtract` or observed in text; JS-rendered DOM injections remain out of scope.
- **De-scoped adjacent encoding residuals (`shield-output`, `verify-shield-envelope`)**: URL percent-encoding (`%xx`), HTML/XML character entities (`&#...;`/`&lt;`), spaced/interleaved letter obfuscation (e.g. `i g n o r e`), and split/concatenated/line-wrapped base64 payloads beyond contiguous single-token base64, hex, ROT13, invisible Unicode, BiDi, and homoglyph scanning are explicitly de-scoped.
- **Blood-effects checker & property-test gate scope (`blood-effects`, `verify-replay-token`)**: pure-stdlib algebraic-effect style checker and bounded property-test gate with zero Blood language/runtime dependency. Missing `fails` declarations always read `unknown` (`absence_claimable: false`) and never claim infallibility. `provide`-style fake handlers are strictly confined to `surface="test"` and fail closed if leaked to `surface="prod"`. Canned responses/error_map tables (including empty `{}`) classify a handler as fake regardless of label and are refused on `surface="prod"`. Duplicate and near-duplicate step IDs are rejected outright. Empty steps lists read `fails_coverage_status="unknown"`, `prod_eligible: false`, and `absence_claimable: false`. `verify_prod_surface_report` requires strict-typed `surface="prod"`, `prod_eligible=true`, `used_fakes=false`, and a dict `effects_audit` with bounded positive-int `step_count` (`1..10000`), blocks unknown keys in report/audit, re-derives eligibility, and cross-checks optional `receipt`/`boundary_summary`. Bounded randomized property testing and deterministic shrinking never prove universal bug absence (`absence_claimable: false`). `blef:`/`rpl:`/`rplb:`/`compb:` seals and replay bindings are unkeyed SHA-256 tamper-evident checksums, not keyed cryptographic signatures. Static recipe effect checking inspects declared/observed boundary calls and cannot observe undeclared dynamic syscalls inside opaque subprocesses.
- **Negative-control evidence rule scope (`negative-control`, `verify-claim-bundle`)**: control quality is declared (mutation dimension and distinct input/output hashes), not judged semantically. Captured outputs and manifests are parsed strictly as inert data and never executed. `ncb:`/`ev:`/`govb:`/`compb:` seals are unkeyed SHA-256 tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures or capture attestation against forged outputs. A discriminating negative control proves the checker can fail on that declared failure class, not that the claim is universally true (`absence_claimable: false`). Policy floors (`min_controls >= 1`, `require_control=true`, `match_failure_class="exact"`, bounded TTL, unknown policy keys blocked) and the waiver ceiling (`declared_unverified` max, never `verified`) cannot be weakened. KG export preserves `verified`/`blocked`/`inconclusive`/`incomplete`/`declared_unverified` verbatim without upgrading verdicts.
- **Step-budget visibility & graceful termination scope (`step_budget`)**: unkeyed SHA-256 seals (`stpb:`, `ev:`, `govb:`, `compb:`) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures or capture attestation. `absence_claimable` is strictly `false` always — a budget record never proves no unrecorded steps ran. Opaque subprocess or model-internal steps and tool calls are uncounted unless reported as step records. Policy floors (`max_steps` in `1..10000`, `soft_warn_fraction` in `(0, 0.95]` with `null`/absent defaulting to `0.8`, immutable mid-run budget rejecting increases outright, unknown keys blocked) cannot be weakened. `terminated_gracefully` is explicitly declared `partial: true`, `complete: false` (tool binding stripped at cap before natural completion, even when a final summary is produced). Manifests and step records are parsed strictly as inert JSON data and never executed.
- **Operator steering inbox scope (`steering_inbox`)**: unkeyed SHA-256 seals (`stib:`, `ev:`, `govb:`, `compb:`) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures or capture attestation. `absence_claimable` is strictly `false` always — absence of an inbox (`steering_status: unknown`) proves nothing about operator intent, and undelivered/expired records prove only what the declared inbox channel saw. Steering content is parsed strictly as inert JSON data (never executed as code or manifest); payload semantics beyond kind, policy-conflict detection, and injection-shield classification remain the operator's and model's responsibility (the inbox guarantees delivery, order, and record, not obedience quality). Expiry boundary is declared inclusive (`transition_ts <= expires_at_utc` deliverable; `> expires_at_utc` expired); `priority` keys are rejected outright so no message can jump expiry or reorder history; `terminated_by_operator` with summary is declared `partial: true`, `complete: false` (and without summary is `terminated_without_summary`, `partial: true`, `complete: false`). Quoted untrusted spans inside operator steering payloads are scanned separately with `trust_class="untrusted"` and never inherit operator trust.
- **Policy compile & canonical hash scope (`policy_compile`)**: covered bound kinds are the closed set `allowed_tools`, `denied_tool_verbs`, `allowed_endpoints`, `read_only`, `step_limits`, `budget_caps`, and `network_bounds` (unknown keys and case variants are rejected). Canonicalization rejects duplicate JSON keys (never last-wins) and duplicate/colliding set entries (including snake_case and collapsed collisions such as `Write_File` + `writeFile` or `write_file` + `WRITEFILE`); integer bounds require strict `int` (never `bool`/`float`/`str`); finite decimal bounds normalize `1`/`1.0`/`1e0` to `1` and `0.8`/`0.80`/`8e-1` to `0.8` in fixed-point canonical JSON; metadata strings use Unicode NFC; non-ASCII/homoglyph/zero-width/BiDi/control chars are rejected on tool, verb, endpoint, and host identifiers. Empty allowlists ALWAYS compile to `deny_all: true` (never allow-all); `null` bound values are rejected outright (never absent-and-weaker). Unkeyed SHA-256 seals (`polc:`, `polr:`, `pold:`, `ev:`, `govb:`, `compb:`) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures — anyone can recompile from a forged source, and source provenance is out of scope. `absence_claimable` is strictly `false` always: a matching canonical hash proves installed artifact == compiled source, never that the source policy itself is safe or complete. Wired surfaces enforcing compiled policy verification: `kuku_mcp_gateway` (`portal_core.connections`) and `model_gateway` (`portal_core.model_gateway`). Unwired surfaces (de-scoped in writing): `step_budget_governor`, `destructive_guard`, `permission_sandbox`, `budget_ledger`, `steering_inbox`, `injection_shield`, `dock_yaml_boundaries`, `portal_mcp_bridge`, `portal_kinetic_actions`, `portal_acp_bridge`.
- **Capability contracts scope (`capability_contracts`)**: covered bound kinds are the closed set `permitted_tools`, `permitted_services`, `permitted_environment` (`read_only`, `network`, `filesystem_roots`), `declared_effects` (`needs.services`, `fails.errors`), `evidence_required` (`captures_required`, `receipts_required`, `negative_control_required`), `verification_method`, `eval_surface` (`held_out_set_id`, `held_out_set_sha256`, `min_cases`, `pass_threshold`, `confidence_level`, `max_scorecard_age_seconds`), and `cost_bounds` (`max_steps`, `max_tokens`, `max_cap_pct`, `max_duration_seconds`). Canonicalization reuses `policy_compile` verbatim (duplicate JSON keys rejected, colliding tool names rejected, non-ASCII/homoglyph/zero-width/BiDi/control chars rejected, strict int/bool/list types, Decimal fixed-point serialization). Policy floors cannot be weakened at check time: empty allowlists always compile to deny-all, `null` bounds/thresholds/flags are rejected, `min_cases >= 1`, `pass_threshold` in `[0.1, 0.99]`, `negative_control_required` defaults to `true`, and unknown keys including `allow_violations`/`skip_contract`/`permissive`/`allow_all` block fail-closed. Missing contract reads `contract_status: unknown` with `absence_claimable: false`. Unkeyed SHA-256 seals (`capc:`, `capr:`) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic authentication; contract provenance is out of scope. `absence_claimable` is strictly `false` always: a compliant verdict proves the record matches the contract, never that the contract itself is safe or that no unrecorded action ran.
