"""Bounded subprocess script runner for open-source MCAD engines."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from qone_plugin.core.discovery import resolve_binary
from qone_plugin.core.qone_bridge import QOneBridge
from qone_plugin.core.step_checker import check_step_file

if TYPE_CHECKING:
    from qone_plugin.core.model_db import ModelDbManager

SUPPORTED_ENGINES: tuple[str, ...] = ("build123d", "cadquery", "freecadcmd", "openscad")
_PYTHON_ENGINES: frozenset[str] = frozenset({"build123d", "cadquery"})
_MAX_OUTPUT_CHARS = 16_384


def is_engine_available(engine: str) -> bool:
    """Return True if the specified open-source CAD engine is available locally."""
    if engine in _PYTHON_ENGINES:
        return importlib.util.find_spec(engine) is not None
    if engine in ("freecadcmd", "openscad"):
        return resolve_binary(engine) is not None
    return False


def _truncate(text: str | None, limit: int = _MAX_OUTPUT_CHARS) -> str:
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[truncated]..."


def _build_command(
    engine: str,
    script_file: Path,
    step_out: Path | None,
) -> list[str]:
    if engine in _PYTHON_ENGINES:
        return [sys.executable, str(script_file)]
    if engine == "freecadcmd":
        return [resolve_binary("freecadcmd") or "freecadcmd", str(script_file)]
    if engine == "openscad":
        cmd = [resolve_binary("openscad") or "openscad"]
        if step_out is not None:
            cmd.extend(["-o", str(step_out)])
        cmd.append(str(script_file))
        return cmd
    raise ValueError(f"Unsupported engine: {engine}")


def _index_step_in_model_db(
    *,
    step_out: Path,
    engine: str,
    step_check: dict[str, Any],
    model_db: ModelDbManager | None,
) -> dict[str, Any]:
    """Index STEP check metadata, topology counts, and bbox into ModelDbManager."""
    if model_db is None:
        from qone_plugin.server import DEFAULT_MODEL_DB

        target_db = DEFAULT_MODEL_DB
    else:
        target_db = model_db

    bbox = step_check.get("bbox") or {}
    part_name = step_out.stem or "part"
    snapshot: dict[str, Any] = {
        "meta": {
            "source": "exec_cad_script",
            "engine": engine,
            "step_path": str(step_out),
            "schema": step_check.get("schema"),
            "header_valid": step_check.get("header_valid"),
            "geometry_valid": step_check.get("geometry_valid"),
            "solids": step_check.get("solids"),
            "shells": step_check.get("shells"),
            "faces": step_check.get("faces"),
            "edges": step_check.get("edges"),
            "vertices": step_check.get("vertices"),
        },
        "components": [
            {
                "comp_id": "comp_1",
                "parent_id": None,
                "name": part_name,
                "occurrence_count": 1,
            }
        ],
        "bodies": [
            {
                "body_id": "body_1",
                "comp_id": "comp_1",
                "name": part_name,
                "volume_mm3": step_check.get("volume_mm3"),
                "area_mm2": step_check.get("surface_area_mm2"),
                "min_x": bbox.get("min_x"),
                "min_y": bbox.get("min_y"),
                "min_z": bbox.get("min_z"),
                "max_x": bbox.get("max_x"),
                "max_y": bbox.get("max_y"),
                "max_z": bbox.get("max_z"),
            }
        ],
    }
    return target_db.load_snapshot(snapshot)


def exec_cad_script(
    engine: str,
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
    bridge: QOneBridge | None = None,
    model_db: ModelDbManager | None = None,
) -> dict[str, Any]:
    """Execute a parametric CAD script in a bounded subprocess and optionally sync to Q-One."""
    if engine not in SUPPORTED_ENGINES:
        return {
            "ok": False,
            "error": "unsupported_engine",
            "engine": engine,
            "supported_engines": list(SUPPORTED_ENGINES),
            "message": f"Unsupported engine {engine!r}. Expected one of {SUPPORTED_ENGINES}.",
        }

    if not is_engine_available(engine):
        return {
            "ok": False,
            "error": "engine_unavailable",
            "engine": engine,
            "message": f"Engine {engine!r} is not installed or not on PATH.",
        }

    source_text = script
    if source_text is None and script_path is not None:
        p = Path(script_path).resolve()
        if not p.is_file():
            return {
                "ok": False,
                "error": "script_not_found",
                "message": f"Script file not found: {script_path}",
            }
        source_text = p.read_text(encoding="utf-8")

    if not source_text or not source_text.strip():
        return {
            "ok": False,
            "error": "empty_script",
            "message": "Provide a non-empty 'script' or readable 'script_path'.",
        }

    ext = "scad" if engine == "openscad" else "py"
    step_out = Path(step_path).resolve() if step_path else None
    resolved_pdf_path = str(Path(pdf_path).resolve()) if pdf_path else None
    resolved_dxf_path = str(Path(dxf_path).resolve()) if dxf_path else None
    if step_out is not None:
        step_out.parent.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    if step_out is not None:
        env["QONE_OUTPUT_STEP"] = str(step_out)
        env["OUTPUT_STEP"] = str(step_out)

    with tempfile.TemporaryDirectory(prefix="qone_cad_") as tmpdir:
        tmp_script = Path(tmpdir) / f"model.{ext}"
        tmp_script.write_text(source_text, encoding="utf-8")
        cmd = _build_command(engine, tmp_script, step_out)

        try:
            proc = subprocess.run(
                cmd,
                cwd=tmpdir,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            return {
                "ok": False,
                "error": "execution_timeout",
                "engine": engine,
                "timeout_s": timeout_s,
                "stdout": _truncate(exc.stdout if isinstance(exc.stdout, str) else None),
                "stderr": _truncate(exc.stderr if isinstance(exc.stderr, str) else None),
                "message": f"CAD script timed out after {timeout_s}s.",
            }
        except OSError as exc:
            return {
                "ok": False,
                "error": "subprocess_error",
                "engine": engine,
                "message": f"Failed to launch {engine}: {exc}",
            }

    stdout_text = _truncate(proc.stdout)
    stderr_text = _truncate(proc.stderr)
    if proc.returncode != 0:
        return {
            "ok": False,
            "error": "script_execution_failed",
            "engine": engine,
            "returncode": proc.returncode,
            "stdout": stdout_text,
            "stderr": stderr_text,
            "message": f"{engine} exited with code {proc.returncode}.",
        }

    step_check: dict[str, Any] | None = None
    model_db_indexed: dict[str, Any] | None = None
    resolved_step_path: str | None = None
    if step_out is not None:
        if not step_out.is_file():
            return {
                "ok": False,
                "error": "step_output_missing",
                "engine": engine,
                "returncode": proc.returncode,
                "stdout": stdout_text,
                "stderr": stderr_text,
                "expected_step_path": str(step_out),
                "message": f"{engine} exited with code 0 without creating expected STEP file: {step_out}",
            }
        resolved_step_path = str(step_out)
        step_check = check_step_file(step_out).to_dict()
        model_db_indexed = _index_step_in_model_db(
            step_out=step_out,
            engine=engine,
            step_check=step_check,
            model_db=model_db,
        )

    bridge_sync: dict[str, Any] | None = None
    if drawing_id:
        active_bridge = bridge or QOneBridge()
        source_kind = f"python-{engine}" if engine in _PYTHON_ENGINES else engine
        source_rel_path = entry_path or f"src/part.{ext}"
        bridge_sync = active_bridge.sync_sources_and_push_model(
            drawing_id=drawing_id,
            sources=[{"path": source_rel_path, "kind": source_kind, "content": source_text}],
            step_path=resolved_step_path,
            pdf_path=resolved_pdf_path,
            dxf_path=resolved_dxf_path,
            summary=summary,
            project_id=project_id,
        )
        if not bridge_sync.get("ok"):
            return {
                "ok": False,
                "error": "bridge_sync_failed",
                "engine": engine,
                "returncode": proc.returncode,
                "stdout": stdout_text,
                "stderr": stderr_text,
                "step_path": resolved_step_path,
                "step_check": step_check,
                "model_db_indexed": model_db_indexed,
                "bridge_sync": bridge_sync,
                "message": bridge_sync.get("message") or "Failed to sync CAD artifacts to Q-One Desktop.",
            }

    return {
        "ok": True,
        "engine": engine,
        "returncode": proc.returncode,
        "stdout": stdout_text,
        "stderr": stderr_text,
        "step_path": resolved_step_path,
        "step_check": step_check,
        "model_db_indexed": model_db_indexed,
        "bridge_sync": bridge_sync,
    }


def setup_opensource_env(
    packages: list[str] | None = None,
    dry_run: bool = True,
    install: bool = False,
    timeout_s: float = 300.0,
) -> dict[str, Any]:
    """Inspect or install core open-source CAD Python packages (build123d, ezdxf)."""
    target_packages = list(packages) if packages else ["build123d", "ezdxf"]
    installed: dict[str, bool] = {
        pkg: importlib.util.find_spec(pkg) is not None for pkg in target_packages
    }
    missing = [pkg for pkg, present in installed.items() if not present]
    install_cmd = [sys.executable, "-m", "pip", "install", *missing] if missing else []

    if dry_run or not install or not missing:
        return {
            "ok": True,
            "dry_run": True,
            "python": sys.executable,
            "installed": installed,
            "missing_packages": missing,
            "install_command": install_cmd,
            "message": (
                "All requested packages are already installed."
                if not missing
                else f"Missing packages: {', '.join(missing)}. Pass dry_run=False, install=True to install."
            ),
        }

    try:
        proc = subprocess.run(
            install_cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {
            "ok": False,
            "dry_run": False,
            "error": "install_failed",
            "install_command": install_cmd,
            "message": f"Package installation failed: {exc}",
        }

    return {
        "ok": proc.returncode == 0,
        "dry_run": False,
        "returncode": proc.returncode,
        "install_command": install_cmd,
        "stdout": _truncate(proc.stdout),
        "stderr": _truncate(proc.stderr),
        "message": (
            "Open-source CAD packages installed."
            if proc.returncode == 0
            else f"pip install exited with code {proc.returncode}."
        ),
    }
