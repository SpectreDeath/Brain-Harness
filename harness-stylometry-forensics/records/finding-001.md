---
title: Baseline Stylometric & Watermark Fixture Audit
status: verified
description: Verified offline pipeline triage across sample_suspect.txt and sample_watermarked.txt.
---

# Baseline Stylometric & Watermark Fixture Audit

## Context
Executed `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py run-pipeline fixtures/stylo_manifest.json --detail summary` over pure-stdlib `stylo_core`.

## Check
Verify `stylob:<sha256>` bundle checksum, `author_mercer` candidate ranking, and zero-width Unicode marker detection (`U+200B`) in `fixtures/sample_watermarked.txt`.
