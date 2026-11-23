---
title: Karpathy Minimalism & Surgical Coding Guardrails
status: verified
description: Distilled coding-agent behavioral constraints from andrej-karpathy-skills.
---

# Karpathy Minimalism & Surgical Coding Guardrails

## Claim
Coding agents avoid speculative abstractions when forced to state assumptions explicitly and limit code to minimum complexity.

## Verbatim Evidence
- "Minimum code that solves the problem. Nothing speculative." (karpathy_claude)
- "No abstractions for single-use code." (karpathy_claude)

## Check
Run `harness icm quotes .` to verify verbatim alignment against `sources/raw/karpathy_claude.txt`.
