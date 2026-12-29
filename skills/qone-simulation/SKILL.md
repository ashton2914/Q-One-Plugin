---
name: qone-simulation
description: Check CAE simulation solver availability (native PTC Creo Simulate, CalculiX, Gmsh, ANSYS, Abaqus, Nastran), discover/replay Creo Simulate studies with strict equilibrium verification, pre-validate STEP geometry, and enforce strict real-solver reporting.
---

# Q-One CAE Simulation Workflow

Use this skill for finite-element analysis (FEA), meshing, modal, buckling, thermal, or multiphysics verification associated with Q-One Draft Drawings.

## 1. Solver & Bridge Discovery (`cae_simulation_status`)

1. Call `cae_simulation_status()` first to inspect local binaries (`msengine` for native PTC Creo Simulate, `ccx` for CalculiX, `gmsh` for Gmsh), `creo_live_ready`, and commercial solver bridge status (`QONE_CAE_BRIDGE_URL`).
2. Supported solvers: `creo_simulate`, `creo_simulate_live`, `calculix`, `gmsh`, `ansys`, `abaqus`, `nastran`.
3. When a commercial solver is requested (`creo_simulate`, `ansys`, `abaqus`, `nastran`), do not silently substitute another solver without user approval.

## 2. Native PTC Creo Simulate Workflows

### Discover & Replay Saved Studies (No Live GUI Required)
1. Call `creo_simulate_discover_studies(search_dir=...)` to list saved `.mdb` + `.mcd` studies and summarize any existing `.rpt` reports.
2. Call `cae_run_analysis(solver="creo_simulate", input_path=<absolute .mdb path>, study_type="auto", strict_baseline=False)`:
   - Copies `.mdb` + `.mcd` into an isolated temp directory (never mutates source files or reuses stale `.rpt` outputs).
   - Supports `mmKs`, `mmNs`, `MKS`, and `IPS` unit systems and `static`, `modal`, `buckling`, and `thermal` reports.
   - Verifies `Run Completed`, non-empty `.s01`/`.d01` fields, and 3D `.r01` force equilibrium (`force_balanced`, `force_residual_n`, `reaction_n`) for single-load-set static studies.
   - Preserves all `** Warning:` blocks (including singularity warnings) and never confuses `strain_energy` with `max_principal_strain`.

### Live Creo Material & Macro Control (`creo_simulate_live`)
- Use `mcad_commercial_session(suite="creo", action="get_material" | "set_material" | "run_macro", ...)` or `cae_run_analysis(solver="creo_simulate_live", model_name=..., material_name=..., macro=..., input_path=...)`.
- **Crash Guardrail (Verified in Creo 10.0.3.0)**: **Never** call `Session.RunMacro` over async COM to switch workbenches (e.g. `ProCmdSimul` triggers `EXCEPTION_ACCESS_VIOLATION` in `libui_sh` / `libdui_sh`). The bridge blocks `ProCmdSimul`, `ProCmdMech`, and `ProCmdAnsys` by default (`error="unsafe_workbench_macro"`). Switch into Creo Simulate manually in the GUI; replay saved `.mdb` studies headlessly via `msengine`.
- **API Boundary (Honest Reporting)**: PTC's `pfcls` VB API exposes live material assignment, unit systems, and non-workbench mapkey macros (`Session.RunMacro`), and Creo ships batch `msengine.bat`/`msengine.exe`, `mstruct.bat`, and `mtherm.bat`. Authoring brand-new Creo Simulate loads/constraints from scratch without an `.mdb` requires either a Creo GUI/mapkey macro or C++ Creo TOOLKIT (`ProMech*`).

## 3. Pre-Solve Geometry Validation (New STEP Work)

1. Validate the input `.step` geometry with `qone_check_step(step_path=...)` to ensure watertight solids, non-zero volume, and zero unintended body interference.
2. Inspect part bounding boxes and component counts via `qone_query_model_db` so boundary conditions and load faces match real model dimensions.

## 4. Strict Real-Solver Policy

- **Zero Fabricated Results**: Never estimate or invent von Mises stress, displacement, natural frequency, temperature, or Factor of Safety numbers in place of an actual solver run.
- **Honest Blocker Reporting**: If `cae_run_analysis` returns `not_configured`, `pending_adapter`, or `verification_failed`, report the exact blocker clearly and stop short of claiming verification.
- **Traceable Artifacts**: Link solver input decks, mesh assumptions, and summary metrics to the corresponding Draft Drawing revision when syncing to Q-One Desktop.
