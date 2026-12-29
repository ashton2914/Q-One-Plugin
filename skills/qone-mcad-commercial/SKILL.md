---
name: qone-mcad-commercial
description: Inspect commercial MCAD bridge availability, directly control live Windows PTC Creo sessions (3D, Windchill, 2D .drw authoring, template symbols, silent mono PDF export, optional persistent worker), and manage non-destructive SolidWorks, NX, Creo, Onshape, and Autodesk handoffs to Q-One Draft Drawings.
---

# Q-One Commercial MCAD Integration Workflow

Use this skill when the user requests a commercial desktop or cloud MCAD suite (`creo`, `solidworks`, `nx`, `onshape`, `autodesk`) or works with native commercial MCAD files.

## 1. Suite Status & Configuration Check

1. Call `mcad_commercial_status()` first to inspect native local PTC Creo COM readiness (`details.creo`) as well as `QONE_COMMERCIAL_MCAD_URL` and supported suite availability.
2. For **PTC Creo on Windows**:
   - Native direct control uses `pfcls.pfcAsyncConnection` (Creo VB API COM) via isolated subprocess or optional persistent localhost worker (`creo_worker_control`).
   - Prerequisites: Creo VB API registered (`vb_api_register.bat` as Administrator), `PRO_COMM_MSG_EXE` discoverable, `pywin32` installed, and a running `xtop.exe` session.
   - If `pywin32` is missing, call `creo_setup(dry_run=True)` first; only pass `dry_run=False, install=True` when the user authorizes provisioning `~/.qone-plugin/creo-venv`.
3. Do **not** silently fall back to open-source CAD (`mcad_opensource`) when the user specifically requested a commercial MCAD suite.

## 2. Live PTC Creo Direct Control (`suite="creo"`)

### Session, Windchill & 3D Operations (`mcad_commercial_session`)
- `list_sessions` / `attach_live` / `session_info`: Non-destructively attach to the open Creo session.
- `windchill_info`: Inspect authenticated Windchill servers, active workspace, and Creo config options (`pro_format_dir`, `pro_symbol_dir`, `template_drawing`, `start_model_dir`).
- `retrieve_model`: Read-only retrieve a local file (auto-stripping `.1`/`.2` version suffix) or Windchill path (`wtpub://<server_alias>/...` or `wtws://<server_alias>/...`).
- `list_models` / `get_model_info`: Inspect loaded models, bounding box, mass/volume, parameters, and features (indexed into `qone_query_model_db`).
- `get_material` / `set_material` / `run_macro`: Read/assign part material & principal unit system or execute Creo mapkey macros (`Session.RunMacro`) for live Creo Simulate handoff.
- `import_step` / `assemble_component`: Import `.step` as native `.prt`/`.asm` and assemble into an active `.asm`.
- `export_step`: Export AP214/AP242 `.step`, run `qone_check_step`, and optionally push to Q-One Desktop via `drawing_id`.
- `export_pdf`: Silently export `.drw`/model to `.pdf` (`launch_viewer=False`, `color_depth="mono"` by default so dark-theme edges never render white-on-white).
- `capture_viewport`: Captures 3D raster screenshots (`.jpg`/`.tif`/`.bmp`); **automatically falls back to silent monochrome `export_pdf`** when the active window is a 2D `.drw` drawing.

### High-Level 2D Drawing (`.drw`) Authoring
Prefer the built-in generic tools over hand-written `creo_execute_python`:
- `creo_create_drawing(part_path, drawing_name, format_path, template_name, views, scale, parameters, show_model_annotations, save)`: Auto-discovers the session's `template_drawing` when `template_name` is omitted, applies optional Windchill/local `.frm` format, centers views inside the usable zone (excluding borders, notes, revision table, and title block), and fills title-block parameters.
- `creo_annotate_drawing(model_name, annotations, view_titles, auto_from_layout, associative, views, scale, sheet_num, id_symbol_name, id_prompts, auto_detect_id_symbol, default_badge, feature_badge, save)`: Defaults to `associative=True`, creating **real model-associative PTC Creo 2D drawing dimensions** (`IDpfcDrawing.CreateDrawingDimension`) bound to actual 3D B-Rep edges/arcs (`ITEM_EDGE`) and `SelView2D`, with native tolerances (`pfcDimTolSymmetric` / `pfcDimTolPlusMinus`) and sheet-scoped Dimension IDs (`101`, `102`, ...). Reports `associative_count`, `cosmetic_count`, `symbol`, and kernel-measured `dim_value` for each dimension. Pass caller/template symbol names discovered via `list_symbols` (forced non-interactive via `SetGroups(1, None)`); omits symbols and falls back to `[101]` plain text when none are specified.
- `mcad_commercial_session(suite="creo", action="list_symbols" | "place_symbol" | "show_model_annotations" | "set_drawing_params", ...)`: Inspect/place template-defined symbols, show native 3D driving dimensions via `pfcDrawingDimensionShowInstructions` (`dim_item.Show(show_instr)`), and update title-block parameters.

### Optional Persistent Worker (P2)
- `creo_worker_control(action="status" | "start" | "stop", port=18796)`: Start a localhost-only token-authenticated COM worker to reuse the warm Creo connection across rapid multi-step 2D/3D edits. `run_creo_action` automatically routes to it when running and transparently falls back to subprocess if unreachable.

### Async COM Guardrails (Critical)
- **Never** run workbench-switching UI macros (`ProCmdSimul`, `ProCmdMech`, `ProCmdAnsys`) via `Session.RunMacro` over async COM (verified Creo 10.0.3.0 `EXCEPTION_ACCESS_VIOLATION` crash in `libui_sh`).
- **Model-associative `CreateDrawingDimension` recipe (verified non-blocking in Creo 10)**: use `MpfcSelect.CreateModelItemSelection(edge, None)` with `sel.SelView2D = view`, `pfcDimensionSenses` with `pfcEmptyDimensionSense.Create()`, `pfcVector2D` (NOT `pfcPoint2D`) for `TextLocation`, and `pfcDrawingDimCreateInstructions.Create(sels, senses, pt, hint)`. Read `dim.IsAssociative` directly on the returned `IDpfcDimension2D` (do NOT call `drw.IsDimensionAssociative(dim)`, which raises COM Type mismatch).
- **Always** call `instr.SetGroups(1, None)` (`DETAIL_SYMBOL_GROUP_ALL`) when creating `pfcDetailSymbolInstInstructions` so multi-group symbols never trigger an interactive modal dialog.
- **Always** activate the drawing window (`drw.Display(); win.Activate()`) before `drw.CreateView(...)`.
- Drawing and template names passed to `CreateDrawingFromTemplate` must be `<= 31` characters.
- During `.drw` layout iterations, inspect via `capture_viewport` (auto-routes to silent mono PDF) or `export_pdf(launch_viewer=False)`. Never enable `launch_viewer=True` unless the user explicitly asks to open the PDF viewer.

## 3. Non-Destructive Session & Q-One Handoff Rules
- Preserve live user documents; never terminate `xtop.exe` or overwrite unsaved user tabs.
- Validate `.step` exports with `qone_check_step` and sync to Q-One Desktop Drafts via `drawing_id`.
