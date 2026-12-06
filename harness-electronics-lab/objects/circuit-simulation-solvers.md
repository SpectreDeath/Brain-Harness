# Circuit Simulation & MNA Solvers (`circuit-simulation-solvers`)

Links: [Operational Contract](../CONTEXT.md) | [Architecture](../docs/ARCHITECTURE.md)

Pure-stdlib Modified Nodal Analysis (MNA) solvers implemented in `_tools/elec_core/circuit_sim.py`:
- **Schematic ERC (`audit_schematic_erc`):** Ground presence, floating single-pin nets, shorted sources, unprotected LEDs, voltage-domain mismatches.
- **DC MNA (`solve_dc_mna`):** Gaussian elimination with partial pivoting + piecewise-linear `D`/`LED` forward clamping.
- **AC Bode MNA (`solve_ac_bode`):** Complex-arithmetic sweep computing dB gain, phase (deg), and `-3dB` cutoff.
- **Transient Scope (`simulate_transient`):** Backward-Euler time stepping with capacitor/inductor companion models for step, sine, and pulse sources.
