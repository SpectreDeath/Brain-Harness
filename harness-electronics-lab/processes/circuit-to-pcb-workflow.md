# Concept-to-PCB End-to-End Workflow (`circuit-to-pcb-workflow`)

Links: [Operational Contract](../CONTEXT.md) | [Runbook](../docs/RUNBOOK.md)

1. Query local tools or online video resource catalog (`elec_cli.py resources`).
2. Run hardware safety & sizing checks (`smd-decode`, `logic-check`, `mosfet-check`, `calc`).
3. Verify schematic ERC (`erc-check`) and solve DC/AC/Transient MNA behavior (`sim-dc`, `sim-ac`, `sim-transient`).
4. Audit breadboard/schematic/PCB parity (`multiview-sync`), JLCPCB DFM + 3D enclosure clearance (`bom-dfm`), and emit sealed `elecb:<sha256>` + `kg_triples/1`.
