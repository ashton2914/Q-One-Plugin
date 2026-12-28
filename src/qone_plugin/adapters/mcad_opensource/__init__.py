"""Open-source MCAD adapter (Build123d, CadQuery, FreeCAD, OpenSCAD, ezdxf)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from qone_plugin.adapters.base import CapabilityTier, EngineeringAdapter, HealthStatus
from qone_plugin.adapters.mcad_opensource.drawing2d import generate_2d_drawing
from qone_plugin.adapters.mcad_opensource.runner import (
    SUPPORTED_ENGINES,
    exec_cad_script,
    is_engine_available,
    setup_opensource_env,
)

if TYPE_CHECKING:
    from qone_plugin.core.model_db import ModelDbManager


class McadOpensourceAdapter(EngineeringAdapter):
    """Engineering adapter for zero-license open-source MCAD & 2D drawing generation."""

    id = "mcad_opensource"
    domain = "mcad"
    tier = CapabilityTier.OPENSOURCE

    def __init__(self, model_db: ModelDbManager | None = None) -> None:
        self._model_db = model_db

    def probe(self) -> dict[str, Any]:
        engines = {engine: is_engine_available(engine) for engine in SUPPORTED_ENGINES}
        return {
            "available": any(engines.values()),
            "engines": engines,
            "drawing2d": {"pdf_vector": True, "dxf_fallback": True},
        }

    def health(self) -> HealthStatus:
        info = self.probe()
        available = bool(info["available"])
        return HealthStatus(
            adapter_id=self.id,
            domain=self.domain,
            tier=self.tier,
            available=available,
            status="ready" if available else "kernel_unavailable",
            details=info,
        )

    def register_tools(self, mcp: Any) -> list[str]:
        def _exec_cad_script(
            engine: str = "build123d",
            script: str | None = None,
            script_path: str | None = None,
            step_path: str | None = None,
            pdf_path: str | None = None,
            dxf_path: str | None = None,
            drawing_id: str | None = None,
            project_id: str | None = None,
            entry_path: str | None = None,
            summary: str | None = None,
            timeout_s: float = 60.0,
        ) -> dict[str, Any]:
            """Execute a Build123d, CadQuery, FreeCAD, or OpenSCAD script and optionally sync to Q-One."""
            return exec_cad_script(
                engine=engine,
                script=script,
                script_path=script_path,
                step_path=step_path,
                pdf_path=pdf_path,
                dxf_path=dxf_path,
                drawing_id=drawing_id,
                project_id=project_id,
                entry_path=entry_path,
                summary=summary,
                timeout_s=timeout_s,
                model_db=self._model_db,
            )

        def _generate_2d_drawing(
            output_pdf_path: str,
            output_dxf_path: str | None = None,
            step_path: str | None = None,
            part_name: str = "Part",
            part_number: str = "PN-001",
            revision: str = "A",
            views: list[str] | None = None,
            bbox: dict[str, float] | None = None,
            drawing_id: str | None = None,
            project_id: str | None = None,
            summary: str | None = None,
        ) -> dict[str, Any]:
            """Generate a 2D orthographic projection PDF and DXF drawing."""
            return generate_2d_drawing(
                output_pdf_path=output_pdf_path,
                output_dxf_path=output_dxf_path,
                step_path=step_path,
                part_name=part_name,
                part_number=part_number,
                revision=revision,
                views=views,
                bbox=bbox,
                drawing_id=drawing_id,
                project_id=project_id,
                summary=summary,
            )

        def _setup_opensource_env(
            packages: list[str] | None = None,
            dry_run: bool = True,
            install: bool = False,
        ) -> dict[str, Any]:
            """Inspect or install open-source MCAD Python packages (build123d, ezdxf)."""
            return setup_opensource_env(
                packages=packages,
                dry_run=dry_run,
                install=install,
            )

        mcp.tool(name="exec_cad_script")(_exec_cad_script)
        mcp.tool(name="generate_2d_drawing")(_generate_2d_drawing)
        mcp.tool(name="setup_opensource_env")(_setup_opensource_env)
        return ["exec_cad_script", "generate_2d_drawing", "setup_opensource_env"]


__all__ = [
    "McadOpensourceAdapter",
    "exec_cad_script",
    "generate_2d_drawing",
    "setup_opensource_env",
]
