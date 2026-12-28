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

_INTERFERENCE_VOL_TOL_MM3 = 1e-3
_BBOX_OVERLAP_TOL_MM = 1e-4
_ZERO_VOLUME_TOL_MM3 = 1e-4
_MIN_EFFECTIVE_THICKNESS_MM = 0.4
_MAX_ASPECT_RATIO = 100.0


class _MissingKernelError(ImportError):
    """Internal sentinel raised when OCP imports fail despite package detection."""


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
    interference: dict[str, Any] | None = None
    dfm: dict[str, Any] | None = None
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
            "interference": dict(self.interference) if self.interference is not None else None,
            "dfm": dict(self.dfm) if self.dfm is not None else None,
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


def _evaluate_dfm_heuristics(
    *,
    solids: int,
    shells: int,
    faces: int,
    volume_mm3: float,
    surface_area_mm2: float,
    bbox: dict[str, float] | None,
) -> dict[str, Any]:
    """Evaluate process-neutral DFM geometry heuristics from B-Rep summary metrics."""
    findings: list[dict[str, Any]] = []

    if solids == 0 and shells > 0:
        findings.append(
            {
                "code": "open_shell_no_solid",
                "severity": "error",
                "message": "Shape contains open shell(s) with zero closed solids.",
                "metric": {"solids": solids, "shells": shells},
            }
        )

    if solids > 0 and volume_mm3 <= _ZERO_VOLUME_TOL_MM3:
        findings.append(
            {
                "code": "degenerate_zero_volume",
                "severity": "error",
                "message": f"Solid volume ({volume_mm3:.6g} mm^3) is zero or near-zero.",
                "metric": {"volume_mm3": volume_mm3},
            }
        )

    effective_thickness_mm: float | None = None
    if solids > 0 and surface_area_mm2 > 0.0 and volume_mm3 > 0.0:
        effective_thickness_mm = round(2.0 * volume_mm3 / surface_area_mm2, 4)
        if effective_thickness_mm < _MIN_EFFECTIVE_THICKNESS_MM:
            findings.append(
                {
                    "code": "thin_wall_risk",
                    "severity": "warning",
                    "message": (
                        f"Effective wall thickness ({effective_thickness_mm:.3f} mm) "
                        f"is below {_MIN_EFFECTIVE_THICKNESS_MM} mm."
                    ),
                    "metric": {"effective_thickness_mm": effective_thickness_mm},
                }
            )

    bbox_dimensions_mm: dict[str, float] | None = None
    aspect_ratio: float | None = None
    if bbox is not None:
        dx = max(0.0, float(bbox["max_x"]) - float(bbox["min_x"]))
        dy = max(0.0, float(bbox["max_y"]) - float(bbox["min_y"]))
        dz = max(0.0, float(bbox["max_z"]) - float(bbox["min_z"]))
        bbox_dimensions_mm = {"dx": round(dx, 4), "dy": round(dy, 4), "dz": round(dz, 4)}
        dims = sorted((dx, dy, dz))
        if solids > 0 and dims[0] <= _BBOX_OVERLAP_TOL_MM:
            findings.append(
                {
                    "code": "degenerate_bbox_dimension",
                    "severity": "error",
                    "message": f"Bounding box minimum span ({dims[0]:.6g} mm) is near-zero.",
                    "metric": bbox_dimensions_mm,
                }
            )
        elif dims[0] > 0.0:
            aspect_ratio = round(dims[2] / dims[0], 2)
            if aspect_ratio > _MAX_ASPECT_RATIO:
                findings.append(
                    {
                        "code": "extreme_aspect_ratio",
                        "severity": "warning",
                        "message": (
                            f"Bounding box aspect ratio ({aspect_ratio}:1) exceeds {_MAX_ASPECT_RATIO}:1."
                        ),
                        "metric": {"aspect_ratio": aspect_ratio, **bbox_dimensions_mm},
                    }
                )

    if faces == 0:
        findings.append(
            {
                "code": "empty_topology",
                "severity": "error",
                "message": "Shape contains zero faces.",
                "metric": {"faces": faces},
            }
        )

    return {
        "checked": True,
        "finding_count": len(findings),
        "error_count": sum(1 for item in findings if item["severity"] == "error"),
        "warning_count": sum(1 for item in findings if item["severity"] == "warning"),
        "effective_thickness_mm": effective_thickness_mm,
        "bbox_dimensions_mm": bbox_dimensions_mm,
        "aspect_ratio": aspect_ratio,
        "findings": findings,
    }


def _bboxes_overlap(a: tuple[float, ...], b: tuple[float, ...], tol: float = _BBOX_OVERLAP_TOL_MM) -> bool:
    """Return True if two (min_x..max_z) bounding boxes overlap beyond tolerance."""
    return (
        min(a[3], b[3]) - max(a[0], b[0]) > tol
        and min(a[4], b[4]) - max(a[1], b[1]) > tol
        and min(a[5], b[5]) - max(a[2], b[2]) > tol
    )


