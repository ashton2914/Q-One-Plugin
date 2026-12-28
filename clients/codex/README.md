# Q-One-Plugin for OpenAI Codex

## Automated Setup

Run the cross-platform installer from the repository root:

```bash
./scripts/install.sh --client codex
```

Or on Windows PowerShell:

```powershell
.\scripts\install.ps1 -Client codex
```

## Manual Setup

1. Append the MCP server block from [`config.toml`](./config.toml) to `~/.codex/config.toml`.
2. Copy the six skill folders from `../../skills/` into `~/.codex/skills/`.
3. If your Q-One Desktop MCP endpoint uses Bearer authentication, set `QONE_MCP_API_KEY` in `[mcp_servers.qone-plugin.env]` or store it in your OS keyring under service `qone-plugin`, key `QONE_MCP_API_KEY`.

## Local Clone Fallback

If running from an offline or local checkout instead of `uvx --from git+...`:

```toml
[mcp_servers.qone-plugin]
command = "uv"
args = ["--directory", "/ABSOLUTE/PATH/TO/Q-One-Plugin", "run", "qone-plugin"]

[mcp_servers.qone-plugin.env]
QONE_MCP_URL = "http://127.0.0.1:47891/mcp"
```
