---
name: qone-mcad-commercial
description: Inspect commercial MCAD bridge availability and manage non-destructive SolidWorks, NX, Creo, Onshape, and Autodesk session handoffs to Q-One Draft Drawings.
---

# Q-One Commercial MCAD Integration Workflow

Use this skill when the user requests a commercial desktop or cloud MCAD suite (`solidworks`, `nx`, `creo`, `onshape`, `autodesk`) or works with native commercial MCAD files.

## 1. Suite Status & Configuration Check

1. Call `mcad_commercial_status()` first to inspect `QONE_COMMERCIAL_MCAD_URL` and supported suite availability.
2. Do **not** silently fall back to open-source CAD (`mcad_opensource`) when the user specifically requested a commercial MCAD suite.
   - If `status == "not_configured"` or `status == "pending_adapter"`, surface the exact configuration requirement (`QONE_COMMERCIAL_MCAD_URL` or local commercial bridge setup) and ask whether the user wants to configure the commercial bridge or explicitly switch to `mcad_opensource` for neutral STEP drafting.

## 2. Session Inspection (`mcad_commercial_session`)

Use `mcad_commercial_session(suite=..., action=..., document_path=...)` with one of the supported suites:
- `solidworks`
- `nx`
- `creo`
- `onshape`
- `autodesk`

## 3. Non-Destructive Session & Q-One Handoff Rules

- **Preserve Live Documents**: Attach non-destructively to open writable documents; use working copies for locked, read-only, or PDM/PLM-controlled files. Never terminate running CAD processes or close unrelated user tabs.
- **Neutral Exchange to Q-One Desktop**: Export neutral `AP214`/`AP242` `.step` and 2D `.pdf`/`.dxf` artifacts from the commercial suite, validate `.step` exports with `qone_check_step`, and push them into Q-One Desktop Draft Drawings via `update_draft_model3d` and `update_draft_drawing2d`.
- **Restore View State**: Restore active work parts, visibility, and temporary section views after inspection or export.