def _inspect_geometry_with_ocp(path: Path) -> dict[str, Any]:
    """Inspect a STEP file using OpenCASCADE (OCP) B-Rep, clash, and DFM APIs."""
    try:
        from OCP.Bnd import Bnd_Box
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
        from OCP.BRepBndLib import BRepBndLib
        from OCP.BRepCheck import BRepCheck_Analyzer
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID, TopAbs_VERTEX
        from OCP.TopExp import TopExp_Explorer
    except ImportError as exc:
        raise _MissingKernelError(f"OCP bindings unavailable: {exc}") from exc

    def _shape_volume(shp: Any) -> float:
        props = GProp_GProps()
        if hasattr(BRepGProp, "VolumeProperties_s"):
            BRepGProp.VolumeProperties_s(shp, props)
        else:
            BRepGProp.VolumeProperties(shp, props)
        return float(props.Mass())

    def _shape_area(shp: Any) -> float:
        props = GProp_GProps()
        if hasattr(BRepGProp, "SurfaceProperties_s"):
            BRepGProp.SurfaceProperties_s(shp, props)
        else:
            BRepGProp.SurfaceProperties(shp, props)
        return float(props.Mass())

    def _shape_bbox_tuple(shp: Any) -> tuple[float, float, float, float, float, float] | None:
        bnd = Bnd_Box()
        if hasattr(BRepBndLib, "Add_s"):
            BRepBndLib.Add_s(shp, bnd)
        else:
            BRepBndLib.Add(shp, bnd)
        if bnd.IsVoid():
            return None
        xmin, ymin, zmin, xmax, ymax, zmax = bnd.Get()
        return (float(xmin), float(ymin), float(zmin), float(xmax), float(ymax), float(zmax))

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
            "interference": {"checked": False, "solid_count": 0, "pair_checks": 0, "clash_count": 0, "clashes": [], "has_interference": False},
            "dfm": {"checked": False, "finding_count": 0, "error_count": 0, "warning_count": 0, "findings": []},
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
            "interference": {"checked": False, "solid_count": 0, "pair_checks": 0, "clash_count": 0, "clashes": [], "has_interference": False},
            "dfm": {"checked": False, "finding_count": 0, "error_count": 0, "warning_count": 0, "findings": []},
            "issues": ["STEPControl_Reader transferred zero root shapes."],
        }

    shape = reader.OneShape()
    is_valid = bool(BRepCheck_Analyzer(shape).IsValid())

    def _collect(shape_type: Any) -> list[Any]:
        exp = TopExp_Explorer(shape, shape_type)
        items: list[Any] = []
        while exp.More():
            items.append(exp.Current())
            exp.Next()
        return items

    solid_shapes = _collect(TopAbs_SOLID)
    solids = len(solid_shapes)
    shells = len(_collect(TopAbs_SHELL))
    faces = len(_collect(TopAbs_FACE))
    edges = len(_collect(TopAbs_EDGE))
    vertices = len(_collect(TopAbs_VERTEX))

    volume_mm3 = _shape_volume(shape)
    surface_area_mm2 = _shape_area(shape)
    bbox_vals = _shape_bbox_tuple(shape)
    bbox: dict[str, float] | None = None
    if bbox_vals is not None:
        bbox = {
            "min_x": bbox_vals[0],
            "min_y": bbox_vals[1],
            "min_z": bbox_vals[2],
            "max_x": bbox_vals[3],
            "max_y": bbox_vals[4],
            "max_z": bbox_vals[5],
        }

    # Multi-solid interference / clash detection
    clashes: list[dict[str, Any]] = []
    pair_checks = 0
    if solids > 1:
        solid_bboxes = [_shape_bbox_tuple(s) for s in solid_shapes]
        for i in range(solids):
            box_i = solid_bboxes[i]
            if box_i is None:
                continue
            for j in range(i + 1, solids):
                box_j = solid_bboxes[j]
                if box_j is None or not _bboxes_overlap(box_i, box_j):
                    continue
                pair_checks += 1
                common = BRepAlgoAPI_Common(solid_shapes[i], solid_shapes[j])
                common.Build()
                if common.IsDone():
                    overlap_vol = _shape_volume(common.Shape())
                    if overlap_vol > _INTERFERENCE_VOL_TOL_MM3:
                        clashes.append(
                            {
                                "solid_a_index": i,
                                "solid_b_index": j,
                                "overlap_volume_mm3": round(overlap_vol, 6),
                            }
                        )

    interference: dict[str, Any] = {
        "checked": solids > 1,
        "solid_count": solids,
        "pair_checks": pair_checks,
        "clash_count": len(clashes),
        "clashes": clashes,
        "has_interference": bool(clashes),
    }

    dfm = _evaluate_dfm_heuristics(
        solids=solids,
        shells=shells,
        faces=faces,
        volume_mm3=volume_mm3,
        surface_area_mm2=surface_area_mm2,
        bbox=bbox,
    )

    issues: list[str] = []
    if not is_valid:
        issues.append("BRepCheck_Analyzer reported invalid topology or geometry.")
    if clashes:
        issues.append(f"Detected {len(clashes)} solid-to-solid interference clash(es).")
    for finding in dfm["findings"]:
        if finding["severity"] == "error":
            issues.append(finding["message"])

    return {
        "transfer_ok": True,
        "geometry_valid": is_valid and faces > 0 and not clashes and dfm["error_count"] == 0,
        "solids": solids,
        "shells": shells,
        "faces": faces,
        "edges": edges,
        "vertices": vertices,
        "volume_mm3": volume_mm3,
        "surface_area_mm2": surface_area_mm2,
        "bbox": bbox,
        "interference": interference,
        "dfm": dfm,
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


def _normalize_geo_diagnostics(geo: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Ensure interference, dfm, and derived issues are populated even for mocked inspectors."""
    solids = int(geo.get("solids") or 0)
    shells = int(geo.get("shells") or 0)
    faces = int(geo.get("faces") or 0)
    volume_mm3 = float(geo.get("volume_mm3") or 0.0)
    surface_area_mm2 = float(geo.get("surface_area_mm2") or 0.0)
    bbox = geo.get("bbox")

    interference = geo.get("interference")
    if interference is None:
        interference = {
            "checked": False,
            "solid_count": solids,
            "pair_checks": 0,
            "clash_count": 0,
            "clashes": [],
            "has_interference": False,
        }

    dfm = geo.get("dfm")
    if dfm is None:
        dfm = _evaluate_dfm_heuristics(
            solids=solids,
            shells=shells,
            faces=faces,
            volume_mm3=volume_mm3,
            surface_area_mm2=surface_area_mm2,
            bbox=bbox,
        )

    issues = list(geo.get("issues") or [])
    if interference.get("has_interference"):
        clash_msg = f"Detected {interference.get('clash_count', len(interference.get('clashes', [])))} solid-to-solid interference clash(es)."
        if clash_msg not in issues and not any("interference" in item.lower() for item in issues):
            issues.append(clash_msg)

    for finding in dfm.get("findings") or []:
        if finding.get("severity") == "error" and finding.get("message") not in issues:
            issues.append(str(finding["message"]))

    return interference, dfm, issues


def _kernel_unavailable_result(
    *,
    path: Path,
    schema: str | None,
    file_size: int,
    detail: str | None = None,
) -> StepCheckResult:
    suffix = f" ({detail})" if detail else ""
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
            f"B-Rep kernel (OCP / build123d / cadquery) is not installed; geometry check skipped{suffix}."
        ],
        message=(
            "STEP header is valid, but no B-Rep kernel (OCP / build123d / cadquery) "
            "is installed to validate geometry. Install cadquery-ocp or build123d."
        ),
        error="missing_brep_kernel",
    )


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
        return _kernel_unavailable_result(path=path, schema=schema, file_size=file_size)

    try:
        geo = _inspect_geometry_with_ocp(path)
    except ImportError as exc:
        return _kernel_unavailable_result(
            path=path,
            schema=schema,
            file_size=file_size,
            detail=str(exc),
        )
    except Exception as exc:
        return StepCheckResult(
            ok=False,
            status="failed",
            step_path=str(path),
            kernel_available=True,
            kernel=kernel,
            header_valid=True,
            schema=schema,
            file_size_bytes=file_size,
            geometry_valid=False,
            issues=[f"OpenCASCADE inspection failed: {exc}"],
            message=f"STEP geometry inspection failed: {exc}",
            error="step_inspection_error",
        )

    transfer_ok = bool(geo.get("transfer_ok"))
    interference, dfm, issues = _normalize_geo_diagnostics(geo)
    geometry_valid = (
        bool(geo.get("geometry_valid"))
        and not bool(interference.get("has_interference"))
        and int(dfm.get("error_count") or 0) == 0
    )

    baseline_diff: dict[str, Any] | None = None
    if baseline_step_path is not None:
        base_path = Path(baseline_step_path)
        if not base_path.is_file():
            issues.append(f"Baseline STEP file not found: {base_path}")
        else:
            try:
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
            except Exception as exc:
                issues.append(f"Baseline STEP inspection failed: {exc}")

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
        interference=interference,
        dfm=dfm,
        issues=issues,
        baseline_diff=baseline_diff,
        message=(
            "STEP header and B-Rep geometry validated."
            if passed
            else "; ".join(issues) or "STEP geometry validation failed."
        ),
        error=None if passed else "step_geometry_invalid",
    )
