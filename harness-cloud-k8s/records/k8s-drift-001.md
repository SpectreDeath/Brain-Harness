---
title: Kubernetes Manifest Drift & Security Context Record
status: active
description: Audited non-compliant vs hardened Deployment manifests and Prometheus telemetry exposition.
---

# Kubernetes Manifest Drift & Security Context Record

## Findings
- Baseline manifest: lint_valid=`False`, resource_compliant=`False`, sec_findings=`1`
- Hardened manifest: lint_valid=`True`, resource_compliant=`True`, sec_findings=`0`
- Prometheus text exposition lines: `6`
