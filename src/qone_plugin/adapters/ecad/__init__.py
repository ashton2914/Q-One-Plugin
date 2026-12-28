"""ECAD adapter contract (KiCad, Allegro, Altium, Ngspice)."""

from __future__ import annotations

import os
import shutil
from typing import Any

from qone_plugin.adapters.base import CapabilityTier, EngineeringAdapter, HealthStatus

SUPPORTED_ECAD_SUITES: tuple[str, ...] = ("kicad", "allegro", "altium", "ngspice")


class EcadAdapter(EngineeringAdapter):
    """Unified contract adapter for ECAD PCB, schematic, and SPICE tools."""

    id = "ecad"
    domain = "ecad"
    tier = CapabilityTier.ECAD

    def probe(self) -> dict[str, Any]:
        kicad_cli = shutil.which("kicad-cli")
        ngspice = shutil.which("ngspice")
        bridge_url = os.environ.get("QONE_ECAD_BRIDGE_URL", "").strip() or None
        available = bool(kicad_cli or ngspice or bridge_url)
        return {
            "available": available,
            "binaries": {
                "kicad-cli": kicad_cli is not None,
                "ngspice": ngspice is not None,
            },
            "bridge_url": bridge_url,
            "supported_suites": list(SUPPORTED_ECAD_SUITES),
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
        def _ecad_status() -> dict[str, Any]:
            """Return probe and configuration status for ECAD suites."""
            return self.health().to_dict()

        def _ecad_inspect_board(
            suite: str = "kicad",
            board_path: str | None = None,
        ) -> dict[str, Any]:
            """Inspect an ECAD PCB or schematic (contract stub)."""
            info = self.probe()
            return {
                "ok": False,
                "status": "pending_adapter" if info["available"] else "not_configured",
                "adapter_id": self.id,
                "suite": suite,
                "board_path": board_path,
                "supported_suites": list(SUPPORTED_ECAD_SUITES),
                "message": "ECAD board inspection adapter is pending configuration/implementation.",
            }

        mcp.tool(name="ecad_status")(_ecad_status)
        mcp.tool(name="ecad_inspect_board")(_ecad_inspect_board)
        return ["ecad_status", "ecad_inspect_board"]


__all__ = ["EcadAdapter", "SUPPORTED_ECAD_SUITES"]
