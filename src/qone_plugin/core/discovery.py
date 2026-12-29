"""Environment, Python package, CLI binary, and Q-One Desktop MCP discovery."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from qone_plugin.core.qone_bridge import DEFAULT_QONE_MCP_URL, HttpRequester, QOneBridge

PROBED_PACKAGES: tuple[str, ...] = (
    "build123d",
    "cadquery",
    "OCP",
    "ezdxf",
    "trimesh",
)

PROBED_BINARIES: tuple[str, ...] = (
    "freecadcmd",
    "openscad",
    "kicad-cli",
    "ngspice",
    "ccx",
    "gmsh",
    "blender",
)

_MACOS_APP_BINARIES: dict[str, tuple[str, ...]] = {
    "freecadcmd": (
        "/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd",
        "/Applications/FreeCAD.app/Contents/MacOS/FreeCADCmd",
    ),
    "openscad": ("/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD",),
    "kicad-cli": ("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",),
    "blender": ("/Applications/Blender.app/Contents/MacOS/Blender",),
}


def resolve_binary(name: str) -> str | None:
    """Resolve a CAD/EDA/CAE CLI binary via PATH or standard macOS/Windows install locations."""
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "darwin":
        for candidate in _MACOS_APP_BINARIES.get(name, ()):
            if Path(candidate).is_file() and os.access(candidate, os.X_OK):
                return candidate
        home_app = Path.home() / "Applications"
        for candidate in _MACOS_APP_BINARIES.get(name, ()):
            rel = candidate.removeprefix("/Applications/")
            user_candidate = home_app / rel
            if user_candidate.is_file() and os.access(user_candidate, os.X_OK):
                return str(user_candidate)
    return None


def _probe_package(name: str) -> dict[str, Any]:
    spec = importlib.util.find_spec(name)
    if spec is None:
        return {"installed": False, "version": None}
    version: str | None = None
    try:
        version = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        version = None
    return {"installed": True, "version": version}


def _probe_binary(name: str) -> dict[str, Any]:
    path = resolve_binary(name)
    return {"installed": path is not None, "path": path}


def discover_capabilities(
    qone_url: str | None = None,
    probe_qone: bool = True,
    requester: HttpRequester | None = None,
) -> dict[str, Any]:
    """Probe local engineering packages, CLI binaries, and Q-One Desktop reachability."""
    packages = {pkg: _probe_package(pkg) for pkg in PROBED_PACKAGES}
    binaries = {binary: _probe_binary(binary) for binary in PROBED_BINARIES}

    bridge = QOneBridge(url=qone_url, requester=requester)
    if not probe_qone:
        qone_info: dict[str, Any] = {
            "reachable": False,
            "url": bridge.url or DEFAULT_QONE_MCP_URL,
            "status": "skipped",
            "projects_count": None,
            "message": "Q-One Desktop probe skipped.",
        }
    else:
        res = bridge.list_open_projects()
        if res.get("ok"):
            data = res.get("data")
            projects = data.get("projects", []) if isinstance(data, dict) else []
            qone_info = {
                "reachable": True,
                "url": bridge.url,
                "status": "online",
                "projects_count": len(projects) if isinstance(projects, list) else None,
                "message": "Q-One Desktop MCP server is online.",
            }
        else:
            err_code = res.get("error", "offline")
            status = "unauthorized" if err_code == "qone_desktop_unauthorized" else "offline"
            qone_info = {
                "reachable": False,
                "url": bridge.url,
                "status": status,
                "projects_count": None,
                "message": res.get("message", "Q-One Desktop MCP server is offline."),
            }

    return {
        "qone_desktop": qone_info,
        "packages": packages,
        "binaries": binaries,
    }
