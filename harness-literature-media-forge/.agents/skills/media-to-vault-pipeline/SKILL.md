---
name: media-to-vault-pipeline
description: Extract video dialogue, distill factual claims and procedural workflows, verify isnad provenance, and scaffold verified skills and Knowledge Items. Do not use for general video editing or entertainment media.
---

# Media to Vault Pipeline: Multimedia Transcript to Verified Skill

`media-to-vault-pipeline` automates the end-to-end operational workflow for extracting spoken audio dialogue from YouTube and technical videos, executing dual-lens cognitive distillation (Rule 41), validating isnad claim provenance, committing canonical dual-file Knowledge Items (Rule 40), and scaffolding production agent skills.

## Dependencies

This workflow coordinates and reuses the following core skills:
- `youtube-transcript-fetcher` (external Prime skill): Extracts timestamped dialogue and captions via isolated subprocess.
- [`multimedia-intelligence-forge`](../multimedia-intelligence-forge/SKILL.md): Executes deep audio/video extraction pipelines.
- `media-mind-forge` (external Prime skill): Unifies literature distillation with introspective reflection.
- `epistemic-isnad-audit` (external Prime skill): Verifies unbroken provenance chains for factual claims.
- [`deep-skill-forge`](../deep-skill-forge/SKILL.md): Scaffolds slotted domain skills from distilled literature.
- `agent-skill-sdlc` (external Prime skill): Enforces schema validation and zero-fork configurations.

## Quick Start

```bash
# Run the end-to-end literature and media distillation pipeline
python .agents/skills/book-to-skill-forge/scripts/lit_cli.py run-pipeline fixtures/lit_manifest.json --detail summary

# Distill a chapter or transcript into dual-lens seams
python .agents/skills/book-to-skill-forge/scripts/lit_cli.py dual-lens --source-text fixtures/sample_chapter.md --output %TEMP%/distilled_seams.json

# Verify verbatim claim quotes against transcript cues
python .agents/skills/book-to-skill-forge/scripts/lit_cli.py verify-vault --transcript fixtures/sample_transcript.vtt --claims %TEMP%/distilled_seams.json --output %TEMP%/verified_vault.json

# Export knowledge graph triples and inspect bundle
python .agents/skills/book-to-skill-forge/scripts/lit_cli.py kg-export --manifest fixtures/lit_manifest.json --output %TEMP%/kg_triples.json
python .agents/skills/book-to-skill-forge/scripts/lit_cli.py inspect-bundle %TEMP%/bundle.json
```

## Utility Scripts

This workflow delegates to `../book-to-skill-forge/scripts/lit_cli.py` (backed by `_tools/lit_core`):

- `run-pipeline`: Executes the end-to-end literature and media distillation pipeline from a manifest JSON.
- `dual-lens`: Partitions unstructured text/transcripts into epistemic and procedural seams per Rule 41.
- `verify-vault`: Validates claim quotes against transcript cues and timestamps.
- `tfidf-links`: Computes TF-IDF cosine links across literature and transcript items.
- `kg-export`: Exports distilled claims and links as `kg_triples/1`.
- `inspect-bundle`: Verifies bundle integrity and receipts.

## Workflow Stages

### Stage 1: Transcript Ingestion
Extract full spoken dialogue, speaker segments, and video timestamps using `youtube-transcript-fetcher` with automated exponential backoff on transient errors.
> **Completion criterion**: Comprehensive timed dialogue JSON written to output with zero truncated segments.

### Stage 2: Dual-Lens Cognitive Distillation
Bifurcate raw transcript data across the two foundational seams: epistemic principles (facts, mental models) and procedural rules (actions, decision trees) per Rule 41.
> **Completion criterion**: Structured JSON containing partitioned claims and actionable procedural rubrics.

### Stage 3: Isnad Provenance Verification
Verify unbroken chain-of-custody for each extracted claim against source timestamps or literature references using `epistemic-isnad-audit`.
> **Completion criterion**: All claims achieve $\ge 0.85$ isnad confidence with timestamp anchors verified.

### Stage 4: Mandatory Checkpoint
Generate an interactive HTML visual brief summarizing extracted knowledge items and proposed skill architectures. Await explicit user confirmation before modifying persistent state.
> **Completion criterion**: Explicit user confirmation received before committing to Knowledge Vault or scaffolding skills.

### Stage 5: Vault Commit & Skill Scaffolding
Persist canonical dual-file directories under `.harness/knowledge/<ki_id>/` (Rule 40) and scaffold compliant agent skills under `.agents/skills/<name>/` (Rule 44).
> **Completion criterion**: Validated Knowledge Item committed and compliant agent skill registered with zero linter errors.

## Visual Brief

When transcript distillation completes, generate an interactive HTML visual brief at `%TEMP%/media-vault-review-<timestamp>.html` rendering the dual-lens seam diagram, claim isnad lineage, and preview cards.

## Rate Limiting

The CLI script implements built-in rate limiting (default 2 requests per second) with file-lock synchronization and exponential backoff on HTTP 429 errors to prevent API quota exhaustion during batch ingestion.

## Anti-Patterns

- **Single Flat Knowledge Dump** — Dumping flat JSON arrays directly into `.harness/knowledge/` instead of the canonical dual-file directory format (Rule 40).
- **Unverified Isnad Claims** — Promoting extracted statements into persistent memory without timestamp anchors or source citations.
- **Unpartitioned Transcript Bloat** — Generating agent skills directly from raw dialogue without bifurcating epistemic ground truth from procedural action rubrics (Rule 41).
- **Bypassing Visual Brief Checkpoint** — Creating persistent skills or modifying the vault without user review of extracted claims.
