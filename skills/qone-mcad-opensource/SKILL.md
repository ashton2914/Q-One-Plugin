---
name: qone-mcad-opensource
description: Create parametric 3D B-Rep parts and 2D orthographic PDF/DXF drawings using open-source MCAD engines (Build123d, CadQuery, FreeCAD, OpenSCAD) and sync them to Q-One Desktop Drafts.
---

# Q-One Open-Source MCAD & 2D Drawing Workflow

Use this skill for zero-license 3D mechanical CAD modeling and 2D orthographic drawing generation via the `mcad_opensource` adapter.

## 1. Supported Engines & Environment Setup

Supported engines in `exec_cad_script`:
- `build123d` (Python B-Rep — recommended default for parametric parts & assemblies)
- `cadquery` (Python B-Rep)
- `freecadcmd` (headless FreeCAD CLI)
- `openscad` (CSG/mesh & OpenSCAD CLI)

If an engine is missing:
1. Call `setup_opensource_env(dry_run=True)` to inspect install status for `build123d` and `ezdxf`.
2. Only run `setup_opensource_env(dry_run=False, install=True)` when the user requests automatic installation into the plugin environment.

## 2. Parametric 3D Modeling (`exec_cad_script`)

Use `exec_cad_script` to run a bounded subprocess CAD script and optionally index and push results:

- Pass `engine="build123d"` (or `"cadquery"`, `"freecadcmd"`, `"openscad"`), `script` (inline code) or `script_path`.
- Provide `step_path` for the output `.step` file. Relative paths are resolved cleanly and indexed into `qone_query_model_db`.
- When pushing directly to Q-One Desktop, also pass:
  - `drawing_id`: target Draft Drawing ID
  - `project_id`: optional project ID
  - `entry_path`: logical source path in the Draft (for example `src/bracket.py`)
  - `pdf_path` / `dxf_path`: optional 2D artifacts to attach in the same sync
  - `summary`: concise change note for Draft revision history

### Authoring Best Practices

- Define named dimensions (`wall_thickness_mm`, `hole_diameter_mm`, `flange_width_mm`, `fillet_radius_mm`) at the top of the script.
- Model realistic manufacturing geometry: wall thickness, mounting bosses, ribs, chamfers/fillets, and fastener clearances instead of bare primitive blocks.
- Keep scripts deterministic and self-contained; avoid interactive GUI calls inside headless runs.

## 3. 2D Orthographic Drawings (`generate_2d_drawing`)

Use `generate_2d_drawing` to produce vector PDF and optional DXF engineering sheets:

- `output_pdf_path`: target `.pdf` path (required)
- `output_dxf_path`: optional `.dxf` output path
- `step_path`: source `.step` file used to derive exact orthographic geometry/extents
- `part_name`, `part_number`, `revision`: title block metadata
- `views`: orthographic view list (for example `["front", "top", "right", "iso"]`)
- `drawing_id`, `project_id`, `summary`: optional Q-One Desktop sync fields

## 4. Verification Loop

1. Run `qone_check_step(step_path=...)` to verify `ISO-10303-21` header, valid solid count, bounding box, and zero unexpected interference.
2. Query `qone_query_model_db` (`action="diff"` against a pinned baseline) to confirm dimensional intent and guard against collateral part changes.
3. Capture and inspect Q-One Desktop 3D/2D viewports (`capture_draft_viewport`) after syncing.
