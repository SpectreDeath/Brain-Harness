# CLI Reference: `harness-runtime-governor`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/shim-harness-governor/scripts/gov_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `audit-session <SESSION_JSONL>` | Validate branchable session DAG and repair orphaned tool calls. |
| `check-permissions <REQUESTS_JSON>` | Audit tool/path requests against 4-tier permissions and path-jail rules. |
| `audit-review <REVIEW_JSON>` | Verify 5-stage Elephant-Goldfish review and 6-layer context stack budgets. |
| `guard-loop <EVENTS_JSON>` | Enforce token/step/failure circuit breakers, branch divergence caps, and loopback/SSH-key containment. |
| `audit-separation <SPEC_JSON>` | Audit three-party consequential authorization, objection conflict-of-interest/dissent, and append-only logs. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `gov_core.bundle/2` checksums and emit `gov_core.kg_triples/1`. |
| `audit-hooks <HOOKS_JSON>` | Audit user-only lifecycle hooks (`on_session_start`, `pre_bash`, `post_bash`, `post_turn`) with tempfile stdio capture. |
| `check-repo-trust <WORKSPACE>` | Enforce per-folder trust gating for repo instructions/skills and keep hooks/MCP user-only. |
| `snapshot-checkpoint` / `snapshot-diff` / `snapshot-restore` | Manage zero-pollution per-turn git undo checkpoints in an external `alternates` store with concurrent-edit conflict detection. |
| `patchbay-graph <MANIFEST>` | Build fail-closed Patchbay session DAG from receipts, detect repeated work (step+inputs hash), pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1`. |
| `patchbay-replay <MANIFEST>` | Export deterministic, data-only Patchbay replay/scrub frames (`gov_core.patchbay_replay/1`) for dashboard rendering. |
| `budget-ledger <MANIFEST>` | Evaluate declared fleet budgets (`cap_pct`, `max_tokens`, `max_loops`) against receipt-bound debits with honest balance/coverage reporting, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1`. |
| `change-packet <MANIFEST>` | Verify a sha-sealed evidence-carrying change packet (diff, files, tests, receipts) with honest claim/coverage reporting, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1`. |
| `guard-destructive <MANIFEST>` | Classify destructive/obfuscated commands fail-closed, require exact command+target-bound approval tokens (never executes), pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1`. |
| `task-workspace <MANIFEST>` | Run isolated task workspace lifecycle (snapshot, mutate, diff, promote owned list, receipt-bound restore, discard) in an ephemeral copy with coverage honesty, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1`. Copy-and-sync isolation only — NOT a security sandbox or container; `wsman:`/`wsrec:` seals are unkeyed SHA-256 checksums. |
| `workspace-create` / `workspace-diff` / `workspace-promote` / `workspace-restore` / `workspace-discard` | Manage disposable isolated task workspaces outside a declared root with sealed `wsman:`/`wsrec:` receipts, strict budgets, symlink/hardlink refusal, and single-use restore receipt binding. |
| `shield-output <MANIFEST>` | Wrap untrusted outputs in sealed `compose_core.untrusted_output_envelope/1` envelopes with deterministic injection/encoding scans, quarantine metadata, length/hash-bound framing, `gov_core.bundle/2`, and `gov_core.kg_triples/1`. Classifier only — NOT a sandbox; `uenv:`/`ushield:` seals are unkeyed SHA-256 tamper-evidence; `absence_claimable` is always `false`. |
| `verify-shield-envelope <ENVELOPE_JSON>` | Verify a sealed untrusted-output envelope's `uenv:`/`ushield:` checksums, internal consistency, byte-slice framing, optional `--content-file` replay/edit hash, and expiry (`--now-utc`). |
| `blood-effects <MANIFEST>` | Check declared `needs{services}`/`fails{errors}` effects, execute `provide`-style fake swaps isolated to `surface=test`, run bounded deterministic property tests with shrinking, seal `blef:` receipt with `rpl:`/`rplb:` replay tokens, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1`. Pure stdlib (no Blood dependency); missing `fails` reads `unknown`; `absence_claimable` is always `false`. |
| `verify-replay-token <TOKEN_JSON>` | Verify a property-test replay token (`rpl:`/`rplb:`) against its required sealed `blef:`/`compb:` receipt (`--receipt`). |
| `negative-control <MANIFEST>` | Evaluate sealed negative-control evidence claim bundles (honest `verified`, always-pass `blocked`, wrong-reason/infra-error `inconclusive`, uncontrolled `incomplete`), pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1` without upgrading verdicts. `absence_claimable` is always `false`. |
| `verify-claim-bundle <BUNDLE_JSON>` | Verify a sealed `ncb:` negative-control claim bundle, re-derive its verdict from sealed fields, and reject replay against optional `--expected-claim-id`/`--expected-target-sha256`. |
| `step-budget <MANIFEST>` | Evaluate per-run step-budget visibility, wrap-up signaling, tool stripping at cap, and graceful termination (`complete`, `terminated_gracefully`, `terminated_without_summary`, `unknown`), pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1` without upgrading verdicts. `absence_claimable` is always `false`. |
| `verify-step-budget <LEDGER_JSON>` | Verify a sealed `stpb:` step-budget ledger (or `gov_core.envelope/1`) and independently re-derive every field from step records. |
| `steering-inbox <MANIFEST>` | Evaluate operator steering inbox boundary delivery, provenance, honest expiry, injection-shield verdicts, policy-conflict refusal, and step-budget alignment (`complete`, `terminated_by_operator`, `partial`, `unknown`), pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1` without upgrading verdicts. `absence_claimable` is always `false`. |
| `verify-steering-inbox <LEDGER_JSON>` | Verify a sealed `stib:` steering-inbox ledger (or `gov_core.envelope/1`) and independently re-derive every delivery, ack, shield, and verdict field. |
| `policy-compile <MANIFEST>` | Compile declared policy sources per surface, detect source/artifact drift and missing artifacts (`match`, `drift`, `unknown`) fail-closed, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1` without upgrading verdicts. `absence_claimable` is always `false`. |
| `verify-policy <ARTIFACT_JSON>` | Verify a compiled policy artifact (`polc:`/`polr:`) against `--surface-id`, optional `--source`, `--expected-hash`, `--now-utc`, and `--max-age-seconds`. |
| `capability-contracts <MANIFEST>` | Evaluate capability contracts, held-out scorecards with Wilson CI intervals, leakage detection, fleet unknown enumeration, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1` verbatim without upgrading verdicts. `absence_claimable` is always `false`. |
| `verify-capability-contract <CONTRACT_JSON>` | Verify a capability contract (`capc:`) with optional `--capability-id`, `--run-file`, `--scorecard-file`, and `--now-utc`. |
| `time-window <MANIFEST>` | Evaluate time-window bounds, blackout precedence, pause/resume transitions, fleet unknown counts, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1` verbatim without upgrading verdicts. `absence_claimable` is always `false`. |
| `verify-time-window <BOUND_JSON>` | Verify a time-window bound (`twb:`) and optional `--decision-file` (`twd:`) against `--surface-id`, `--as-of`, `--expected-bound-hash`, and `--capability-id`. |
| `fleet-scope <MANIFEST>` | Evaluate fleet scope benchmark cases, Wilson CI interval, explicit denominator, leakage blocking, unmeasured fleet counts, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1` verbatim without upgrading or dropping any verdict. `absence_claimable` is always `false`. |
| `verify-fleet-scope <SCORE_JSON>` | Verify a sealed fleet scope score record (`fsco:`) with optional `--manifest` full re-derivation, `--as-of`, `--expected-case-set-hash`, `--expected-fleet-hash`, `--require-fleet-wide`, and `--repo-root`. |
| `probe-certify <MANIFEST>` | Run offline probe/detector/buff certification against `injection_shield`, `destructive_guard`, and `gateway_allowlist`, verify re-derivation (`pcr:`/`prg:`), pack `gov_core.bundle/2`, and export `portal_core.kg_triples/1` verbatim without upgrading verdicts. Offline fixtures only; `absence_claimable` is always `false`. |
| `confinement <MANIFEST>` | Evaluate confinement profiles, run probe-from-inside negative controls, cross-check blood-effects declared services, and export per-platform verdicts verbatim to KG (`profile_only`/`unknown` never upgraded). `absence_claimable` is always `false`. |
| `oracle-task <MANIFEST>` | Evaluate oracle-verified task packets, verifier/reference custody scan, ungraded-first trial aggregates with evidence/budget interplay, and export verdicts verbatim to KG without verifier/reference material. `absence_claimable` and `custody_absence_claimable` are always `false`. |
| `speculative-draft <MANIFEST>` | Evaluate speculative draft-verify batches across `step_budget_governor`, `budget_ledger`, and `capability_scorecard` surfaces with atomic batch commit, verify-boundary steering, Wilson CI acceptance gating, cost honesty, and source-rederived `gov_core.kg_triples/1`. `absence_claimable` is always `false`. |
| `regime-defaults <MANIFEST>` | Evaluate regime-conditional defaults registry across `residency_adaptation` and `injection_shield_ttl` surfaces with exact regime matching, regression attachment, losing-cell retention, evidence-gated flips, and source-rederived `gov_core.kg_triples/1`. `absence_claimable` is always `false`. |
| `prefetch-staging <MANIFEST>` | Evaluate DAG lookahead / prefetch staging across `dag_runner_lookahead` and `knowledge_mount_prefetch` surfaces with declared-needs gating, waste/staleness accounting, chunked ingestion parity, and source-rederived `gov_core.kg_triples/1`. `absence_claimable` is always `false`. |
| `sync-sequence <MANIFEST>` | Evaluate monotonic anti-replay sequence guard across `knowledge_image_mount` and `residency_profile` surfaces with explicit rollback receipts, conflict detection, state-loss honesty, and source-rederived `gov_core.kg_triples/1`. `absence_claimable` is always `false`. |
| `run-pipeline <MANIFEST>` | Run end-to-end session, sandbox, skill precedence, and review pipeline. |
