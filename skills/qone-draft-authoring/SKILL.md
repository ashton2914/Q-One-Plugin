---
name: qone-draft-authoring
description: Author, validate, inspect, and sync parametric 3D/2D Draft Drawings in Q-One Desktop via the Q-One-Plugin MCP toolchain and Q-One Desktop HTTP MCP bridge.
---

# Q-One Draft Authoring Workflow

Use this skill when creating, modifying, validating, or reviewing Draft Drawings in **Q-One Desktop** through `Q-One-Plugin`.

## 1. Environment & Capability Discovery

1. Call `qone_status()` and `qone_discover_capabilities()` before running domain tools.
2. Verify whether **Q-One Desktop** is reachable at `http://127.0.0.1:47891/mcp` (override via `QONE_MCP_URL`).
   - If Q-One Desktop requires authentication, configure `QONE_MCP_API_KEY` via environment variable or OS keyring (`keyring` service `qone-plugin`, key `QONE_MCP_API_KEY`). Never paste or echo secret values in chat.
   - If Q-One Desktop is offline, report the exact connection status rather than fabricating project or drawing state.
3. Inspect available adapters and local toolchains (`mcad_opensource`, `cots`, `mcad_commercial`, `ecad`, `cae_simulation`) before choosing a modeling path.

## 2. Q-One Desktop Draft Lifecycle

When working against a live Q-One Desktop project:

1. **Discover Projects & Drafts**: Query Q-One Desktop MCP (`list_projects`, `list_drafts`) to locate the target `projectId` and existing `drawingId` (`Draft A`, `Draft B`, etc.).
2. **Create or Target a Draft**: Use `create_draft_drawing` when starting a new draft (`projectId`, `partId`, `version`, `filename`, `adapterId`, `entryPath`, `actor="ai"`).
3. **Sync Parametric Sources & Artifacts**:
   - Write parametric source files via `write_draft_source` (`drawingId`, `path`, `kind`, `content`).
   - Push validated neutral 3D `.step` artifacts via `update_draft_model3d` (`drawingId`, `filePath`, `summary`, `actor="ai"`).
   - Push 2D orthographic `.pdf` and optional `.dxf` drawings via `update_draft_drawing2d` (`drawingId`, `pdfPath`, `dxfPath`, `pageCount`, `summary`, `actor="ai"`).
4. **Visual Inspection**: Capture live 3D and 2D viewport renders via `capture_draft_viewport` (`drawingId`, `mode="3d" | "2d"`) and inspect them directly before declaring an edit complete.

## 3. Model DB Inspection, Baselines & Scope Diffing

Use `qone_query_model_db` for fast, read-only SQLite inspection of indexed CAD snapshots:

- `action="schema"`: Inspect available tables (`meta`, `components`, `bodies`, `faces`) and row counts.
- `action="query"` with `sql="..."` or `queries={label: sql}`: Run `SELECT` / `WITH` / `EXPLAIN` queries only (mutations are rejected).
- `action="pin_baseline"`: Pin the current model snapshot before a scoped edit.
- `action="diff"` with `declared_scope=["part_name"]`, `position_tolerance_mm=0.05`, `shape_tolerance_pct=1.0`: Verify that only expected parts changed and catch unintended volume, area, or bounding-box shifts.

## 4. Neutral STEP Verification

Always run `qone_check_step(step_path=..., baseline_step_path=...)` after generating or updating a `.step` file:

- Confirms valid `ISO-10303-21` header and B-Rep topology (`solids`, `shells`, `faces`, `edges`, `vertices`).
- Checks bounding box, volume, surface area, body interference, and basic DFM manufacturability signals.
- Compares volume/area/B-Rep deltas when `baseline_step_path` is provided.

## 5. Engineering Integrity Rules

- **Strict Real Solves**: Never fabricate bounding boxes, masses, clearances, interference results, or simulation metrics. Report actual tool outputs or kernel unavailability honestly.
- **Parametric-by-Default**: Keep key dimensions as named variables in parametric source files synced to the Draft.
- **No Unverified Claims**: Always validate exported `.step` files with `qone_check_step` and inspect captured Q-One viewport images before reporting success.
