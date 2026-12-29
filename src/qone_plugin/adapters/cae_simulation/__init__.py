"""CAE simulation adapter (native PTC Creo Simulate, CalculiX, Gmsh, commercial FEA/CFD)."""

from __future__ import annotations

import os
import shutil
from typing import Any

from qone_plugin.adapters.base import CapabilityTier, EngineeringAdapter, HealthStatus
from qone_plugin.adapters.cae_simulation import creo_simulate
from qone_plugin.adapters.mcad_commercial.creo_probe import probe_creo_environment
from qone_plugin.adapters.mcad_commercial.creo_runner import run_creo_action

SUPPORTED_SIMULATION_SOLVERS: tuple[str, ...] = (
    "calculix",
    "gmsh",
    "ansys",
    "abaqus",
    "nastran",
    "creo_simulate",
    "creo_simulate_live",
)


class CaeSimulationAdapter(EngineeringAdapter):
    """Unified adapter for FEA, CFD, and native PTC Creo Simulate workflows."""

    id = "cae_simulation"
    domain = "simulation"
    tier = CapabilityTier.SIMULATION

    def probe(self) -> dict[str, Any]:
        ccx = shutil.which("ccx")
        gmsh = shutil.which("gmsh")
        bridge_url = os.environ.get("QONE_CAE_BRIDGE_URL", "").strip() or None
        sim_tools = creo_simulate.find_creo_simulate_tools()
        msengine = sim_tools.get("msengine")
        creo_env = probe_creo_environment()
        creo_live_ready = bool(creo_env.get("live_creo_ready"))
        available = bool(ccx or gmsh or bridge_url or msengine)
        return {
            "available": available,
            "binaries": {
                "ccx": ccx is not None,
                "gmsh": gmsh is not None,
                "msengine": msengine is not None,
            },
            "creo_simulate_tools": sim_tools,
            "creo_live_ready": creo_live_ready,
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

        def _creo_simulate_discover_studies(
            search_dir: str,
            max_depth: int = 3,
            max_results: int = 50,
        ) -> dict[str, Any]:
            """Non-destructively discover saved Creo Simulate .mdb/.mcd studies in search_dir."""
            studies = creo_simulate.discover_studies(
                search_dir=search_dir,
                max_depth=max_depth,
                max_results=max_results,
            )
            return {
                "ok": True,
                "adapter_id": self.id,
                "search_dir": search_dir,
                "count": len(studies),
                "studies": studies,
            }

        def _cae_run_analysis(
            solver: str = "calculix",
            input_path: str | None = None,
            study_type: str = "auto",
            timeout_s: float = 300.0,
            solram_mb: int = 512,
            strict_baseline: bool = False,
            work_dir: str | None = None,
            model_name: str | None = None,
            material_name: str | None = None,
            macro: str | None = None,
        ) -> dict[str, Any]:
            """Run a native Creo Simulate study (replay or live material/macro) or report solver status."""
            if solver == "creo_simulate":
                return {
                    "adapter_id": self.id,
                    "solver": solver,
                    "input_path": input_path,
                    **creo_simulate.run_creo_simulate(
                        input_path=input_path,
                        study_type=study_type,
                        timeout_s=timeout_s,
                        solram_mb=solram_mb,
                        strict_baseline=strict_baseline,
                        work_dir=work_dir,
                    ),
                }

            if solver == "creo_simulate_live":
                live_steps: dict[str, Any] = {}
                if material_name:
                    live_steps["set_material"] = run_creo_action(
                        action="set_material",
                        model_name=model_name,
                        extra_payload={"material_name": material_name},
                        timeout_s=min(60.0, float(timeout_s)),
                    )
                    if not live_steps["set_material"].get("ok"):
                        return {
                            "ok": False,
                            "status": "live_step_failed",
                            "adapter_id": self.id,
                            "solver": solver,
                            "live_steps": live_steps,
                        }
                if macro:
                    live_steps["run_macro"] = run_creo_action(
                        action="run_macro",
                        model_name=model_name,
                        extra_payload={"macro": macro},
                        timeout_s=min(120.0, float(timeout_s)),
                    )
                    if not live_steps["run_macro"].get("ok"):
                        return {
                            "ok": False,
                            "status": "live_step_failed",
                            "adapter_id": self.id,
                            "solver": solver,
                            "live_steps": live_steps,
                        }
                if input_path and str(input_path).lower().endswith(".mdb"):
                    sim_res = creo_simulate.run_creo_simulate(
                        input_path=input_path,
                        study_type=study_type,
                        timeout_s=timeout_s,
                        solram_mb=solram_mb,
                        strict_baseline=strict_baseline,
                        work_dir=work_dir,
                    )
                    return {
                        "adapter_id": self.id,
                        "solver": solver,
                        "input_path": input_path,
                        "live_steps": live_steps,
                        **sim_res,
                    }
                return {
                    "ok": bool(live_steps),
                    "status": "live_completed" if live_steps else "study_required",
                    "adapter_id": self.id,
                    "solver": solver,
                    "live_steps": live_steps,
                    "message": (
                        "Live Creo Simulate step completed. To solve headlessly, pass a saved .mdb "
                        "study in input_path (pfcls VB API cannot author brand-new ProMech loads/"
                        "constraints from scratch without an .mdb, mapkey macro, or C++ TOOLKIT)."
                    ),
                }

            info = self.probe()
            legacy_available = (
                info["bridge_url"] or info["binaries"]["ccx"] or info["binaries"]["gmsh"]
            )
            return {
                "ok": False,
                "status": "pending_adapter" if legacy_available else "not_configured",
                "adapter_id": self.id,
                "solver": solver,
                "input_path": input_path,
                "supported_solvers": list(SUPPORTED_SIMULATION_SOLVERS),
                "message": "CAE simulation runner adapter is pending configuration/implementation.",
            }

        mcp.tool(name="cae_simulation_status")(_cae_simulation_status)
        mcp.tool(name="cae_run_analysis")(_cae_run_analysis)
        mcp.tool(name="creo_simulate_discover_studies")(_creo_simulate_discover_studies)
        return [
            "cae_simulation_status",
            "cae_run_analysis",
            "creo_simulate_discover_studies",
        ]


__all__ = ["CaeSimulationAdapter", "SUPPORTED_SIMULATION_SOLVERS"]
