# Spawn Learning: security_and_forensics (phase6-pilot-forensics)

- **KI ID**: `ki-spawn-security_and_forensics-phase6-pilot-forensics`
- **Domain**: `security_and_forensics`
- **Status**: `adopted`
- **Source Spawn**: `spawn_harness-security-forensics_6af6d2c7` (`phase6-pilot-forensics`)
- **Proposal ID**: `prop_phase6-pilot-forensics_8171024e`

## Transferable Claim
- **Cue**: when claiming absence of findings during differential security or reverse-engineering audits
- **Lesson**: Gate every negative/absence claim through facet_engine.py claim-absence because partial or truncated facet coverage flips absence_claimable to False even when zero findings appear.
- **Evidence**: rea_toolkit_engine.py reported 9 providers; facet_engine.py returned absence_claimable=True on complete scope vs absence_claimable=False on truncated partial scope.

## Rationale
Phase 6 empirical pilot verification on harness-security-forensics.
