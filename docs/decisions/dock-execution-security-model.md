# ADR: Repository Dock Execution Security Model (`shell=False` Default)

- **Date**: `2026-11-29`
- **Status**: Accepted
- **Scope**: `src/harness/services/dock/models.py`, `src/harness/services/dock/manifest.py`, `src/harness/services/dock/execution_mixin.py`, `src/harness/services/dock/safety.py`

## Context

`DefaultDockService` executes declarative steps defined in `dock.yaml` (and fallback generic repo manifests). Previously, `src/harness/services/dock/execution_mixin.py` executed every `step.command` via `subprocess.run(step.command, shell=True, ...)`, paired with regex denylist filtering (`src/harness/services/dock/safety.py`), scrubbed environment variables, and `approved_sha256` manifest drift checking. Live inspection of `dock.yaml` across Brain Harness and spawned domain harnesses showed that all declared commands are direct executable invocations (`python -m ...`, `python -c ...`, `pytest ...`) that do not require shell syntax.

## Decision

1. **Approved-Manifest Command Runner (Threat Model)**:
   - `DefaultDockService` is explicitly modeled as an **approved-manifest command runner** protected by `approved_sha256` drift detection, directory confinement, scrubbed environment variables, and regex safety checks — **not** an OS-level container or VM sandbox.
2. **`shell=False` by Default**:
   - `DockStep.shell` defaults to `False`.
   - When `step.shell` is `False`, `src/harness/services/dock/execution_mixin.py` tokenizes `step.command` with `shlex.split(step.command, posix=True)`, resolves `argv[0]` against the scrubbed `PATH` via `shutil.which`, and calls `subprocess.run(argv, shell=False, ...)`.
   - Shell metacharacters (`&&`, `||`, `;`, `|`, `>`, `$(...)`) are passed as literal arguments rather than interpreted by the OS shell, preventing shell-chaining bypasses of `src/harness/services/dock/safety.py`.
3. **Explicit Per-Step `shell: true` Opt-In**:
   - Steps in `dock.yaml` that genuinely require shell pipelines or shell builtins may declare `shell: true`. Because `approved_sha256` hashes the full `dock.yaml` bytes, any change to `shell` or `command` invalidates prior approval until re-approved.
