"""Subprocess/worker runner and environment provisioning for direct PTC Creo COM control."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from qone_plugin.adapters.mcad_commercial.creo_probe import (
    CREO_ASYNC_PROGID,
    default_creo_venv_python,
    probe_creo_environment,
)
from qone_plugin.adapters.mcad_commercial.creo_worker import send_worker_action
from qone_plugin.core.model_db import ModelDbManager
from qone_plugin.core.qone_bridge import QOneBridge
from qone_plugin.core.step_checker import check_step_file

SUPPORTED_CREO_ACTIONS: tuple[str, ...] = (
    "list_sessions",
    "attach_live",
    "session_info",
    "list_models",
    "get_model_info",
    "windchill_info",
    "retrieve_model",
    "create_drawing",
    "list_symbols",
    "place_symbol",
    "annotate_drawing",
    "show_model_annotations",
    "set_drawing_params",
    "import_step",
    "assemble_component",
    "export_step",
    "export_pdf",
    "capture_viewport",
    "get_material",
    "set_material",
    "run_macro",
    "execute_python",
)


def _bridge_script_path() -> Path:
    return Path(__file__).resolve().with_name("creo_bridge.py")


def _index_creo_model(
    model_db: ModelDbManager | None,
    model_info: dict[str, Any] | None,
    bbox: dict[str, Any] | None,
    mass_props: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if model_db is None or not model_info:
        return None
    name = str(model_info.get("file_name") or model_info.get("common_name") or "creo_model")
    volume = float((mass_props or {}).get("volume") or 0.0)
    surface_area = float((mass_props or {}).get("surface_area") or 0.0)
    bb = bbox or {}
    body = {
        "body_id": name,
        "name": name,
        "volume_mm3": volume,
        "area_mm2": surface_area,
        "min_x": float(bb.get("min_x", 0.0)),
        "min_y": float(bb.get("min_y", 0.0)),
        "min_z": float(bb.get("min_z", 0.0)),
        "max_x": float(bb.get("max_x", 0.0)),
        "max_y": float(bb.get("max_y", 0.0)),
        "max_z": float(bb.get("max_z", 0.0)),
    }
    return model_db.load_snapshot({"bodies": [body]})


def setup_creo_env(
    dry_run: bool = True,
    install: bool = False,
    venv_dir: str | None = None,
) -> dict[str, Any]:
    """Inspect or provision a managed Python venv with pywin32 for PTC Creo COM."""
    env_info = probe_creo_environment()
    if not env_info["supported_platform"]:
        return {
            "ok": False,
            "error": "unsupported_platform",
            "message": "Direct PTC Creo COM control is only supported on Windows.",
            "probe": env_info,
        }

    target_venv = (
        Path(venv_dir).resolve()
        if venv_dir
        else default_creo_venv_python().parent.parent
    )
    target_python = target_venv / "Scripts" / "python.exe"
    uv_bin = shutil.which("uv")

    if env_info["pywin32_available"] and not install:
        return {
            "ok": True,
            "dry_run": dry_run,
            "installed": True,
            "creo_python": env_info["creo_python"],
            "pfcls_com_registered": env_info["pfcls_com_registered"],
            "probe": env_info,
            "message": (
                "pywin32 is already available for Creo COM."
                if env_info["pfcls_com_registered"]
                else (
                    "pywin32 is ready, but pfcls COM is not registered. "
                    "Run vb_api_register.bat as Administrator."
                )
            ),
        }

    if dry_run or not install:
        return {
            "ok": True,
            "dry_run": True,
            "installed": False,
            "target_venv": str(target_venv),
            "target_python": str(target_python),
            "installer": "uv" if uv_bin else "venv+pip",
            "pfcls_com_registered": env_info["pfcls_com_registered"],
            "probe": env_info,
            "message": (
                "pywin32 is missing. Pass dry_run=False, install=True to provision "
                f"{target_venv} with pywin32."
            ),
        }

    target_venv.parent.mkdir(parents=True, exist_ok=True)
    try:
        if uv_bin:
            if not target_python.is_file():
                subprocess.run(
                    [uv_bin, "venv", str(target_venv)],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
            completed = subprocess.run(
                [uv_bin, "pip", "install", "--python", str(target_python), "pywin32"],
                check=False,
                capture_output=True,
                text=True,
                timeout=300,
            )
        else:
            if not target_python.is_file():
                subprocess.run(
                    [sys.executable, "-m", "venv", str(target_venv)],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
            completed = subprocess.run(
                [str(target_python), "-m", "pip", "install", "pywin32"],
                check=False,
                capture_output=True,
                text=True,
                timeout=300,
            )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        return {
            "ok": False,
            "error": "creo_setup_failed",
            "message": f"Failed to provision Creo pywin32 environment: {exc}",
            "target_venv": str(target_venv),
        }

    refreshed = probe_creo_environment()
    return {
        "ok": completed.returncode == 0 and refreshed["pywin32_available"],
        "dry_run": False,
        "returncode": completed.returncode,
        "target_venv": str(target_venv),
        "creo_python": refreshed["creo_python"],
        "stdout": completed.stdout[-2000:],
        "stderr": completed.stderr[-2000:],
        "probe": refreshed,
    }


def run_creo_action(
    action: str = "list_sessions",
    *,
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
    script: str | None = None,
    display: bool = True,
    regenerate: bool = True,
    save: bool = False,
    launch_viewer: bool = False,
    color_depth: str = "mono",
    working_dir: str | None = None,
    drawing_id: str | None = None,
    project_id: str | None = None,
    summary: str | None = None,
    extra_payload: dict[str, Any] | None = None,
    timeout_s: float = 60.0,
    model_db: ModelDbManager | None = None,
    bridge: QOneBridge | None = None,
) -> dict[str, Any]:
    """Execute a live PTC Creo action via persistent worker (if running) or isolated COM subprocess."""
    if action not in SUPPORTED_CREO_ACTIONS:
        return {
            "ok": False,
            "error": "unsupported_action",
            "adapter_id": "mcad_commercial",
            "suite": "creo",
            "action": action,
            "supported_actions": list(SUPPORTED_CREO_ACTIONS),
            "message": f"Unsupported Creo action {action!r}.",
        }

    env_info = probe_creo_environment()
    if action == "list_sessions":
        return {
            "ok": True,
            "adapter_id": "mcad_commercial",
            "suite": "creo",
            "action": action,
            "status": "ready" if env_info["available"] else "not_configured",
            "live_creo_ready": env_info["live_creo_ready"],
            "sessions": env_info["running_sessions"],
            "probe": env_info,
        }

    if not env_info["supported_platform"]:
        return {
            "ok": False,
            "error": "unsupported_platform",
            "adapter_id": "mcad_commercial",
            "suite": "creo",
            "action": action,
            "message": "Direct PTC Creo COM control requires Windows.",
        }

    if not env_info["pfcls_com_registered"]:
        return {
            "ok": False,
            "error": "pfcls_com_not_registered",
            "adapter_id": "mcad_commercial",
            "suite": "creo",
            "action": action,
            "probe": env_info,
            "message": (
                f"COM ProgID {CREO_ASYNC_PROGID!r} is not registered. "
                "Run vb_api_register.bat (or pfclscom.exe /regserver) as Administrator."
            ),
        }

    if not env_info["pywin32_available"] or not env_info["creo_python"]:
        return {
            "ok": False,
            "error": "pywin32_unavailable",
            "adapter_id": "mcad_commercial",
            "suite": "creo",
            "action": action,
            "probe": env_info,
            "message": (
                "pywin32 is not installed. Run creo_setup(dry_run=False, install=True) "
                "or set QONE_CREO_PYTHON to a Python interpreter with pywin32."
            ),
        }

    if not env_info["running_sessions"]:
        return {
            "ok": False,
            "error": "creo_not_running",
            "adapter_id": "mcad_commercial",
            "suite": "creo",
            "action": action,
            "probe": env_info,
            "message": "No running PTC Creo (xtop.exe) session detected. Open Creo first.",
        }

    payload: dict[str, Any] = {
        "action": action,
        "document_path": document_path,
        "step_path": step_path or document_path,
        "output_path": output_path,
        "model_name": model_name,
        "model_type": model_type,
        "assembly_name": assembly_name,
        "component_name": component_name,
        "translation": translation,
        "rotation_matrix": rotation_matrix,
        "parameters": parameters,
        "script": script,
        "display": display,
        "regenerate": regenerate,
        "save": save,
        "launch_viewer": launch_viewer,
        "color_depth": color_depth,
        "working_dir": working_dir,
        "connect_timeout_s": min(max(int(timeout_s // 2), 5), 30),
    }
    if extra_payload:
        for k, v in extra_payload.items():
            if v is not None:
                payload[k] = v

    # Prefer warm persistent localhost worker when running/configured; fall back to subprocess.
    response: dict[str, Any] | None = send_worker_action(payload, timeout_s=timeout_s)
    used_transport = "persistent_worker" if response is not None else "subprocess"

    if response is None:
        sub_env = os.environ.copy()
        if env_info.get("pro_comm_msg_exe"):
            sub_env["PRO_COMM_MSG_EXE"] = str(env_info["pro_comm_msg_exe"])

        try:
            completed = subprocess.run(
                [str(env_info["creo_python"]), str(_bridge_script_path())],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env=sub_env,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "error": "creo_timeout",
                "adapter_id": "mcad_commercial",
                "suite": "creo",
                "action": action,
                "timeout_s": timeout_s,
                "message": f"Creo COM operation timed out after {timeout_s}s.",
            }
        except OSError as exc:
            return {
                "ok": False,
                "error": "creo_subprocess_failed",
                "adapter_id": "mcad_commercial",
                "suite": "creo",
                "action": action,
                "message": str(exc),
            }

        raw_out = (completed.stdout or "").strip()
        try:
            response = json.loads(raw_out) if raw_out else {}
        except json.JSONDecodeError:
            return {
                "ok": False,
                "error": "invalid_bridge_output",
                "adapter_id": "mcad_commercial",
                "suite": "creo",
                "action": action,
                "returncode": completed.returncode,
                "stdout": raw_out[-1000:],
                "stderr": (completed.stderr or "")[-1000:],
                "message": "Creo COM helper returned non-JSON output.",
            }

    if not isinstance(response, dict):
        return {
            "ok": False,
            "error": "invalid_bridge_output",
            "adapter_id": "mcad_commercial",
            "suite": "creo",
            "action": action,
            "message": "Creo COM helper returned unexpected payload type.",
        }

    response.setdefault("adapter_id", "mcad_commercial")
    response.setdefault("suite", "creo")
    response.setdefault("action", action)
    response.setdefault("transport", used_transport)

    if response.get("ok"):
        if action in ("get_model_info", "import_step"):
            indexed = _index_creo_model(
                model_db,
                response.get("model"),
                response.get("bbox"),
                response.get("mass_properties"),
            )
            if indexed is not None:
                response["model_db_indexed"] = indexed

        if action == "export_step" and response.get("output_path"):
            step_check = check_step_file(response["output_path"]).to_dict()
            response["step_check"] = step_check
            if drawing_id:
                active_bridge = bridge or QOneBridge()
                sync_res = active_bridge.sync_sources_and_push_model(
                    drawing_id=drawing_id,
                    step_path=response["output_path"],
                    project_id=project_id,
                    summary=summary or f"Exported from PTC Creo ({(response.get('model') or {}).get('file_name', '')})",
                )
                response["bridge_sync"] = sync_res
                if not sync_res.get("ok"):
                    response["ok"] = False
                    response["error"] = "bridge_sync_failed"

        if action == "export_pdf" and response.get("output_path") and drawing_id:
            active_bridge = bridge or QOneBridge()
            sync_res = active_bridge.sync_sources_and_push_model(
                drawing_id=drawing_id,
                pdf_path=response["output_path"],
                project_id=project_id,
                summary=summary or f"Exported 2D PDF from PTC Creo ({(response.get('model') or {}).get('file_name', '')})",
            )
            response["bridge_sync"] = sync_res
            if not sync_res.get("ok"):
                response["ok"] = False
                response["error"] = "bridge_sync_failed"

    return response


__all__ = [
    "SUPPORTED_CREO_ACTIONS",
    "run_creo_action",
    "setup_creo_env",
]
