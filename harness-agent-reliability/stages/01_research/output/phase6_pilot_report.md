# Phase 6 Pilot Report — Agent Reliability Harness

- **Normal Run 5-Level Verdicts:** `[('response', 'pass'), ('step', 'pass'), ('action', 'pass'), ('workflow', 'pass'), ('system', 'pass')]`
- **Fault-Expectation Run Verdicts:** `[('response', 'pass'), ('step', 'pass'), ('action', 'pass'), ('workflow', 'fail'), ('system', 'pass')]`
- **3-State Gate (0 false-success under fault):** `pass`
- **3-State Gate (1 false-success under fault):** `fail`
- **Uncertainty Boundary (`is_valid` / score):** `True` (`0.4685`)
- **Logprob Audit (`is_confident` / `avg_logprob`):** `True` (`-0.0533`)
