# Q-One-Plugin Direct PTC Creo Bridge Design

Date: 2026-12-29
Branch: `feat/creo-direct-bridge`

## 1. Goal

Replace the commercial MCAD stub for PTC Creo with a real, non-destructive local Creo direct-control bridge inside `Q-One-Plugin`, while preserving:
- Zero mandatory third-party PyPI runtime dependencies (`dependencies = []` in `pyproject.toml`).
- Cross-platform safety (non-Windows hosts report clean `unavailable` / `unsupported_platform` diagnostics).
- Backward compatibility with `QONE_COMMERCIAL_MCAD_URL` for optional external/remote commercial MCAD bridges.

## 2. Architecture (Subprocess-Isolated Optional `pywin32` + `pfcls` COM)

```text
MCP Client (Antigravity / Claude / Codex / Copilot)
  │  mcad_commercial_status / mcad_commercial_session / creo_setup / creo_execute_python
  ▼
McadCommercialAdapter (src/qone_plugin/adapters/mcad_commercial/)
  ├── creo_probe.py   — Stdlib-only host diagnostics (Creo install, PRO_COMM_MSG_EXE,
  │                     winreg pfcls COM ProgIDs, running xtop.exe windows, pywin32 env)
  ├── creo_runner.py  — Python interpreter resolution (current / QONE_CREO_PYTHON /
  │                     ~/.qone-plugin/creo-venv), bounded subprocess execution, creo_setup
  └── creo_bridge.py  — Windows COM STA worker invoked via JSON stdin/stdout using
                        pywin32 + pfcls.CCpfcAsyncConnection (never blocks main MCP loop)
```

### Why Subprocess Isolation?
- PTC Creo's VB API (`pfcls`) uses Windows COM STA (`CoInitialize`) and synchronous RPC to `pfclscom.exe` / `xtop.exe`.
- Running each COM call in a bounded helper subprocess (`timeout_s`) isolates COM apartment state and guarantees that a modal dialog or hang in Creo never deadlocks the stdio MCP server.

## 3. Supported Operations (`suite="creo"`)

### Via `mcad_commercial_session(suite="creo", action=..., ...)`
- `list_sessions`: Probe running `xtop.exe` windows and VB API readiness without mutating Creo GUI state.
- `attach_live` / `session_info`: Connect non-destructively via `pfcls.CCpfcAsyncConnection.Connect(None, None, None, timeout_s)`, return Creo version, working directory, active model, and loaded model count, then disconnect cleanly (`Disconnect(1)`).
- `list_models`: List loaded models (`FileName`, `FullName`, `Type`, `CommonName`, `IsModified`).
- `get_model_info`: Inspect active or named model (bounding box, mass/volume/surface area, named parameters, feature summary) and index into `ModelDbManager` when available.
- `import_step`: Import a neutral `.step`/`.stp` file into the live Creo session as a native `.prt` (or `.asm`), optionally activate/display it, set named parameters, regenerate, save, and index into `ModelDbManager`.
- `assemble_component`: Assemble an existing `.prt` (or imported STEP) into the active `.asm` at a specified `[x, y, z]` translation and optional rotation matrix, then regenerate.
- `export_step`: Export the active or named Creo model to AP214/AP242 `.step`, optionally run `qone_check_step`, and optionally sync to Q-One Desktop Draft via `QOneBridge`.
- `capture_viewport`: Export the active Creo window raster image (`.jpg`/`.png`/`.tiff`) to a specified path.

### Additional Tools
- `creo_setup(dry_run=True, install=False, venv_dir=None)`: Inspect or provision `~/.qone-plugin/creo-venv` with `pywin32` (using `uv pip install` when available, falling back to `pip`) and surface `vb_api_register.bat` guidance if `pfcls` COM is unregistered.
- `creo_execute_python(script, timeout_s=60, model_name=None)`: Execute a bounded Python snippet inside the `creo_bridge.py` COM helper with `conn`, `session`, `model`, `pfcls`, and `result` dict pre-injected.

## 4. Safety & Error Handling
- Never kill `xtop.exe` or overwrite unsaved user documents.
- Always call `conn.Disconnect(1)` and `pythoncom.CoUninitialize()` in `finally` blocks so Creo stays responsive.
- Return structured `{ok, error, message, ...}` payloads on missing `pywin32`, unregistered `pfcls` COM, no running Creo instance, or subprocess timeout.
