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
from qone_plugin.adapters.mcad_commercial.creo_worker import (
    DEFAULT_WORKER_PORT,
    start_creo_worker,
    stop_creo_worker,
    worker_status,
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
            color_depth: str = "mono",
            working_dir: str | None = None,
            drawing_id: str | None = None,
            project_id: str | None = None,
            summary: str | None = None,
            symbol_name: str | None = None,
            position: list[float] | None = None,
            height: float | None = None,
            dim_id: str | None = None,
            text_values: dict[str, str] | None = None,
            apply_to_model: bool | None = None,
            timeout_s: float = 60.0,
        ) -> dict[str, Any]:
            """Inspect, attach, import/assemble, create/annotate 2D drawings, export STEP/PDF, or capture viewport."""
            norm_suite = suite.strip().lower()
            if norm_suite == "creo":
                extra: dict[str, Any] = {
                    "symbol_name": symbol_name,
                    "position": position,
                    "height": height,
                    "dim_id": dim_id,
                    "text_values": text_values,
                    "apply_to_model": apply_to_model,
                }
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
                    color_depth=color_depth,
                    working_dir=working_dir,
                    drawing_id=drawing_id,
                    project_id=project_id,
                    summary=summary,
                    extra_payload=extra,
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

        def _creo_create_drawing(
            part_path: str | None = None,
            part_name: str | None = None,
            drawing_name: str | None = None,
            format_path: str | None = None,
            template_name: str | None = None,
            views: list[str] | None = None,
            scale: float | None = None,
            parameters: dict[str, Any] | None = None,
            show_model_annotations: bool = False,
            working_dir: str | None = None,
            save: bool = False,
            timeout_s: float = 60.0,
        ) -> dict[str, Any]:
            """Create a centered, multi-view PTC Creo 2D drawing (.drw) using optional Windchill/local .frm format."""
            return run_creo_action(
                action="create_drawing",
                document_path=part_path,
                model_name=part_name,
                parameters=parameters,
                working_dir=working_dir,
                save=save,
                extra_payload={
                    "part_path": part_path,
                    "part_name": part_name,
                    "drawing_name": drawing_name,
                    "format_path": format_path,
                    "template_name": template_name,
                    "views": views,
                    "scale": scale,
                    "show_model_annotations": show_model_annotations,
                },
                timeout_s=timeout_s,
                model_db=model_db,
            )

        def _creo_annotate_drawing(
            model_name: str | None = None,
            annotations: list[dict[str, Any]] | None = None,
            view_titles: list[dict[str, Any]] | None = None,
            auto_from_layout: bool = True,
            associative: bool = True,
            views: list[str] | None = None,
            scale: float | None = None,
            sheet_num: int = 1,
            id_symbol_name: str | None = None,
            id_prompts: list[str] | None = None,
            auto_detect_id_symbol: bool = False,
            default_badge: str | None = None,
            feature_badge: str | None = None,
            save: bool = False,
            timeout_s: float = 60.0,
        ) -> dict[str, Any]:
            """Annotate a Creo 2D drawing with model-associative dimensions and template-defined symbols."""
            return run_creo_action(
                action="annotate_drawing",
                model_name=model_name,
                save=save,
                extra_payload={
                    "annotations": annotations,
                    "view_titles": view_titles,
                    "auto_from_layout": auto_from_layout,
                    "associative": associative,
                    "views": views,
                    "scale": scale,
                    "sheet_num": sheet_num,
                    "id_symbol_name": id_symbol_name,
                    "id_prompts": id_prompts,
                    "auto_detect_id_symbol": auto_detect_id_symbol,
                    "default_badge": default_badge,
                    "feature_badge": feature_badge,
                },
                timeout_s=timeout_s,
                model_db=model_db,
            )

        def _creo_worker_control(
            action: str = "status",
            port: int = DEFAULT_WORKER_PORT,
        ) -> dict[str, Any]:
            """Manage the optional persistent localhost PTC Creo COM worker (status, start, stop)."""
            act = action.strip().lower()
            if act == "status":
                return worker_status()
            if act == "start":
                return start_creo_worker(port=int(port))
            if act == "stop":
                return stop_creo_worker()
            return {
                "ok": False,
                "error": "unsupported_worker_action",
                "message": f"Unsupported action {action!r}; expected 'status', 'start', or 'stop'.",
            }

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
        mcp.tool(name="creo_create_drawing")(_creo_create_drawing)
        mcp.tool(name="creo_annotate_drawing")(_creo_annotate_drawing)
        mcp.tool(name="creo_worker_control")(_creo_worker_control)
        mcp.tool(name="creo_execute_python")(_creo_execute_python)
        return [
            "mcad_commercial_status",
            "mcad_commercial_session",
            "creo_setup",
            "creo_create_drawing",
            "creo_annotate_drawing",
            "creo_worker_control",
            "creo_execute_python",
        ]


__all__ = [
    "McadCommercialAdapter",
    "SUPPORTED_COMMERCIAL_MCAD_SUITES",
    "SUPPORTED_CREO_ACTIONS",
]
