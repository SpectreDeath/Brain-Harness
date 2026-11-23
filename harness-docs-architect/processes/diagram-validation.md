---
title: Diagrams-as-Code Preset Linting
status: verified
owner: harness-docs-architect
---

# Diagrams-as-Code Preset Linting

## Pipeline
- Standalone `pda_diagram_cli.py preset kubernetes_cluster` + `lint`: `  Providers: k8s`

## Check
Run `harness icm index objects processes --root .`, `harness icm audit .`, and `harness icm links .`.
