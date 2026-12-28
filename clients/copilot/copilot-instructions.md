# Q-One-Plugin Copilot Instructions

Use the `qone-plugin` MCP server and its single-source skills when authoring, inspecting, or validating **Q-One Desktop** Draft Drawings.

## Available Skills

- `qone-draft-authoring`: Core Q-One Desktop Draft lifecycle (`list_open_projects`, `list_drafts`, `create_draft_drawing`, `write_draft_source`, `update_draft_model3d`, `update_draft_drawing2d`, `capture_draft_viewport`), read-only `qone_query_model_db` inspection/diffing, and `qone_check_step` validation.
- `qone-mcad-opensource`: Parametric 3D B-Rep modeling and 2D orthographic PDF/DXF drawing generation via `exec_cad_script`, `generate_2d_drawing`, and `setup_opensource_env`.
- `qone-cots`: Parametric ISO/DIN fasteners and bearings plus local COTS STEP library lookup via `cots_generate_or_fetch`.
- `qone-mcad-commercial`: Commercial MCAD bridge status and session handoffs (`solidworks`, `nx`, `creo`, `onshape`, `autodesk`) via `mcad_commercial_status` and `mcad_commercial_session`.
- `qone-ecad`: ECAD capability probes and board inspection (`kicad`, `allegro`, `altium`, `ngspice`) via `ecad_status` and `ecad_inspect_board`.
- `qone-simulation`: CAE solver discovery and pre-solve STEP validation (`calculix`, `gmsh`, `ansys`, `abaqus`, `nastran`) via `cae_simulation_status` and `cae_run_analysis`.

## Engineering Guardrails

1. Always run `qone_status()` and `qone_discover_capabilities()` before domain actions.
2. Validate every generated or modified `.step` file with `qone_check_step` before syncing to Q-One Desktop.
3. Pin a baseline in `qone_query_model_db` before scoped edits and verify `action="diff"` afterward.
4. Never fabricate FEA, SPICE, mass, or geometry metrics when a solver or desktop bridge is offline or unconfigured.
5. Do not silently substitute open-source tools when a commercial MCAD/ECAD/CAE suite was explicitly requested.
