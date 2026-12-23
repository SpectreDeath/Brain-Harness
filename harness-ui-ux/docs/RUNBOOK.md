# Operations Runbook (`harness-ui-ux`)

## Verification Commands
```powershell
python _tools/audit_docs.py
python -m pytest -q tests
```

## Failure Modes & Exit Codes
- Exit `0`: Command succeeded (and all a11y gates passed when `--gate` is set).
- Exit `1`: Accessibility gate failed under `check-a11y --gate`.
- Exit `2`: Malformed JSON, disallowed executable key in pattern index, escaping path/symlink, missing root/file, or bundle checksum mismatch (`failure_kind` reported on stderr).

## Operational Notes
- Pattern index files are strictly parsed via `json.loads`; never add executable snippets or non-schema keys.
- Symlink-escape unit test in `tests/test_inventory.py` skips cleanly on Windows hosts without symlink creation privileges.
