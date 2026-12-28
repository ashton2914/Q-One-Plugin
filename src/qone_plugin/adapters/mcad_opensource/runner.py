"""Bounded subprocess script runner for open-source MCAD engines."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from qone_plugin.core.qone_bridge import QOneBridge
from qone_plugin.core.step_checker import check_step_file

SUPPORTED_ENGINES: tuple[str, ...] = ("build123d", "cadquery", "freecadcmd", "openscad")
_PYTHON_ENGINES: frozenset[str] = frozenset({"build123d", "cadquery"})
_MAX_OUTPUT_CHARS = 16_384


def is_engine_available(engine: str) -> bool:
    """Return True if the specified open-source CAD engine is available locally."""
    if engine in _PYTHON_ENGINES:
        return importlib.util.find_spec(engine) is not None
    if engine in ("freecadcmd", "openscad"):
        return shutil.which(engine) is not None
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
        return [shutil.which("freecadcmd") or "freecadcmd", str(script_file)]
    if engine == "openscad":
        cmd = [shutil.which("openscad") or "openscad"]
        if step_out is not None:
            cmd.extend(["-o", str(step_out)])
        cmd.append(str(script_file))
        return cmd
    raise ValueError(f"Unsupported engine: {engine}")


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
        p = Path(script_path)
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
    step_out = Path(step_path) if step_path else None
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
    resolved_step_path: str | None = None
    if step_out is not None and step_out.is_file():
        resolved_step_path = str(step_out)
        step_check = check_step_file(step_out).to_dict()

    bridge_sync: dict[str, Any] | None = None
    if drawing_id:
        active_bridge = bridge or QOneBridge()
        source_kind = f"python-{engine}" if engine in _PYTHON_ENGINES else engine
        source_rel_path = entry_path or f"src/part.{ext}"
        bridge_sync = active_bridge.sync_sources_and_push_model(
            drawing_id=drawing_id,
            sources=[{"path": source_rel_path, "kind": source_kind, "content": source_text}],
            step_path=resolved_step_path,
            pdf_path=pdf_path,
            dxf_path=dxf_path,
            summary=summary,
            project_id=project_id,
        )

    return {
        "ok": True,
        "engine": engine,
        "returncode": proc.returncode,
        "stdout": stdout_text,
        "stderr": stderr_text,
        "step_path": resolved_step_path,
        "step_check": step_check,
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
