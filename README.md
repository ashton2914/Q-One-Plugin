<p align="left">
  <img src="assets/logo.svg" alt="Q-One-Plugin Logo" width="64" height="64" />
</p>

# Q-One-Plugin

MIT-licensed companion MCP server, engineering adapter suite, and single-source skills for **Q-One Desktop** Draft Drawings.

## Overview

`Q-One-Plugin` exposes open-source MCAD (`Build123d`, `CadQuery`, `FreeCAD`, `OpenSCAD`, `ezdxf`), parametric COTS hardware, and extensible commercial MCAD/ECAD/CAE adapters over stdio MCP (`qone-plugin`) and pushes generated 3D `.step` models, 2D `.pdf`/`.dxf` drawings, and parametric source files directly to Q-One Desktop's built-in HTTP MCP endpoint (`http://127.0.0.1:47891/mcp`).

## Quick Start

All four supported clients default to launching the server via `uvx`:

```bash
uvx --from git+https://github.com/ashton2914/Q-One-Plugin qone-plugin
```

### Automated Installer

Preview planned changes without writing files:

```bash
./scripts/install.sh --client all --dry-run
```

Install for one or all clients (macOS / Linux):

```bash
./scripts/install.sh --client all
# Or target a single client:
./scripts/install.sh --client claude
./scripts/install.sh --client antigravity
./scripts/install.sh --client copilot --project-dir /path/to/your/repo
./scripts/install.sh --client codex
```

Windows PowerShell:

```powershell
.\scripts\install.ps1 -Client all -DryRun
.\scripts\install.ps1 -Client all
```

Pass `--local` (`-Local` on Windows) to configure clients to run against your local clone directly with zero-dependency Python stdlib (`python3 -m qone_plugin.server` with `PYTHONPATH`), avoiding any PyPI or `uv` network access.

## Client Configuration (4 Clients)

### 1. Claude Code

- Plugin manifest: [`clients/claude-code/.claude-plugin/plugin.json`](clients/claude-code/.claude-plugin/plugin.json)
- MCP manifest: [`clients/claude-code/.mcp.json`](clients/claude-code/.mcp.json)
- Installed to `~/.claude/plugins/qone-plugin/` and `~/.claude/skills/`.

### 2. Antigravity

- Plugin manifest: [`clients/antigravity/plugin.json`](clients/antigravity/plugin.json)
- MCP manifest: [`clients/antigravity/mcp_config.json`](clients/antigravity/mcp_config.json)
- Installed as a plugin bundle into `~/.gemini/config/plugins/qone-plugin/` (`plugin.json`, `mcp_config.json`, `README.md`, and `skills/`).

### 3. GitHub Copilot

- MCP manifest: [`clients/copilot/mcp.json`](clients/copilot/mcp.json)
- Workspace instructions: [`clients/copilot/copilot-instructions.md`](clients/copilot/copilot-instructions.md)
- Merged into `<project>/.vscode/mcp.json`, `<project>/.github/copilot-instructions.md`, and `<project>/.github/skills/`.

### 4. OpenAI Codex

- MCP config snippet: [`clients/codex/config.toml`](clients/codex/config.toml)
- Setup guide: [`clients/codex/README.md`](clients/codex/README.md)
- Merged into `~/.codex/config.toml` and skills installed to `~/.codex/skills/`.

## Local Clone / Offline Zero-Dependency Fallback

`Q-One-Plugin` has **zero mandatory third-party PyPI runtime dependencies** — its MCP stdio server and Q-One HTTP bridge run purely on the Python (>= 3.10) standard library. If running offline or behind an IT firewall that blocks `files.pythonhosted.org`, replace the `uvx` entrypoint in your client config with:

```json
{
  "command": "python3",
  "args": ["-m", "qone_plugin.server"],
  "env": {
    "PYTHONPATH": "/ABSOLUTE/PATH/TO/Q-One-Plugin/src",
    "QONE_MCP_URL": "http://127.0.0.1:47891/mcp"
  }
}
```

Or run directly from the virtual environment:

```bash
PYTHONPATH=src .venv/bin/python -m qone_plugin.server
```

## Single-Source Skills

Six shared skills live in [`skills/`](skills):

- `qone-draft-authoring` — Q-One Desktop Draft lifecycle, read-only `qone_query_model_db` inspection/diffing, and `qone_check_step` validation.
- `qone-mcad-opensource` — `exec_cad_script`, `generate_2d_drawing`, and `setup_opensource_env` for zero-license 3D/2D authoring.
- `qone-cots` — `cots_generate_or_fetch` for ISO/DIN fasteners, bearings, and local `.step`/`.stp` library reuse.
- `qone-mcad-commercial` — `mcad_commercial_status` and `mcad_commercial_session` for SolidWorks, NX, Creo, Onshape, and Autodesk bridges.
- `qone-ecad` — `ecad_status` and `ecad_inspect_board` for KiCad, Allegro, Altium, and Ngspice co-design.
- `qone-simulation` — `cae_simulation_status` and `cae_run_analysis` for CalculiX, Gmsh, ANSYS, Abaqus, and Nastran workflows.

## Environment Variables

- `QONE_MCP_URL` — Q-One Desktop MCP endpoint (default: `http://127.0.0.1:47891/mcp`).
- `QONE_MCP_API_KEY` — Optional Bearer token for Q-One Desktop MCP (also looked up in OS keyring under service `qone-plugin`).
- `QONE_COTS_LIBRARY_DIR` — Optional local directory of `.step`/`.stp` hardware models for `cots_generate_or_fetch`.
- `QONE_COMMERCIAL_MCAD_URL`, `QONE_ECAD_BRIDGE_URL`, `QONE_CAE_BRIDGE_URL` — Optional bridge endpoints for commercial/external suites.

## Development

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
PYTHONPATH=src .venv/bin/pytest -v
```
