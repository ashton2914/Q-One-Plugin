"""FastMCP server entrypoint for Q-One-Plugin."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from qone_plugin import __version__
from qone_plugin.adapters.cae_simulation import CaeSimulationAdapter
from qone_plugin.adapters.cots import CotsAdapter
from qone_plugin.adapters.ecad import EcadAdapter
from qone_plugin.adapters.mcad_commercial import McadCommercialAdapter
from qone_plugin.adapters.mcad_opensource import McadOpensourceAdapter
from qone_plugin.core.discovery import discover_capabilities
from qone_plugin.core.model_db import ModelDbManager, ReadOnlyQueryError
from qone_plugin.core.registry import AdapterRegistry
from qone_plugin.core.secrets import get_qone_mcp_api_key, redact_secret
from qone_plugin.core.step_checker import check_step_file


def register_default_adapters(
    registry: AdapterRegistry,
    model_db: ModelDbManager | None = None,
) -> AdapterRegistry:
    """Register all built-in Q-One-Plugin adapters if not already present."""
    for adapter in (
        McadOpensourceAdapter(model_db=model_db),
        CotsAdapter(),
        McadCommercialAdapter(),
        EcadAdapter(),
        CaeSimulationAdapter(),
    ):
        if registry.get(adapter.id) is None:
            registry.register(adapter)
    return registry


DEFAULT_MODEL_DB = ModelDbManager()
DEFAULT_REGISTRY = register_default_adapters(AdapterRegistry(), model_db=DEFAULT_MODEL_DB)


class _FallbackFastMCP:
    """Lightweight in-process MCP tool registry used when the 'mcp' package is absent."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.tools: dict[str, Callable[..., Any]] = {}

    def tool(self, name: str | None = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            tool_name = name or fn.__name__
            self.tools[tool_name] = fn
            return fn

        return _decorator

    def run(self) -> None:
        raise RuntimeError(
            "The 'mcp' package is required to run the Q-One-Plugin MCP server transport."
        )


def _create_mcp_instance(name: str) -> Any:
    try:
        from mcp.server.fastmcp import FastMCP

        return FastMCP(name)
    except ImportError:
        return _FallbackFastMCP(name)


def create_server(
    registry: AdapterRegistry | None = None,
    model_db: ModelDbManager | None = None,
) -> Any:
    """Create and configure the FastMCP server with core tools and registered adapters."""
    active_db = model_db or DEFAULT_MODEL_DB
    if registry is not None:
        active_registry = registry
    elif model_db is not None:
        active_registry = register_default_adapters(AdapterRegistry(), model_db=active_db)
    else:
        active_registry = DEFAULT_REGISTRY
    mcp = _create_mcp_instance("Q-One-Plugin")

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

    @mcp.tool()
    def qone_query_model_db(
        action: str = "query",
        sql: str | None = None,
        queries: dict[str, str] | None = None,
        declared_scope: list[str] | None = None,
        position_tolerance_mm: float = 0.05,
        shape_tolerance_pct: float = 1.0,
        max_rows: int = 200,
        snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Query the read-only B-Rep SQLite snapshot, inspect schema, pin baselines, or diff scope."""
        if action == "schema" or (action == "query" and sql is None and not queries):
            return {"ok": True, **active_db.schema()}

        if action == "load_snapshot":
            if snapshot is None:
                return {
                    "ok": False,
                    "error": "missing_snapshot",
                    "message": "Provide a 'snapshot' dictionary when action='load_snapshot'.",
                }
            return {"ok": True, **active_db.load_snapshot(snapshot)}

        if action == "pin_baseline":
            return {"ok": True, **active_db.pin_baseline()}

        if action == "diff":
            try:
                diff_res = active_db.diff(
                    declared_scope=declared_scope,
                    position_tolerance_mm=position_tolerance_mm,
                    shape_tolerance_pct=shape_tolerance_pct,
                )
            except ValueError as exc:
                return {"ok": False, "error": "no_baseline", "message": str(exc)}
            return {"ok": True, **diff_res}

        if action == "query":
            try:
                if queries is not None:
                    results = {
                        label: active_db.query(label_sql, max_rows=max_rows)
                        for label, label_sql in queries.items()
                    }
                    return {"ok": True, "results": results}
                assert sql is not None
                return {"ok": True, **active_db.query(sql, max_rows=max_rows)}
            except ReadOnlyQueryError as exc:
                return {
                    "ok": False,
                    "error": "read_only_sql_violation",
                    "message": str(exc),
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "error": "query_failed",
                    "message": str(exc),
                }

        return {
            "ok": False,
            "error": "invalid_action",
            "message": (
                f"Unsupported action {action!r}; expected one of "
                "'schema', 'query', 'load_snapshot', 'pin_baseline', 'diff'."
            ),
        }

    @mcp.tool()
    def qone_check_step(
        step_path: str,
        baseline_step_path: str | None = None,
    ) -> dict[str, Any]:
        """Validate a neutral ISO-10303-21 STEP file header and B-Rep geometry (when OCP is available)."""
        return check_step_file(
            step_path=step_path,
            baseline_step_path=baseline_step_path,
        ).to_dict()

    active_registry.register_all_tools(mcp)
    return mcp


def main() -> None:
    """Console script entrypoint for qone-plugin."""
    server = create_server()
    server.run()


if __name__ == "__main__":
    main()
