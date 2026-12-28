# Q-One-Plugin

MIT-licensed companion MCP server and engineering adapter plugin for **Q-One Desktop** Draft Drawings.

## Overview

`Q-One-Plugin` runs engineering toolchains (open-source MCAD, parametric COTS, and extensible commercial MCAD/ECAD/CAE adapters) as an MCP server and pushes generated 3D models, 2D drawings, and parametric source files directly to Q-One Desktop's built-in HTTP MCP endpoint (`http://127.0.0.1:47891/mcp`).

## Development

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```
