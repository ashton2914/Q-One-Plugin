---
name: qone-cots
description: Resolve ISO/DIN parametric fasteners and bearings or search a local COTS STEP library via cots_generate_or_fetch for Q-One assemblies.
---

# Q-One Parametric COTS Hardware & STEP Library

Use this skill when sourcing standard mechanical hardware (bolts, socket cap screws, hex nuts, deep-groove ball bearings) or reusing a local COTS `.step`/`.stp` library via `cots_generate_or_fetch`.

## 1. Supported Parametric Standards

`cots_generate_or_fetch` provides deterministic dimensional specifications and optional STEP export for:

- `hex_bolt` (default `ISO 4017`) — metric sizes `M3`, `M4`, `M5`, `M6`, `M8`, `M10`, `M12`, `M16`, plus `length_mm`
- `socket_cap_screw` (default `ISO 4762`) — metric sizes `M3` through `M16`, plus `length_mm`
- `hex_nut` (default `ISO 4032`) — metric sizes `M3` through `M16`
- `ball_bearing` (default `DIN 625` / ISO 15) — standard codes `608`, `6000`, `6001`, `6002`, `6200`, `6201`, `6202`, `6203`, `6204`

## 2. Local COTS STEP Library Lookup

Before generating simplified parametric geometry, check whether a manufacturer or project `.step`/`.stp` file already exists locally:

- Pass `library_dir="/path/to/cots_library"` or configure `QONE_COTS_LIBRARY_DIR`.
- Provide `query` (for example `"M6x20 socket cap"`) or `part_type` + `size` + `standard` + `length_mm`.
- When a matching `.step`/`.stp` file is found in the local library and `output_step_path` is provided, the matched STEP file is copied/exported cleanly to `output_step_path`.

## 3. STEP Export & Validation

- Pass `output_step_path` to export a 3D STEP model when `build123d`/`OCP` is installed.
- Set `require_step=True` if a valid 3D STEP file is mandatory for the downstream assembly or Draft upload.
- If no B-Rep kernel is installed and no local library STEP matches, the tool returns dimensional specs and reports `step_export_available: false`—never fabricate a STEP file or bypass missing geometry.
- Run `qone_check_step(step_path=output_step_path)` before mating COTS parts into a Q-One Draft assembly.
