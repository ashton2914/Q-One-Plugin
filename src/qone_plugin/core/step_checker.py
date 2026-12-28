"""Neutral ISO-10303-21 STEP header & optional OCP B-Rep geometry checker."""

from __future__ import annotations

import importlib.util
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_FILE_SCHEMA_RE = re.compile(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", re.IGNORECASE)
_HEADER_READ_BYTES = 262_144
_TAIL_READ_BYTES = 4_096


@dataclass(frozen=True)
class StepCheckResult:
    """Structured result returned by check_step_file."""

    ok: bool
    status: str
    step_path: str
    kernel_available: bool
    kernel: str | None
    header_valid: bool
    schema: str | None
    file_size_bytes: int | None
    geometry_valid: bool | None = None
    solids: int | None = None
    shells: int | None = None
    faces: int | None = None
    edges: int | None = None
    vertices: int | None = None
    volume_mm3: float | None = None
    surface_area_mm2: float | None = None
    bbox: dict[str, float] | None = None
    issues: list[str] = field(default_factory=list)
    baseline_diff: dict[str, Any] | None = None
    message: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize result to a JSON-safe dictionary."""
        return {
            "ok": self.ok,
            "status": self.status,
            "step_path": self.step_path,
            "kernel_available": self.kernel_available,
            "kernel": self.kernel,
            "header_valid": self.header_valid,
            "schema": self.schema,
            "file_size_bytes": self.file_size_bytes,
            "geometry_valid": self.geometry_valid,
            "solids": self.solids,
            "shells": self.shells,
            "faces": self.faces,
            "edges": self.edges,
            "vertices": self.vertices,
            "volume_mm3": self.volume_mm3,
            "surface_area_mm2": self.surface_area_mm2,
            "bbox": dict(self.bbox) if self.bbox is not None else None,
            "issues": list(self.issues),
            "baseline_diff": dict(self.baseline_diff) if self.baseline_diff is not None else None,
            "message": self.message,
            "error": self.error,
        }


def _detect_available_kernel() -> str | None:
    """Return the first available Python B-Rep kernel package name, or None."""
    for pkg in ("OCP", "build123d", "cadquery"):
        if importlib.util.find_spec(pkg) is not None:
            return pkg
    return None


def _read_step_head_and_tail(path: Path) -> tuple[str, str, int]:
    """Read header prefix, footer suffix, and byte size of a STEP file."""
    size = path.stat().st_size
    with path.open("rb") as fh:
        head_bytes = fh.read(_HEADER_READ_BYTES)
        if size > _HEADER_READ_BYTES:
            fh.seek(max(0, size - _TAIL_READ_BYTES))
            tail_bytes = fh.read(_TAIL_READ_BYTES)
        else:
            tail_bytes = head_bytes
    return (
        head_bytes.decode("utf-8", errors="replace"),
        tail_bytes.decode("utf-8", errors="replace"),
        size,
    )


def _parse_step_header(head_text: str, tail_text: str) -> tuple[bool, str | None]:
    """Verify basic ISO-10303-21 STEP envelope markers and extract FILE_SCHEMA."""
    has_start = "ISO-10303-21;" in head_text
    has_end = "END-ISO-10303-21;" in tail_text
    has_header = "HEADER;" in head_text
    has_data = "DATA;" in head_text

    schema_match = _FILE_SCHEMA_RE.search(head_text)
    schema = schema_match.group(1) if schema_match else None
    header_valid = bool(has_start and has_end and has_header and has_data)
    return header_valid, schema


def _inspect_geometry_with_ocp(path: Path) -> dict[str, Any]:
    """Inspect a STEP file using OpenCASCADE (OCP) B-Rep APIs."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer

    reader = STEPControl_Reader()
    status = reader.ReadFile(str(path))
    if status != IFSelect_RetDone:
        return {
            "transfer_ok": False,
            "geometry_valid": False,
            "solids": 0,
            "shells": 0,
            "faces": 0,
            "edges": 0,
            "vertices": 0,
            "volume_mm3": 0.0,
            "surface_area_mm2": 0.0,
            "bbox": None,
            "issues": [f"STEPControl_Reader.ReadFile failed with status {status}."],
        }

    roots = reader.TransferRoots()
    if roots <= 0:
        return {
            "transfer_ok": False,
            "geometry_valid": False,
            "solids": 0,
            "shells": 0,
            "faces": 0,
            "edges": 0,
            "vertices": 0,
            "volume_mm3": 0.0,
            "surface_area_mm2": 0.0,
            "bbox": None,
            "issues": ["STEPControl_Reader transferred zero root shapes."],
        }

    shape = reader.OneShape()
    is_valid = bool(BRepCheck_Analyzer(shape).IsValid())

    def _count(shape_type: Any) -> int:
        exp = TopExp_Explorer(shape, shape_type)
        count = 0
        while exp.More():
            count += 1
            exp.Next()
        return count

    solids = _count(TopAbs_SOLID)
    shells = _count(TopAbs_SHELL)
    faces = _count(TopAbs_FACE)
    edges = _count(TopAbs_EDGE)
    vertices = _count(TopAbs_VERTEX)

    vol_props = GProp_GProps()
    if hasattr(BRepGProp, "VolumeProperties_s"):
        BRepGProp.VolumeProperties_s(shape, vol_props)
    else:
        BRepGProp.VolumeProperties(shape, vol_props)
    volume_mm3 = float(vol_props.Mass())

    surf_props = GProp_GProps()
    if hasattr(BRepGProp, "SurfaceProperties_s"):
        BRepGProp.SurfaceProperties_s(shape, surf_props)
    else:
        BRepGProp.SurfaceProperties(shape, surf_props)
    surface_area_mm2 = float(surf_props.Mass())

    box = Bnd_Box()
    if hasattr(BRepBndLib, "Add_s"):
        BRepBndLib.Add_s(shape, box)
    else:
        BRepBndLib.Add(shape, box)

    bbox: dict[str, float] | None = None
    if not box.IsVoid():
        xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
        bbox = {
            "min_x": float(xmin),
            "min_y": float(ymin),
            "min_z": float(zmin),
            "max_x": float(xmax),
            "max_y": float(ymax),
            "max_z": float(zmax),
        }

    issues: list[str] = []
    if not is_valid:
        issues.append("BRepCheck_Analyzer reported invalid topology or geometry.")
    if faces == 0:
        issues.append("STEP shape contains zero faces.")

    return {
        "transfer_ok": True,
        "geometry_valid": is_valid and faces > 0,
        "solids": solids,
        "shells": shells,
        "faces": faces,
        "edges": edges,
        "vertices": vertices,
        "volume_mm3": volume_mm3,
        "surface_area_mm2": surface_area_mm2,
        "bbox": bbox,
        "issues": issues,
    }


def _compute_baseline_diff(
    current: dict[str, Any],
    baseline: dict[str, Any],
) -> dict[str, Any]:
    curr_vol = float(current.get("volume_mm3") or 0.0)
    base_vol = float(baseline.get("volume_mm3") or 0.0)
    vol_delta = curr_vol - base_vol
    vol_pct = abs(vol_delta) / max(abs(base_vol), 1e-9) * 100.0

    curr_area = float(current.get("surface_area_mm2") or 0.0)
    base_area = float(baseline.get("surface_area_mm2") or 0.0)
    area_delta = curr_area - base_area

    curr_bbox = current.get("bbox") or {}
    base_bbox = baseline.get("bbox") or {}
    bbox_deltas: dict[str, float] = {}
    max_shift = 0.0
    for axis in ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z"):
        if axis in curr_bbox and axis in base_bbox:
            delta = float(curr_bbox[axis]) - float(base_bbox[axis])
            bbox_deltas[axis] = delta
            max_shift = max(max_shift, abs(delta))

    return {
        "volume_delta_mm3": vol_delta,
        "volume_delta_pct": round(vol_pct, 4),
        "surface_area_delta_mm2": area_delta,
        "solid_delta": int(current.get("solids") or 0) - int(baseline.get("solids") or 0),
        "face_delta": int(current.get("faces") or 0) - int(baseline.get("faces") or 0),
        "max_bbox_shift_mm": max_shift,
        "bbox_deltas": bbox_deltas,
    }


def check_step_file(
    step_path: str | Path,
    baseline_step_path: str | Path | None = None,
) -> StepCheckResult:
    """Validate a STEP file's ISO-10303-21 header and, when OCP is available, B-Rep geometry."""
    path = Path(step_path)
    if not path.is_file():
        return StepCheckResult(
            ok=False,
            status="file_not_found",
            step_path=str(path),
            kernel_available=False,
            kernel=None,
            header_valid=False,
            schema=None,
            file_size_bytes=None,
            issues=[f"STEP file does not exist: {path}"],
            message=f"STEP file not found: {path}",
            error="step_file_not_found",
        )

    try:
        head_text, tail_text, file_size = _read_step_head_and_tail(path)
    except OSError as exc:
        return StepCheckResult(
            ok=False,
            status="read_error",
            step_path=str(path),
            kernel_available=False,
            kernel=None,
            header_valid=False,
            schema=None,
            file_size_bytes=None,
            issues=[str(exc)],
            message=f"Failed to read STEP file: {exc}",
            error="step_read_error",
        )

    header_valid, schema = _parse_step_header(head_text, tail_text)
    if not header_valid:
        return StepCheckResult(
            ok=False,
            status="invalid_header",
            step_path=str(path),
            kernel_available=False,
            kernel=None,
            header_valid=False,
            schema=schema,
            file_size_bytes=file_size,
            geometry_valid=False,
            issues=["Missing required ISO-10303-21 HEADER/DATA/END markers."],
            message="Invalid ISO-10303-21 STEP header.",
            error="invalid_step_header",
        )

    kernel = _detect_available_kernel()
    if kernel is None:
        return StepCheckResult(
            ok=False,
            status="kernel_unavailable",
            step_path=str(path),
            kernel_available=False,
            kernel=None,
            header_valid=True,
            schema=schema,
            file_size_bytes=file_size,
            geometry_valid=None,
            issues=[
                "B-Rep kernel (OCP / build123d / cadquery) is not installed; geometry check skipped."
            ],
            message=(
                "STEP header is valid, but no B-Rep kernel (OCP / build123d / cadquery) "
                "is installed to validate geometry. Install cadquery-ocp or build123d."
            ),
            error="missing_brep_kernel",
        )

    geo = _inspect_geometry_with_ocp(path)
    issues = list(geo.get("issues") or [])
    transfer_ok = bool(geo.get("transfer_ok"))
    geometry_valid = bool(geo.get("geometry_valid"))

    baseline_diff: dict[str, Any] | None = None
    if baseline_step_path is not None:
        base_path = Path(baseline_step_path)
        if not base_path.is_file():
            issues.append(f"Baseline STEP file not found: {base_path}")
        else:
            base_head, base_tail, _ = _read_step_head_and_tail(base_path)
            base_header_valid, _ = _parse_step_header(base_head, base_tail)
            if not base_header_valid:
                issues.append(f"Baseline STEP file has an invalid header: {base_path}")
            else:
                base_geo = _inspect_geometry_with_ocp(base_path)
                if not base_geo.get("transfer_ok"):
                    issues.append(f"Baseline STEP transfer failed: {base_path}")
                else:
                    baseline_diff = _compute_baseline_diff(geo, base_geo)

    passed = transfer_ok and geometry_valid and not issues
    return StepCheckResult(
        ok=passed,
        status="passed" if passed else "failed",
        step_path=str(path),
        kernel_available=True,
        kernel=kernel,
        header_valid=True,
        schema=schema,
        file_size_bytes=file_size,
        geometry_valid=geometry_valid,
        solids=geo.get("solids"),
        shells=geo.get("shells"),
        faces=geo.get("faces"),
        edges=geo.get("edges"),
        vertices=geo.get("vertices"),
        volume_mm3=geo.get("volume_mm3"),
        surface_area_mm2=geo.get("surface_area_mm2"),
        bbox=geo.get("bbox"),
        issues=issues,
        baseline_diff=baseline_diff,
        message=(
            "STEP header and B-Rep geometry validated."
            if passed
            else "; ".join(issues) or "STEP geometry validation failed."
        ),
        error=None if passed else "step_geometry_invalid",
    )
