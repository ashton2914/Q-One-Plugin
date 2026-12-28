"""CAE simulation adapter contract (CalculiX, Gmsh, commercial FEA/CFD)."""

from __future__ import annotations

import os
import shutil
from typing import Any

from qone_plugin.adapters.base import CapabilityTier, EngineeringAdapter, HealthStatus

SUPPORTED_SIMULATION_SOLVERS: tuple[str, ...] = (
    "calculix",
    "gmsh",
    "ansys",
    "abaqus",
    "nastran",
)


class CaeSimulationAdapter(EngineeringAdapter):
    """Unified contract adapter for FEA, CFD, and multiphysics simulation."""

    id = "cae_simulation"
    domain = "simulation"
    tier = CapabilityTier.SIMULATION

    def probe(self) -> dict[str, Any]:
        ccx = shutil.which("ccx")
        gmsh = shutil.which("gmsh")
        bridge_url = os.environ.get("QONE_CAE_BRIDGE_URL", "").strip() or None
        available = bool(ccx or gmsh or bridge_url)
        return {
            "available": available,
            "binaries": {
                "ccx": ccx is not None,
                "gmsh": gmsh is not None,
            },
            "bridge_url": bridge_url,
            "supported_solvers": list(SUPPORTED_SIMULATION_SOLVERS),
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
        def _cae_simulation_status() -> dict[str, Any]:
            """Return probe and configuration status for CAE simulation solvers."""
            return self.health().to_dict()

        def _cae_run_analysis(
            solver: str = "calculix",
            input_path: str | None = None,
        ) -> dict[str, Any]:
            """Run a CAE simulation analysis (contract stub)."""
            info = self.probe()
            return {
                "ok": False,
                "status": "pending_adapter" if info["available"] else "not_configured",
                "adapter_id": self.id,
                "solver": solver,
                "input_path": input_path,
                "supported_solvers": list(SUPPORTED_SIMULATION_SOLVERS),
                "message": "CAE simulation runner adapter is pending configuration/implementation.",
            }

        mcp.tool(name="cae_simulation_status")(_cae_simulation_status)
        mcp.tool(name="cae_run_analysis")(_cae_run_analysis)
        return ["cae_simulation_status", "cae_run_analysis"]


__all__ = ["CaeSimulationAdapter", "SUPPORTED_SIMULATION_SOLVERS"]
