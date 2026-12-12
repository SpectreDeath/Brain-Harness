# phase6-pilot-forensics

- adopted: `harness-security-forensics`  (run `spawn_harness-security-forensics_6af6d2c7`)
- components: 5 skills; 1,371 always-on chars

## Why this was chosen
Phase 6 empirical pilot verification on harness-security-forensics.

## Transferable lesson
- **cue**: when claiming absence of findings during differential security or reverse-engineering audits
- **lesson**: Gate every negative/absence claim through facet_engine.py claim-absence because partial or truncated facet coverage flips absence_claimable to False even when zero findings appear.
- **evidence**: rea_toolkit_engine.py reported 9 providers; facet_engine.py returned absence_claimable=True on complete scope vs absence_claimable=False on truncated partial scope.
