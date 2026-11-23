---
title: Offline Disaster Simulation Verification
status: verified
owner: harness-geospatial-gis
---

# Offline Disaster Simulation Verification

## Executions
- Standalone `disaster_sim_engine.py --demo-quake`: keys=`['earthquake', 'grid', 'obb']`

## Check
Run `harness icm index objects processes --root .`, `harness icm audit .`, and `harness icm links .`.
