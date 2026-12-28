"""FastMCP server entrypoint for Q-One-Plugin."""

from __future__ import annotations

from typing import Any

from qone_plugin import __version__
from qone_plugin.core.discovery import discover_capabilities
from qone_plugin.core.registry import AdapterRegistry
from qone_plugin.core.secrets import get_qone_mcp_api_key, redact_secret

DEFAULT_REGISTRY = AdapterRegistry()


def create_server(registry: AdapterRegistry | None = None) -> Any:
    """Create and configure the FastMCP server with core tools and registered adapters."""
    from mcp.server.fastmcp import FastMCP

    active_registry = registry or DEFAULT_REGISTRY
    mcp = FastMCP("Q-One-Plugin")

    @mcp.tool()
    def qone_discover_capabilities(
        qone_url: str | None = None,
        probe_qone: bool = True,
    ) -> dict[str, Any]:
        """Probe installed engineering packages, CLI binaries, and Q-One Desktop MCP reachability."""
        report = discover_capabilities(qone_url=qone_url, probe_qone=probe_qone)
        report["adapters"] = active_registry.list_adapters()
        return report

    @mcp.tool()
    def qone_status() -> dict[str, Any]:
        """Return Q-One-Plugin version, secret configuration status, and adapter health."""
        status: dict[str, Any] = {
            "version": __version__,
            "api_key": redact_secret(get_qone_mcp_api_key()),
        }
        status.update(active_registry.health_report())
        return status

    active_registry.register_all_tools(mcp)
    return mcp


def main() -> None:
    """Console script entrypoint for qone-plugin."""
    server = create_server()
    server.run()


if __name__ == "__main__":
    main()
