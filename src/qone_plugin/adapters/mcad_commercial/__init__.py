"""Commercial MCAD adapter contract (SolidWorks, NX, Creo, Onshape, Autodesk)."""

from __future__ import annotations

import os
from typing import Any

from qone_plugin.adapters.base import CapabilityTier, EngineeringAdapter, HealthStatus

SUPPORTED_COMMERCIAL_MCAD_SUITES: tuple[str, ...] = (
    "solidworks",
    "nx",
    "creo",
    "onshape",
    "autodesk",
)


class McadCommercialAdapter(EngineeringAdapter):
    """Unified contract adapter for commercial desktop & cloud MCAD suites."""

    id = "mcad_commercial"
    domain = "mcad"
    tier = CapabilityTier.COMMERCIAL

    def probe(self) -> dict[str, Any]:
        bridge_url = os.environ.get("QONE_COMMERCIAL_MCAD_URL", "").strip() or None
        return {
            "available": bridge_url is not None,
            "bridge_url": bridge_url,
            "supported_suites": list(SUPPORTED_COMMERCIAL_MCAD_SUITES),
        }

    def health(self) -> HealthStatus:
        info = self.probe()
        available = bool(info["available"])
        return HealthStatus(
            adapter_id=self.id,
            domain=self.domain,
            tier=self.tier,
            available=available,
            status="ready" if available else "not_configured",
            details=info,
        )

    def register_tools(self, mcp: Any) -> list[str]:
        def _mcad_commercial_status() -> dict[str, Any]:
            """Return probe and configuration status for commercial MCAD suites."""
            return self.health().to_dict()

        def _mcad_commercial_session(
            suite: str = "solidworks",
            action: str = "list_sessions",
            document_path: str | None = None,
        ) -> dict[str, Any]:
            """Inspect or attach to a commercial MCAD session (contract stub when unconfigured)."""
            info = self.probe()
            return {
                "ok": False,
                "status": "pending_adapter" if info["available"] else "not_configured",
                "adapter_id": self.id,
                "suite": suite,
                "action": action,
                "document_path": document_path,
                "supported_suites": list(SUPPORTED_COMMERCIAL_MCAD_SUITES),
                "message": (
                    "Commercial MCAD bridge is not configured. Set QONE_COMMERCIAL_MCAD_URL "
                    "or use mcad_opensource for zero-license CAD."
                ),
            }

        mcp.tool(name="mcad_commercial_status")(_mcad_commercial_status)
        mcp.tool(name="mcad_commercial_session")(_mcad_commercial_session)
        return ["mcad_commercial_status", "mcad_commercial_session"]


__all__ = ["McadCommercialAdapter", "SUPPORTED_COMMERCIAL_MCAD_SUITES"]
