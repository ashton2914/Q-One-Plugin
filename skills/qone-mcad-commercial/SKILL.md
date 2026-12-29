---
name: qone-mcad-commercial
description: Inspect commercial MCAD bridge availability, directly control live Windows PTC Creo sessions via native pfcls VB API COM, and manage non-destructive SolidWorks, NX, Creo, Onshape, and Autodesk session handoffs to Q-One Draft Drawings.
---

# Q-One Commercial MCAD Integration Workflow

Use this skill when the user requests a commercial desktop or cloud MCAD suite (`creo`, `solidworks`, `nx`, `onshape`, `autodesk`) or works with native commercial MCAD files.

## 1. Suite Status & Configuration Check

1. Call `mcad_commercial_status()` first to inspect native local PTC Creo COM readiness (`details.creo`) as well as `QONE_COMMERCIAL_MCAD_URL` and supported suite availability.
2. For **PTC Creo on Windows**:
   - Native direct control uses `pfcls.pfcAsyncConnection` (Creo VB API COM) inside a bounded helper subprocess.
   - Prerequisites: Creo VB API registered (`vb_api_register.bat` as Administrator), `PRO_COMM_MSG_EXE` discoverable, `pywin32` installed, and a running `xtop.exe` session.
   - If `pywin32` is missing, call `creo_setup(dry_run=True)` first; only pass `dry_run=False, install=True` when the user authorizes provisioning `~/.qone-plugin/creo-venv`.
3. Do **not** silently fall back to open-source CAD (`mcad_opensource`) when the user specifically requested a commercial MCAD suite.
   - If the requested suite is unavailable or unconfigured, surface the exact missing prerequisite (`vb_api_register.bat`, `pywin32`, `QONE_COMMERCIAL_MCAD_URL`) and ask whether the user wants to configure it or explicitly switch to `mcad_opensource`.

## 2. Live PTC Creo Direct Control (`suite="creo"`)

Use `mcad_commercial_session(suite="creo", action=..., ...)` for structured operations:
- `list_sessions`: List running `xtop.exe` processes and readiness without touching GUI.
- `attach_live` / `session_info`: Non-destructively attach to the open Creo session and inspect working directory and active model.
- `list_models` / `get_model_info`: Inspect loaded models, bounding box, mass/volume properties, parameters, and feature list (indexed into `qone_query_model_db`).
- `import_step`: Import a neutral `.step`/`.stp` into Creo as a native `.prt` (or `.asm`), apply named parameters, regenerate, and display/activate it in Creo.
- `assemble_component`: Assemble a loaded component `.prt` into the active `.asm` at a given `[x, y, z]` translation and optional `3x3` rotation matrix.
- `export_step`: Export the active/named Creo model to AP214/AP242 `.step`, automatically run `qone_check_step`, and optionally push to a Q-One Desktop Draft via `drawing_id`.
- `export_pdf`: Silently export the active/named Creo `.drw` (or model) to `.pdf` with `PDFOPT_LAUNCH_VIEWER = False` by default (preventing OS PDF viewer popups), and optionally push to a Q-One Desktop Draft via `drawing_id`.
- `capture_viewport`: Export a raster image (`.jpg`/`.tif`/`.bmp`) of the active Creo window.

For custom native Creo VB API operations, use `creo_execute_python(script=..., model_name=...)` where `conn`, `session`, `model`, `win32com`, and `result` dict are injected into a bounded subprocess.

### 2D Drawing (`.drw`) Iteration Guardrail

- **Use `capture_viewport` during layout iterations**: When iterating on 2D `.drw` view placement, scaling, section views, or dimension annotations, inspect visual progress via silent `capture_viewport` (`.jpg`) instead of repeatedly exporting PDFs.
- **Export PDF once at delivery**: Call `export_pdf` (`launch_viewer=False`) only when the `.drw` layout is ready for delivery or Q-One sync. If writing custom `pfcPDFExportInstructions` via `creo_execute_python`, always set `PDFOPT_LAUNCH_VIEWER` (`OptionType = 5`) to `False`.

## 3. Non-Destructive Session & Q-One Handoff Rules

- **Preserve Live Documents**: Attach non-destructively to open writable documents; use working copies for locked, read-only, or PDM/PLM-controlled files. Never terminate running `xtop.exe` processes or close unrelated user tabs.
- **Neutral Exchange to Q-One Desktop**: Export neutral `AP214`/`AP242` `.step` and 2D `.pdf`/`.dxf` artifacts from the commercial suite, validate `.step` exports with `qone_check_step`, and push them into Q-One Desktop Draft Drawings via `drawing_id`.
- **Restore View State**: Restore active work parts, visibility, and temporary section views after inspection or export.
