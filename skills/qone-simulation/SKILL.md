---
name: qone-simulation
description: Check CAE simulation solver availability (CalculiX, Gmsh, ANSYS, Abaqus, Nastran), pre-validate STEP geometry, and enforce strict real-solver reporting.
---

# Q-One CAE Simulation Workflow

Use this skill for finite-element analysis (FEA), meshing, thermal, or multiphysics verification associated with Q-One Draft Drawings.

## 1. Solver & Bridge Discovery (`cae_simulation_status`)

1. Call `cae_simulation_status()` first to inspect local binaries (`ccx` for CalculiX, `gmsh` for Gmsh) and commercial solver bridge status (`QONE_CAE_BRIDGE_URL`).
2. Supported solvers: `calculix`, `gmsh`, `ansys`, `abaqus`, `nastran`.
3. When a commercial solver is requested (`ansys`, `abaqus`, `nastran`), do not silently substitute another solver without user approval.

## 2. Pre-Solve Geometry Validation

Before launching any mesh or solver run (`cae_run_analysis(solver=..., input_path=...)`):

1. Validate the input `.step` geometry with `qone_check_step(step_path=...)` to ensure watertight solids, non-zero volume, and zero unintended body interference.
2. Inspect part bounding boxes and component counts via `qone_query_model_db` so boundary conditions and load faces match real model dimensions.

## 3. Strict Real-Solver Policy

- **Zero Fabricated Results**: Never estimate or invent von Mises stress, displacement, natural frequency, temperature, or Factor of Safety numbers in place of an actual solver run.
- **Honest Blocker Reporting**: If `cae_run_analysis` returns `not_configured` or `pending_adapter`, report the missing solver binary (`ccx`, `gmsh`) or unconfigured `QONE_CAE_BRIDGE_URL` clearly and stop short of claiming verification.
- **Traceable Artifacts**: Link solver input decks, mesh assumptions, and summary metrics to the corresponding Draft Drawing revision when syncing to Q-One Desktop.
