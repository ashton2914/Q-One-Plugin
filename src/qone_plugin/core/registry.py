"""Engineering adapter registry and tool routing."""

from __future__ import annotations

from typing import Any

from qone_plugin.adapters.base import EngineeringAdapter


class AdapterRegistry:
    """Central registry for EngineeringAdapter instances."""

    def __init__(self) -> None:
        self._adapters: dict[str, EngineeringAdapter] = {}

    def register(self, adapter: EngineeringAdapter) -> None:
        """Register an adapter by its unique id."""
        self._adapters[adapter.id] = adapter

    def get(self, adapter_id: str) -> EngineeringAdapter | None:
        """Look up a registered adapter by id."""
        return self._adapters.get(adapter_id)

    def list_adapters(self) -> list[dict[str, str]]:
        """Return compact metadata for all registered adapters."""
        return [
            {
                "id": adapter.id,
                "domain": adapter.domain,
                "tier": adapter.tier.value,
            }
            for adapter in self._adapters.values()
        ]

    def health_report(self) -> dict[str, Any]:
        """Collect HealthStatus from every registered adapter."""
        return {
            "adapters": {
                adapter_id: adapter.health().to_dict()
                for adapter_id, adapter in self._adapters.items()
            }
        }

    def register_all_tools(self, mcp: Any) -> list[str]:
        """Register all adapter tools onto the given MCP server."""
        registered: list[str] = []
        for adapter in self._adapters.values():
            registered.extend(adapter.register_tools(mcp))
        return registered
