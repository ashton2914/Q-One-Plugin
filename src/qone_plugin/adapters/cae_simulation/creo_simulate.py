"""Native PTC Creo Simulate batch runner, study discovery, and strict report verifier.

Preserves strict real-solver guarantees:
- Replays saved ``.mdb`` + ``.mcd`` studies inside an isolated temporary directory
  (never mutates source study files and never reuses stale ``.rpt`` outputs).
- Supports multiple Creo unit systems (``mmKs``, ``mmNs``, ``MKS``, ``IPS``) and
  multiple analysis types (``static``, ``modal``, ``buckling``, ``thermal``).
- Enforces 3D force-equilibrium checks against ``.r01`` reaction files for
  single-load-set static analyses, preserves all ``** Warning:`` blocks (including
  singularity warnings), and never confuses strain energy with principal strain.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from qone_plugin.adapters.mcad_commercial.creo_probe import find_creo_installations

# Maps Creo .rpt "Principal System of Units" label to:
#   (force_to_N, stress_to_MPa, disp_to_mm, energy_to_N_mm)
UNIT_SYSTEM_SCALES: dict[str, tuple[float, float, float, float]] = {
    "millimeter Kilogram Sec (mmKs)": (1e-3, 1e-3, 1.0, 1e-3),
    "mmKs": (1e-3, 1e-3, 1.0, 1e-3),
    "millimeter Newton Second (mmNs)": (1.0, 1.0, 1.0, 1.0),
    "millimeter Newton Sec (mmNs)": (1.0, 1.0, 1.0, 1.0),
    "mmNs": (1.0, 1.0, 1.0, 1.0),
    "Meter Kilogram Sec (MKS)": (1.0, 1e-6, 1e3, 1e3),
    "MKS": (1.0, 1e-6, 1e3, 1e3),
    "Inch Pound Second (IPS)": (4.448221615, 0.006894757293, 25.4, 112.984829),
    "Inch Pound Sec (IPS)": (4.448221615, 0.006894757293, 25.4, 112.984829),
    "IPS": (4.448221615, 0.006894757293, 25.4, 112.984829),
}


def find_creo_simulate_tools() -> dict[str, str | None]:
    """Locate native PTC Creo Simulate batch launchers across installed Creo roots."""
    tools: dict[str, str | None] = {
        "msengine": None,
        "mstruct": None,
        "mtherm": None,
        "pro_mech_command": None,
    }
    for install in find_creo_installations():
        root = Path(install["install_root"]) / "Common Files" / "applications" / "simulate"
        bin_dir = root / "bin"
        exe_path = root / "x86e_win64" / "bin" / "msengine.exe"
        msengine_bat = bin_dir / "msengine.bat"
        if tools["msengine"] is None and msengine_bat.is_file() and exe_path.is_file():
            tools["msengine"] = str(msengine_bat)
        for key, fname in (
            ("mstruct", "mstruct.bat"),
            ("mtherm", "mtherm.bat"),
            ("pro_mech_command", "pro_mech_command.bat"),
        ):
            cand = bin_dir / fname
            if tools[key] is None and cand.is_file():
                tools[key] = str(cand)
    return tools


def find_engine() -> Path | None:
    """Return the path to Creo Simulate ``msengine.bat`` when installed."""
    path = find_creo_simulate_tools().get("msengine")
    return Path(path) if path else None


def _one(pattern: str, text: str) -> str:
    matches = re.findall(pattern, text, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError(f"Expected one match for {pattern}, found {len(matches)}")
    return matches[0]


def _optional_one(pattern: str, text: str) -> str | None:
    matches = re.findall(pattern, text, re.MULTILINE)
    if not matches:
        return None
    return matches[0]


def _number(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"Invalid solver value: {raw}")
    return value


def _resolve_unit_system(text: str) -> tuple[str, tuple[float, float, float, float]]:
    header = _one(r"^\s*Principal System of Units:\s*(.+?)\s*$", text)
    if header in UNIT_SYSTEM_SCALES:
        return header, UNIT_SYSTEM_SCALES[header]
    low = header.lower()
    for key, scales in UNIT_SYSTEM_SCALES.items():
        if key.lower() == low or f"({key.lower()})" in low:
            return header, scales
    raise ValueError(f"Unsupported Creo Simulate unit system: {header!r}")


def _extract_warnings(text: str) -> list[str]:
    return [
        " ".join(block.split())
        for block in re.findall(r"(?ms)^[ \t]*\*\* Warning:.*?(?=\n\s*\n|\Z)", text)
    ]


def _detect_analysis_header(text: str) -> tuple[str, str]:
    for kind, label in (
        ("static", "Static Analysis"),
        ("modal", "Modal Analysis"),
        ("buckling", "Buckling Analysis"),
        ("thermal", "Steady-State Thermal Analysis"),
        ("thermal", "Thermal Analysis"),
    ):
        matches = re.findall(r'^' + re.escape(label) + r'\s+"([^"]+)":', text, re.MULTILINE)
        if len(matches) == 1:
            return kind, matches[0]
        if len(matches) > 1:
            raise ValueError(f"Multiple {label} headers found: {matches}")
    raise ValueError("Unsupported or missing Creo Simulate analysis header in report.")


def parse_simulate_report(path: Path) -> dict[str, Any]:
    """Parse a completed English Creo Simulate ``.rpt`` report into SI-normalized metrics."""
    text = path.read_text(encoding="utf-8", errors="replace")
    unit_system, (f_scale, s_scale, d_scale, e_scale) = _resolve_unit_system(text)
    analysis_type, analysis = _detect_analysis_header(text)
    _one(r'^Analysis "' + re.escape(analysis) + r'" Completed\b', text)
    _one(r"^Run Completed\s*$", text)

    elements = int(_one(r"^\s*Elements:\s*(\d+)\s*$", text))
    warnings = _extract_warnings(text)

    def measure(key: str) -> float:
        return _number(_one(r"^\s*" + key + r"\*?:[ \t]+(\S+)\s*$", text))

    base: dict[str, Any] = {
        "analysis": analysis,
        "analysis_type": analysis_type,
        "unit_system": unit_system,
        "elements": elements,
        "warnings": warnings,
    }

    if analysis_type == "static":
        load_sets = [
            ls.strip()
            for ls in re.findall(r"^\s*Load Set:\s*([^:\s]+)", text, re.MULTILINE)
        ]
        if not load_sets:
            raise ValueError("Expected at least one Load Set in static report.")
        load_set = load_sets[0]
        applied_n = [measure(f"in global {axis} direction") * f_scale for axis in "XYZ"]
        return {
            **base,
            "load_set": load_set,
            "load_sets": load_sets,
            "applied_n": applied_n,
            "metrics": {
                "von_mises_mpa": measure("max_stress_vm") * s_scale,
                "max_principal_mpa": measure("max_stress_prin") * s_scale,
                "max_displacement_mm": measure("max_disp_mag") * d_scale,
                "strain_energy_n_mm": measure("strain_energy") * e_scale,
            },
        }

    if analysis_type == "modal":
        modes: list[dict[str, Any]] = []
        for m_idx, freq_raw in re.findall(
            r"^\s*Mode\s+(\d+)\s*[:\t ]+([0-9.eE+\-]+)\s*(?:Hz|hz)?\s*$",
            text,
            re.MULTILINE,
        ):
            modes.append({"mode": int(m_idx), "frequency_hz": _number(freq_raw)})
        return {
            **base,
            "modes": modes,
            "metrics": {
                "mode_count": len(modes),
                "first_frequency_hz": modes[0]["frequency_hz"] if modes else None,
            },
        }

    if analysis_type == "buckling":
        factors: list[dict[str, Any]] = []
        for m_idx, blf_raw in re.findall(
            r"^\s*(?:Mode|BLF)\s+(\d+)\s*[:\t ]+([0-9.eE+\-]+)\s*$",
            text,
            re.MULTILINE,
        ):
            factors.append({"mode": int(m_idx), "load_factor": _number(blf_raw)})
        return {
            **base,
            "buckling_modes": factors,
            "metrics": {
                "mode_count": len(factors),
                "min_buckling_load_factor": factors[0]["load_factor"] if factors else None,
            },
        }

    # thermal
    min_t = _optional_one(r"^\s*min_temp\*?:[ \t]+(\S+)\s*$", text)
    max_t = _optional_one(r"^\s*max_temp\*?:[ \t]+(\S+)\s*$", text)
    max_flux = _optional_one(r"^\s*max_flux_mag\*?:[ \t]+(\S+)\s*$", text)
    return {
        **base,
        "metrics": {
            "min_temp": _number(min_t) if min_t is not None else None,
            "max_temp": _number(max_t) if max_t is not None else None,
            "max_heat_flux": _number(max_flux) if max_flux is not None else None,
        },
    }


def _verify_run_outputs(
    folder: Path,
    source: Path,
    *,
    strict_baseline: bool = False,
) -> dict[str, Any]:
    name = source.stem
    report = folder / f"{name}.rpt"
    result = parse_simulate_report(report)

    reaction: list[float] | None = None
    residual: float | None = None
    balanced: bool | None = None

    if result["analysis_type"] == "static":
        fields = folder / name
        for ext in ("s01", "d01"):
            fpath = fields / f"{name}.{ext}"
            if not fpath.is_file() or not fpath.stat().st_size:
                raise ValueError(f"Empty or missing {ext} field")
        if len(result.get("load_sets", [])) == 1:
            _, (f_scale, _, _, _) = _resolve_unit_system(
                report.read_text(encoding="utf-8", errors="replace")
            )
            reactions_text = (fields / f"{name}.r01").read_text(encoding="utf-8")
            if _one(r"^reactions\s+1\s+1\s+(\S+)", reactions_text) != result["load_set"]:
                raise ValueError("Reaction load set differs from report")
            reaction = [
                _number(x) * f_scale
                for x in _one(r"^resultant[ \t]+(.+)$", reactions_text).split()
            ]
            residual = math.hypot(
                *(a + b for a, b in zip(result["applied_n"], reaction, strict=True))
            )
            balanced = residual <= max(1e-6, math.hypot(*result["applied_n"]) * 1e-5)

    baseline = source.with_suffix(".rpt")
    match: bool | None = None
    if baseline.is_file():
        previous = parse_simulate_report(baseline)
        compare_keys = ("analysis", "analysis_type", "elements", "metrics")
        match = all(previous.get(k) == result.get(k) for k in compare_keys)
        if result["analysis_type"] == "static":
            match = match and (
                previous.get("load_set") == result.get("load_set")
                and previous.get("applied_n") == result.get("applied_n")
            )
        result["baseline_metrics"] = previous["metrics"]

    equilibrium_ok = True if balanced is None else balanced
    baseline_ok = True if (not strict_baseline or match is not False) else False
    ok = equilibrium_ok and baseline_ok

    return {
        **result,
        "ok": ok,
        "status": "completed" if ok else "verification_failed",
        "report": str(report),
        "reaction_n": reaction,
        "force_residual_n": residual,
        "force_balanced": balanced,
        "baseline_match": match,
        "max_principal_strain": None,
        "strain_status": "Not extracted from native contour; strain energy is not strain.",
    }


def discover_studies(
    search_dir: str | Path,
    *,
    max_depth: int = 3,
    max_results: int = 50,
) -> list[dict[str, Any]]:
    """Non-destructively discover saved Creo Simulate ``.mdb`` + ``.mcd`` studies."""
    base = Path(search_dir).expanduser().resolve()
    if not base.is_dir():
        return []
    studies: list[dict[str, Any]] = []
    base_parts = len(base.parts)
    for mdb in sorted(base.rglob("*.mdb")):
        if len(mdb.parts) - base_parts > max_depth:
            continue
        mcd = mdb.with_suffix(".mcd")
        if not (mcd.is_file() and mcd.stat().st_size > 0):
            continue
        rpt = mdb.with_suffix(".rpt")
        summary: dict[str, Any] = {
            "study_name": mdb.stem,
            "mdb_path": str(mdb),
            "mcd_path": str(mcd),
            "has_report": rpt.is_file(),
            "report_path": str(rpt) if rpt.is_file() else None,
        }
        if rpt.is_file():
            try:
                parsed = parse_simulate_report(rpt)
                summary["analysis_type"] = parsed["analysis_type"]
                summary["unit_system"] = parsed["unit_system"]
                summary["completed"] = True
            except Exception as exc:
                summary["completed"] = False
                summary["report_error"] = str(exc)
        studies.append(summary)
        if len(studies) >= max_results:
            break
    return studies


def run_creo_simulate(
    input_path: str | None,
    *,
    study_type: str = "auto",
    timeout_s: float = 300.0,
    solram_mb: int = 512,
    strict_baseline: bool = False,
    work_dir: str | None = None,
) -> dict[str, Any]:
    """Replay a saved Creo Simulate study (``.mdb`` + ``.mcd``) in an isolated temp folder."""
    failure: dict[str, Any] = {"ok": False}
    stage = "invalid_input"
    try:
        source = Path(input_path or "").resolve(strict=True)
        if not re.fullmatch(r"[A-Za-z0-9_]+\.mdb", source.name, re.ASCII | re.I):
            raise ValueError(
                "Expected a saved Creo study named <letters_digits_underscores>.mdb"
            )
        inputs = [source, source.with_suffix(".mcd")]
        if not all(p.is_file() and p.stat().st_size for p in inputs):
            raise ValueError("Both nonempty .mdb and .mcd study files are required")

        engine = find_engine()
        if engine is None:
            return {
                **failure,
                "status": "not_configured",
                "message": "Creo Simulate engine (msengine.bat) not found.",
            }

        stage = "solver_failed"
        temp_parent = Path(work_dir).resolve() if work_dir else Path(tempfile.gettempdir())
        temp_parent.mkdir(parents=True, exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix="creo_sim_", dir=temp_parent))
        failure["run_dir"] = str(root)
        folder = root / source.stem
        folder.mkdir()
        for path in inputs:
            shutil.copyfile(path, folder / path.name)

        command = [
            str(engine),
            source.stem,
            "-i",
            ".",
            "-w",
            ".",
            "-solram",
            str(max(128, int(solram_mb))),
            "-sturm",
            "default",
            "-nl_ldc",
            "-num_threads",
            "ALL",
            "-results_io_cache_size",
            "1024",
        ]
        run = subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=max(1.0, float(timeout_s)),
        )
        diagnostic = (run.stderr + run.stdout).strip()[-1500:]
        if run.returncode:
            raise ValueError(f"msengine exit {run.returncode}: {diagnostic}")

        stage = "invalid_results"
        if diagnostic:
            failure["solver_output"] = diagnostic
        verified = _verify_run_outputs(folder, source, strict_baseline=strict_baseline)
        if study_type and study_type.lower() != "auto":
            if verified.get("analysis_type") != study_type.lower():
                verified["study_type_requested"] = study_type.lower()
        return {"run_dir": str(root), **verified}
    except subprocess.TimeoutExpired as exc:
        return {**failure, "status": "timeout", "message": str(exc)}
    except (ValueError, OSError) as exc:
        return {**failure, "status": stage, "message": str(exc)}


def replay(input_path: str | None) -> dict[str, Any]:
    """Compatibility wrapper matching the strict single-baseline replay mode."""
    return run_creo_simulate(input_path, strict_baseline=True)


__all__ = [
    "UNIT_SYSTEM_SCALES",
    "discover_studies",
    "find_creo_simulate_tools",
    "find_engine",
    "parse_simulate_report",
    "replay",
    "run_creo_simulate",
]
