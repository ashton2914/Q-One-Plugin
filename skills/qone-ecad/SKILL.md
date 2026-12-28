---
name: qone-ecad
description: Probe ECAD toolchains (KiCad, Allegro, Altium, Ngspice), inspect PCB/schematic readiness, and hand off neutral ECAD-MCAD artifacts to Q-One Draft Drawings.
---

# Q-One ECAD & Co-Design Workflow

Use this skill for PCB layout, schematic review, analog SPICE checks, and ECAD-MCAD mechanical envelope co-design with Q-One Desktop.

## 1. Capability Probe (`ecad_status`)

1. Call `ecad_status()` to check installed local binaries (`kicad-cli`, `ngspice`) and bridge configuration (`QONE_ECAD_BRIDGE_URL`).
2. Supported ECAD suites: `kicad`, `allegro`, `altium`, `ngspice`.
3. If the requested suite or bridge reports `not_configured` or `pending_adapter`, report the exact missing binary or `QONE_ECAD_BRIDGE_URL` configuration rather than fabricating DRC/ERC or simulation results.

## 2. Board Inspection (`ecad_inspect_board`)

Call `ecad_inspect_board(suite=..., board_path=...)` to query board readiness and bridge status for a target PCB or schematic file.

## 3. ECAD-MCAD Co-Design Rules for Q-One Drafts

- **Keep Central Libraries Read-Only**: Never mutate shared component libraries or vault repositories during inspection.
- **Neutral Handoff**: Export board outlines, component keepouts, and 3D PCB assemblies as neutral `.step`, `.dxf`, and `.pdf` drawings.
- **Cross-Check Mechanical Fit**: Validate exported board `.step` models with `qone_check_step` and check enclosure clearances against mechanical parts using `qone_query_model_db` before syncing to Q-One Desktop Drafts.
- **No Fabricated Electrical Data**: Never invent DRC pass/fail counts, impedance numbers, or SPICE waveforms when `ngspice` or the configured ECAD bridge did not run.
