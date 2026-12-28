"""Parametric ISO/DIN COTS fastener and bearing generator."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
from pathlib import Path
from typing import Any

from qone_plugin.core.step_checker import check_step_file

# Standard metric coarse-pitch ISO fastener dimensions (mm)
_METRIC_FASTENERS: dict[str, dict[str, float]] = {
    "M3": {"thread_diameter": 3.0, "pitch": 0.5, "hex_wrench": 5.5, "hex_head_h": 2.0, "shcs_head_d": 5.5, "shcs_head_h": 3.0, "shcs_hex": 2.5, "nut_h": 2.4},
    "M4": {"thread_diameter": 4.0, "pitch": 0.7, "hex_wrench": 7.0, "hex_head_h": 2.8, "shcs_head_d": 7.0, "shcs_head_h": 4.0, "shcs_hex": 3.0, "nut_h": 3.2},
    "M5": {"thread_diameter": 5.0, "pitch": 0.8, "hex_wrench": 8.0, "hex_head_h": 3.5, "shcs_head_d": 8.5, "shcs_head_h": 5.0, "shcs_hex": 4.0, "nut_h": 4.7},
    "M6": {"thread_diameter": 6.0, "pitch": 1.0, "hex_wrench": 10.0, "hex_head_h": 4.0, "shcs_head_d": 10.0, "shcs_head_h": 6.0, "shcs_hex": 5.0, "nut_h": 5.2},
    "M8": {"thread_diameter": 8.0, "pitch": 1.25, "hex_wrench": 13.0, "hex_head_h": 5.3, "shcs_head_d": 13.0, "shcs_head_h": 8.0, "shcs_hex": 6.0, "nut_h": 6.8},
    "M10": {"thread_diameter": 10.0, "pitch": 1.5, "hex_wrench": 16.0, "hex_head_h": 6.4, "shcs_head_d": 16.0, "shcs_head_h": 10.0, "shcs_hex": 8.0, "nut_h": 8.4},
    "M12": {"thread_diameter": 12.0, "pitch": 1.75, "hex_wrench": 18.0, "hex_head_h": 7.5, "shcs_head_d": 18.0, "shcs_head_h": 12.0, "shcs_hex": 10.0, "nut_h": 10.8},
    "M16": {"thread_diameter": 16.0, "pitch": 2.0, "hex_wrench": 24.0, "hex_head_h": 10.0, "shcs_head_d": 24.0, "shcs_head_h": 16.0, "shcs_hex": 14.0, "nut_h": 14.8},
}

# Standard deep groove ball bearings (DIN 625 / ISO 15) dimensions (mm)
_BALL_BEARINGS: dict[str, dict[str, float]] = {
    "608": {"bore_d": 8.0, "outer_d": 22.0, "width": 7.0},
    "6000": {"bore_d": 10.0, "outer_d": 26.0, "width": 8.0},
    "6001": {"bore_d": 12.0, "outer_d": 28.0, "width": 8.0},
    "6002": {"bore_d": 15.0, "outer_d": 32.0, "width": 9.0},
    "6200": {"bore_d": 10.0, "outer_d": 30.0, "width": 9.0},
    "6201": {"bore_d": 12.0, "outer_d": 32.0, "width": 10.0},
    "6202": {"bore_d": 15.0, "outer_d": 35.0, "width": 11.0},
    "6203": {"bore_d": 17.0, "outer_d": 40.0, "width": 12.0},
    "6204": {"bore_d": 20.0, "outer_d": 47.0, "width": 14.0},
}

_DEFAULT_STANDARDS: dict[str, str] = {
    "hex_bolt": "ISO 4017",
    "socket_cap_screw": "ISO 4762",
    "hex_nut": "ISO 4032",
    "ball_bearing": "DIN 625",
}


def _has_brep_kernel() -> bool:
    return any(importlib.util.find_spec(pkg) is not None for pkg in ("build123d", "OCP"))


def _export_fastener_step_with_kernel(spec: dict[str, Any], out_path: Path) -> bool:
    """Generate a parametric 3D solid STEP file using build123d when available."""
    if importlib.util.find_spec("build123d") is None:
        return False

    from build123d import Align, BuildPart, Cylinder, Mode, RegularPolygon, export_step, extrude  # type: ignore[import-not-found]

    dims = spec["dimensions_mm"]
    part_type = spec["part_type"]
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with BuildPart() as part:
        if part_type == "hex_bolt":
            radius = dims["wrench_size"] / (2.0 * 0.8660254037844386)
            RegularPolygon(radius=radius, side_count=6)
            extrude(amount=dims["head_height"])
            Cylinder(
                radius=dims["thread_diameter"] / 2.0,
                height=dims["length"],
                align=(Align.CENTER, Align.CENTER, Align.MAX),
            )
        elif part_type == "socket_cap_screw":
            Cylinder(
                radius=dims["head_diameter"] / 2.0,
                height=dims["head_height"],
                align=(Align.CENTER, Align.CENTER, Align.MIN),
            )
            Cylinder(
                radius=dims["thread_diameter"] / 2.0,
                height=dims["length"],
                align=(Align.CENTER, Align.CENTER, Align.MAX),
            )
        elif part_type == "hex_nut":
            radius = dims["wrench_size"] / (2.0 * 0.8660254037844386)
            RegularPolygon(radius=radius, side_count=6)
            extrude(amount=dims["nut_height"])
            Cylinder(
                radius=dims["thread_diameter"] / 2.0,
                height=dims["nut_height"] * 2.0 + 2.0,
                mode=Mode.SUBTRACT,
            )
        elif part_type == "ball_bearing":
            Cylinder(radius=dims["outer_d"] / 2.0, height=dims["width"])
            Cylinder(
                radius=dims["bore_d"] / 2.0,
                height=dims["width"] + 2.0,
                mode=Mode.SUBTRACT,
            )

    export_step(part.part, str(out_path))
    return out_path.is_file()


def _format_length(length_mm: float) -> str:
    return str(int(length_mm)) if float(length_mm).is_integer() else f"{length_mm:g}"


def _resolve_library_dir(library_dir: str | Path | None) -> Path | None:
    if library_dir is not None:
        raw = str(library_dir).strip()
        return Path(raw).resolve() if raw else None
    env_dir = os.environ.get("QONE_COTS_LIBRARY_DIR", "").strip()
    return Path(env_dir).resolve() if env_dir else None


def _search_local_step_library(
    lib_dir: Path,
    *,
    query: str | None,
    part_type: str,
    standard: str | None,
    size: str,
    length_mm: float | None,
) -> Path | None:
    """Scan a local COTS library directory for matching .step/.stp files."""
    if not lib_dir.is_dir():
        return None

    candidates = sorted(
        p
        for p in lib_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in (".step", ".stp")
    )
    if not candidates:
        return None

    if query and query.strip():
        tokens = [t for t in re.split(r"[\s_\-/]+", query.strip().lower()) if t]
    else:
        tokens = [t for t in re.split(r"[\s_\-/]+", part_type.strip().lower()) if t]
        if size.strip():
            tokens.append(size.strip().lower())
        if standard and standard.strip():
            tokens.extend(t for t in re.split(r"[\s_\-/]+", standard.strip().lower()) if t)
        if length_mm is not None:
            tokens.append(_format_length(length_mm).lower())

    best_match: tuple[int, Path] | None = None
    for cand in candidates:
        stem_lower = cand.stem.lower()
        name_lower = cand.name.lower()
        if query and query.strip() and query.strip().lower() in name_lower:
            return cand
        hits = sum(1 for tok in tokens if tok in stem_lower)
        if hits > 0 and (best_match is None or hits > best_match[0]):
            best_match = (hits, cand)

    if best_match is not None and (
        not (query and query.strip()) or best_match[0] == len(tokens) or best_match[0] > 0
    ):
        # Require all query tokens when explicit query is given; otherwise require at least part_type or size
        if query and query.strip():
            if best_match[0] == len(tokens):
                return best_match[1]
            return None
        return best_match[1]
    return None


def cots_generate_or_fetch(
    part_type: str = "hex_bolt",
    standard: str | None = None,
    size: str = "M6",
    length_mm: float | None = None,
    output_step_path: str | None = None,
    require_step: bool = False,
    library_dir: str | Path | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    """Resolve standardized COTS dimensions, search local STEP library, or export STEP."""
    resolved_lib = _resolve_library_dir(library_dir)
    if resolved_lib is not None:
        matched_step = _search_local_step_library(
            resolved_lib,
            query=query,
            part_type=part_type,
            standard=standard,
            size=size,
            length_mm=length_mm,
        )
        if matched_step is not None:
            final_step_path = matched_step
            if output_step_path is not None:
                dest = Path(output_step_path).resolve()
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest != matched_step.resolve():
                    shutil.copy2(matched_step, dest)
                final_step_path = dest

            step_check = check_step_file(final_step_path).to_dict()
            return {
                "ok": True,
                "source": "local_library",
                "part_type": part_type.strip().lower(),
                "standard": standard,
                "size": size.strip().upper(),
                "query": query,
                "designation": query or matched_step.stem,
                "library_dir": str(resolved_lib),
                "library_step_path": str(matched_step),
                "step_path": str(final_step_path),
                "step_generated": True,
                "step_check": step_check,
                "kernel_available": _has_brep_kernel(),
            }

    norm_type = part_type.strip().lower()
    if norm_type not in _DEFAULT_STANDARDS:
        return {
            "ok": False,
            "error": "cots_part_not_found" if resolved_lib is not None else "unsupported_cots_part_type",
            "part_type": part_type,
            "query": query,
            "library_dir": str(resolved_lib) if resolved_lib is not None else None,
            "supported_part_types": sorted(_DEFAULT_STANDARDS.keys()),
            "message": f"Unsupported or unfound COTS part_type {part_type!r}.",
        }

    resolved_standard = standard or _DEFAULT_STANDARDS[norm_type]
    norm_size = size.strip().upper()

    if norm_type == "ball_bearing":
        bearing = _BALL_BEARINGS.get(norm_size)
        if bearing is None:
            return {
                "ok": False,
                "error": "unsupported_cots_size",
                "part_type": norm_type,
                "size": size,
                "supported_sizes": sorted(_BALL_BEARINGS.keys()),
                "message": f"Unsupported bearing size {size!r}.",
            }
        dimensions_mm = dict(bearing)
        designation = f"{resolved_standard} - {norm_size}"
    else:
        fastener = _METRIC_FASTENERS.get(norm_size)
        if fastener is None:
            return {
                "ok": False,
                "error": "unsupported_cots_size",
                "part_type": norm_type,
                "size": size,
                "supported_sizes": sorted(_METRIC_FASTENERS.keys()),
                "message": f"Unsupported metric fastener size {size!r}.",
            }
        if length_mm is not None and float(length_mm) <= 0.0:
            return {
                "ok": False,
                "error": "invalid_cots_length",
                "part_type": norm_type,
                "size": norm_size,
                "length_mm": length_mm,
                "message": f"Fastener length_mm must be > 0 (got {length_mm!r}).",
            }
        resolved_length = float(length_mm) if length_mm is not None else 20.0
        if norm_type == "hex_bolt":
            dimensions_mm = {
                "thread_diameter": fastener["thread_diameter"],
                "pitch": fastener["pitch"],
                "wrench_size": fastener["hex_wrench"],
                "head_height": fastener["hex_head_h"],
                "length": resolved_length,
            }
            designation = f"{resolved_standard} - {norm_size} x {_format_length(resolved_length)}"
        elif norm_type == "socket_cap_screw":
            dimensions_mm = {
                "thread_diameter": fastener["thread_diameter"],
                "pitch": fastener["pitch"],
                "head_diameter": fastener["shcs_head_d"],
                "head_height": fastener["shcs_head_h"],
                "hex_key_size": fastener["shcs_hex"],
                "length": resolved_length,
            }
            designation = f"{resolved_standard} - {norm_size} x {_format_length(resolved_length)}"
        else:  # hex_nut
            dimensions_mm = {
                "thread_diameter": fastener["thread_diameter"],
                "pitch": fastener["pitch"],
                "wrench_size": fastener["hex_wrench"],
                "nut_height": fastener["nut_h"],
            }
            designation = f"{resolved_standard} - {norm_size}"

    spec: dict[str, Any] = {
        "ok": True,
        "part_type": norm_type,
        "standard": resolved_standard,
        "size": norm_size,
        "designation": designation,
        "dimensions_mm": dimensions_mm,
        "step_generated": False,
        "step_path": None,
        "kernel_available": _has_brep_kernel(),
    }

    if output_step_path is not None:
        out_path = Path(output_step_path)
        if not _has_brep_kernel():
            spec["message"] = (
                "COTS specification resolved, but no B-Rep kernel (build123d/OCP) is installed "
                "to export STEP geometry."
            )
            if require_step:
                spec["ok"] = False
                spec["error"] = "missing_brep_kernel"
            return spec

        generated = _export_fastener_step_with_kernel(spec, out_path)
        spec["step_generated"] = bool(generated)
        spec["step_path"] = str(out_path) if generated else None
        if not generated and require_step:
            spec["ok"] = False
            spec["error"] = "step_export_failed"
            spec["message"] = "COTS STEP export failed."

    return spec
