"""Stdlib-only PTC Creo host, VB API COM, and running-session diagnostics."""

from __future__ import annotations

import glob
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

CREO_ASYNC_PROGID = "pfcls.pfcAsyncConnection"
CREO_DEFAULT_ROOT_GLOB = r"C:\Program Files\PTC\Creo *"


def _read_windows_registry_env(var_name: str) -> str | None:
    """Read an environment variable from HKCU/HKLM when not present in os.environ."""
    if sys.platform != "win32":
        return None
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return None

    locations = (
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ),
    )
    for root, subkey in locations:
        try:
            with winreg.OpenKey(root, subkey) as key:
                value, _ = winreg.QueryValueEx(key, var_name)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        except OSError:
            continue
    return None


def check_progid_registered(progid: str = CREO_ASYNC_PROGID) -> bool:
    """Return True if a Windows COM ProgID exists in HKEY_CLASSES_ROOT."""
    if sys.platform != "win32":
        return False
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid):
            return True
    except OSError:
        return False


def find_creo_installations() -> list[dict[str, Any]]:
    """Discover local PTC Creo installations and VB API binaries on Windows."""
    if sys.platform != "win32":
        return []

    installs: list[dict[str, Any]] = []
    for raw_dir in sorted(glob.glob(CREO_DEFAULT_ROOT_GLOB), reverse=True):
        root = Path(raw_dir)
        if not root.is_dir():
            continue
        common_obj = root / "Common Files" / "x86e_win64" / "obj"
        pfclscom = common_obj / "pfclscom.exe"
        pro_comm_msg = common_obj / "pro_comm_msg.exe"
        vb_register_bat = root / "Common Files" / "vbapi" / "vbapi_examples" / "vb_api_register.bat"
        if not vb_register_bat.is_file():
            alt_bat = root / "Common Files" / "vbapi" / "vb_api_register.bat"
            vb_register_bat = alt_bat if alt_bat.is_file() else root / "Parametric" / "bin" / "vb_api_register.bat"

        installs.append(
            {
                "version_dir": root.name,
                "install_root": str(root),
                "pfclscom_exe": str(pfclscom) if pfclscom.is_file() else None,
                "pro_comm_msg_exe": str(pro_comm_msg) if pro_comm_msg.is_file() else None,
                "vb_api_register_bat": str(vb_register_bat) if vb_register_bat.is_file() else None,
            }
        )
    return installs


def resolve_pro_comm_msg_exe(installations: list[dict[str, Any]] | None = None) -> str | None:
    """Resolve PRO_COMM_MSG_EXE from env, Windows registry, or discovered Creo install."""
    env_val = os.environ.get("PRO_COMM_MSG_EXE", "").strip()
    if env_val and Path(env_val).is_file():
        return env_val

    reg_val = _read_windows_registry_env("PRO_COMM_MSG_EXE")
    if reg_val and Path(reg_val).is_file():
        return reg_val

    found = installations if installations is not None else find_creo_installations()
    for item in found:
        candidate = item.get("pro_comm_msg_exe")
        if isinstance(candidate, str) and Path(candidate).is_file():
            return candidate
    return None


def list_running_creo_processes(timeout_s: float = 5.0) -> list[dict[str, Any]]:
    """Inspect running PTC Creo (xtop.exe) processes and window titles without touching GUI."""
    if sys.platform != "win32":
        return []

    ps_cmd = (
        "Get-Process -Name xtop -ErrorAction SilentlyContinue | "
        "Select-Object Id, ProcessName, MainWindowTitle | ConvertTo-Json -Compress"
    )
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []

    raw = (completed.stdout or "").strip()
    if not raw:
        return []

    import json

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []

    rows = parsed if isinstance(parsed, list) else [parsed]
    processes: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        processes.append(
            {
                "pid": row.get("Id"),
                "process_name": row.get("ProcessName", "xtop"),
                "window_title": (row.get("MainWindowTitle") or "").strip(),
            }
        )
    return processes


def default_creo_venv_python() -> Path:
    """Return the default managed Creo venv Python path (~/.qone-plugin/creo-venv)."""
    home = Path.home()
    if sys.platform == "win32":
        return home / ".qone-plugin" / "creo-venv" / "Scripts" / "python.exe"
    return home / ".qone-plugin" / "creo-venv" / "bin" / "python"


def _python_has_win32com(python_exe: str, timeout_s: float = 5.0) -> bool:
    """Return True if the given Python executable can import win32com.client."""
    if Path(python_exe).resolve() == Path(sys.executable).resolve():
        try:
            import importlib.util

            return importlib.util.find_spec("win32com.client") is not None
        except Exception:
            return False
    try:
        completed = subprocess.run(
            [python_exe, "-c", "import win32com.client"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return completed.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def resolve_creo_python() -> tuple[str | None, bool]:
    """Find a Python interpreter with pywin32 installed for running creo_bridge.py."""
    if sys.platform != "win32":
        return None, False

    candidates: list[str] = []
    env_py = os.environ.get("QONE_CREO_PYTHON", "").strip()
    if env_py:
        candidates.append(env_py)
    candidates.append(sys.executable)
    managed = default_creo_venv_python()
    if managed.is_file():
        candidates.append(str(managed))

    seen: set[str] = set()
    for cand in candidates:
        if not cand:
            continue
        norm = os.path.normcase(os.path.abspath(cand))
        if norm in seen or not Path(cand).is_file():
            continue
        seen.add(norm)
        if _python_has_win32com(cand):
            return cand, True

    return None, False


def probe_creo_environment() -> dict[str, Any]:
    """Return a structured readiness report for direct local PTC Creo COM control."""
    if sys.platform != "win32":
        return {
            "platform": sys.platform,
            "supported_platform": False,
            "available": False,
            "active_bridge": "unsupported_platform",
            "creo_installations": [],
            "pro_comm_msg_exe": None,
            "pfcls_com_registered": False,
            "pywin32_available": False,
            "creo_python": None,
            "running_sessions": [],
            "live_creo_ready": False,
            "missing_prerequisites": ["windows_os"],
        }

    installs = find_creo_installations()
    pro_comm_msg = resolve_pro_comm_msg_exe(installs)
    pfcls_registered = check_progid_registered(CREO_ASYNC_PROGID)
    creo_python, pywin32_ok = resolve_creo_python()
    running = list_running_creo_processes()

    missing: list[str] = []
    if not installs and not pfcls_registered:
        missing.append("creo_installation")
    if not pro_comm_msg:
        missing.append("pro_comm_msg_exe")
    if not pfcls_registered:
        missing.append("pfcls_com_registration")
    if not pywin32_ok:
        missing.append("pywin32")

    available = pfcls_registered and pywin32_ok and (pro_comm_msg is not None)
    live_ready = available and len(running) > 0

    return {
        "platform": sys.platform,
        "supported_platform": True,
        "available": available,
        "active_bridge": "native_pfcls_com" if available else "unavailable",
        "creo_installations": installs,
        "pro_comm_msg_exe": pro_comm_msg,
        "pfcls_com_registered": pfcls_registered,
        "pywin32_available": pywin32_ok,
        "creo_python": creo_python,
        "running_sessions": running,
        "live_creo_ready": live_ready,
        "missing_prerequisites": missing,
    }


__all__ = [
    "CREO_ASYNC_PROGID",
    "check_progid_registered",
    "default_creo_venv_python",
    "find_creo_installations",
    "list_running_creo_processes",
    "probe_creo_environment",
    "resolve_creo_python",
    "resolve_pro_comm_msg_exe",
]
