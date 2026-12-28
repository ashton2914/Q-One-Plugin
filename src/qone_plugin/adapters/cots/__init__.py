"""COTS parametric hardware & bearing adapter."""

from __future__ import annotations

from typing import Any

from qone_plugin.adapters.base import CapabilityTier, EngineeringAdapter, HealthStatus
from qone_plugin.adapters.cots.parametric import _has_brep_kernel, cots_generate_or_fetch


class CotsAdapter(EngineeringAdapter):
    """Engineering adapter for parametric ISO/DIN COTS parts."""

    id = "cots"
    domain = "cots"
    tier = CapabilityTier.COTS

    def probe(self) -> dict[str, Any]:
        return {
            "available": True,
            "step_export_available": _has_brep_kernel(),
            "supported_part_types": ["hex_bolt", "socket_cap_screw", "hex_nut", "ball_bearing"],
        }

    def health(self) -> HealthStatus:
        info = self.probe()
        return HealthStatus(
            adapter_id=self.id,
            domain=self.domain,
            tier=self.tier,
            available=True,
            status="ready",
            details=info,
        )

    def register_tools(self, mcp: Any) -> list[str]:
        def _cots_generate_or_fetch(
            part_type: str = "hex_bolt",
            standard: str | None = None,
            size: str = "M6",
            length_mm: float | None = None,
            output_step_path: str | None = None,
            require_step: bool = False,
            library_dir: str | None = None,
            query: str | None = None,
        ) -> dict[str, Any]:
            """Resolve parametric ISO/DIN COTS specs, search local STEP library, or export STEP."""
            return cots_generate_or_fetch(
                part_type=part_type,
                standard=standard,
                size=size,
                length_mm=length_mm,
                output_step_path=output_step_path,
                require_step=require_step,
                library_dir=library_dir,
                query=query,
            )

        mcp.tool(name="cots_generate_or_fetch")(_cots_generate_or_fetch)
        return ["cots_generate_or_fetch"]


__all__ = ["CotsAdapter", "cots_generate_or_fetch"]
