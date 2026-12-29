"""Commercial MCAD adapter (native PTC Creo COM bridge + SolidWorks/NX/Onshape/Autodesk contract)."""

from __future__ import annotations

import os
from typing import Any

from qone_plugin.adapters.base import CapabilityTier, EngineeringAdapter, HealthStatus
from qone_plugin.adapters.mcad_commercial.creo_probe import probe_creo_environment
from qone_plugin.adapters.mcad_commercial.creo_runner import (
    SUPPORTED_CREO_ACTIONS,
    run_creo_action,
    setup_creo_env,
)
from qone_plugin.core.model_db import ModelDbManager

SUPPORTED_COMMERCIAL_MCAD_SUITES: tuple[str, ...] = (
    "solidworks",
    "nx",
    "creo",
    "onshape",
    "autodesk",
)


class McadCommercialAdapter(EngineeringAdapter):
    """Unified adapter for commercial desktop & cloud MCAD suites with native PTC Creo COM support."""

    id = "mcad_commercial"
    domain = "mcad"
    tier = CapabilityTier.COMMERCIAL

    def __init__(self, model_db: ModelDbManager | None = None) -> None:
        self._model_db = model_db

    def probe(self) -> dict[str, Any]:
        bridge_url = os.environ.get("QONE_COMMERCIAL_MCAD_URL", "").strip() or None
        creo_info = probe_creo_environment()
        available = (bridge_url is not None) or bool(creo_info.get("available"))
        return {
            "available": available,
            "bridge_url": bridge_url,
            "supported_suites": list(SUPPORTED_COMMERCIAL_MCAD_SUITES),
            "creo": creo_info,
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
        model_db = self._model_db

        def _mcad_commercial_status() -> dict[str, Any]:
            """Return probe and configuration status for commercial MCAD suites including local PTC Creo."""
            return self.health().to_dict()

        def _mcad_commercial_session(
            suite: str = "creo",
            action: str = "list_sessions",
            document_path: str | None = None,
            step_path: str | None = None,
            output_path: str | None = None,
            model_name: str | None = None,
            model_type: str = "part",
            assembly_name: str | None = None,
            component_name: str | None = None,
            translation: list[float] | None = None,
            rotation_matrix: list[list[float]] | None = None,
            parameters: dict[str, Any] | None = None,
            display: bool = True,
            regenerate: bool = True,
            save: bool = False,
            launch_viewer: bool = False,
            working_dir: str | None = None,
            drawing_id: str | None = None,
            project_id: str | None = None,
            summary: str | None = None,
            timeout_s: float = 60.0,
        ) -> dict[str, Any]:
            """Inspect, attach, import/assemble, export STEP, or capture viewport in a commercial MCAD session."""
            norm_suite = suite.strip().lower()
            if norm_suite == "creo":
                return run_creo_action(
                    action=action,
                    document_path=document_path,
                    step_path=step_path,
                    output_path=output_path,
                    model_name=model_name,
                    model_type=model_type,
                    assembly_name=assembly_name,
                    component_name=component_name,
                    translation=translation,
                    rotation_matrix=rotation_matrix,
                    parameters=parameters,
                    display=display,
                    regenerate=regenerate,
                    save=save,
                    launch_viewer=launch_viewer,
                    working_dir=working_dir,
                    drawing_id=drawing_id,
                    project_id=project_id,
                    summary=summary,
                    timeout_s=timeout_s,
                    model_db=model_db,
                )

            info = self.probe()
            return {
                "ok": False,
                "status": "pending_adapter" if info["bridge_url"] else "not_configured",
                "adapter_id": self.id,
                "suite": suite,
                "action": action,
                "document_path": document_path,
                "supported_suites": list(SUPPORTED_COMMERCIAL_MCAD_SUITES),
                "message": (
                    f"Commercial MCAD bridge for {suite!r} is not configured. "
                    "Set QONE_COMMERCIAL_MCAD_URL, use suite='creo' for native local PTC Creo COM, "
                    "or use mcad_opensource for zero-license CAD."
                ),
            }

        def _creo_setup(
            dry_run: bool = True,
            install: bool = False,
            venv_dir: str | None = None,
        ) -> dict[str, Any]:
            """Inspect or provision a managed pywin32 Python environment for direct PTC Creo COM control."""
            return setup_creo_env(dry_run=dry_run, install=install, venv_dir=venv_dir)

        def _creo_execute_python(
            script: str,
            model_name: str | None = None,
            timeout_s: float = 60.0,
        ) -> dict[str, Any]:
            """Execute a bounded Python snippet against the live PTC Creo VB API COM session."""
            return run_creo_action(
                action="execute_python",
                script=script,
                model_name=model_name,
                timeout_s=timeout_s,
                model_db=model_db,
            )

        mcp.tool(name="mcad_commercial_status")(_mcad_commercial_status)
        mcp.tool(name="mcad_commercial_session")(_mcad_commercial_session)
        mcp.tool(name="creo_setup")(_creo_setup)
        mcp.tool(name="creo_execute_python")(_creo_execute_python)
        return [
            "mcad_commercial_status",
            "mcad_commercial_session",
            "creo_setup",
            "creo_execute_python",
        ]


__all__ = [
    "McadCommercialAdapter",
    "SUPPORTED_COMMERCIAL_MCAD_SUITES",
    "SUPPORTED_CREO_ACTIONS",
]
