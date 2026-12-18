# Operations Runbook: harness-literature-media-forge

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Provenance](PROVENANCE.md)

## Standalone Verification

Run directly inside harness-literature-media-forge/:

powershell
python _tools/audit_docs.py
python -m pytest -q tests

## Composition & Landscape Verification

Run from the repository root:

powershell
python _compose/compose_cli.py microkernel-check
python _compose/compose_cli.py list-connections
