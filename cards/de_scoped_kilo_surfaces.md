# De-scoped Kilo Surfaces (Fixture-Only, Not Live)

Each surface below is **individually de-scoped** in writing. None of these three
surfaces are wired into live executor, model-chat, or dashboard mutation paths.
Their dashboard routes return reference fixtures labelled `fixture_only: true`
and `surface_status: "de_scoped_fixture_only"`.

- Mirrored copy: `_compose/DE_SCOPED_KILO_SURFACES.md` (must stay identical).
- Derived inventory: `_compose/surface_inventory.py` (call-site AST audit).
- Asserting test: `tests/test_kilo_fold3_item0.py`.

## `context_compaction` (`_compose/context_compaction.py`)

- **Status:** `de_scoped_fixture_only`
- **Live production callers:** none
- **Dashboard route:** `GET /api/executor/compaction-fixture` (returns `fixture_only: true`, `surface_status: "de_scoped_fixture_only"`)
- **Limitations:** Offline library and reference fixture only. No live long-session auto-compaction trigger, no live gateway compaction POST flow, no dashboard tab state showing live compaction history. Unkeyed SHA-256 seal (`comp:<sha256>`) is tamper-evident only, not keyed/tamper-proof.
- **Must not be claimed:** Never claim live compaction in docs, dashboard labels, verdicts, or inventories.

## `subagent_worktree` (`_compose/subagent_worktree.py`)

- **Status:** `de_scoped_fixture_only`
- **Live production callers:** none
- **Dashboard route:** `GET /api/executor/subagent-fixture` (returns `fixture_only: true`, `surface_status: "de_scoped_fixture_only"`)
- **Limitations:** Offline library and reference fixture only. No live Task spawning, no isolated child executor sessions, no live git worktree creation/apply/discard orchestration, no parent-cancellation propagation. Unkeyed SHA-256 seal (`subr:<sha256>`) is tamper-evident only, not keyed/tamper-proof.
- **Must not be claimed:** Never claim live subagent delegation or worktree parallelism in docs, dashboard labels, verdicts, or inventories.

## `session_protocol` (`_compose/session_protocol.py`)

- **Status:** `de_scoped_fixture_only`
- **Live production callers:** none
- **Dashboard route:** `GET /api/executor/session-fixture` (returns `fixture_only: true`, `surface_status: "de_scoped_fixture_only"`)
- **Limitations:** Offline library and reference fixture only. No live dashboard session create/resume/fork routes, no live persistent session store, no engine-driven slash-command dispatch. Unkeyed SHA-256 seal (`sess:<sha256>`) is tamper-evident only, not keyed/tamper-proof.
- **Must not be claimed:** Never claim live session create/resume/fork in docs, dashboard labels, verdicts, or inventories.
