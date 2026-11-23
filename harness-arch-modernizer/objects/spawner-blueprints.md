---
title: HarnessSpawner Blueprint Engine
status: mapped
description: Slotted frozen blueprint recommender decoupled via service-layer skill_graph imports.
---

# HarnessSpawner Blueprint Engine

## Responsibilities
Ranks domain blueprints using `get_default_skill_registry` and `query_knowledge_and_skills` with VERIFIED-only KI gating.

## Module Sizes
Inventory (16 modules): __init__.py=94L, _blueprint_catalog.py=261L, _doc_templates.py=368L, blueprints.py=289L, constants.py=29L, diff_review.py=105L, doc_bundle.py=254L, engine.py=104L, helpers.py=200L, lifecycle_mixin.py=262L, materialize.py=217L, merge_mixin.py=236L, models.py=262L, persistence_mixin.py=158L, protocols.py=102L, tracking_mixin.py=183L

## Check
Run `harness icm index objects processes --root .` and `harness icm audit .`.
