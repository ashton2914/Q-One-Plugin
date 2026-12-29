"""Unit tests for the upgraded native PTC Creo Simulate adapter and live material/macro routing."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from qone_plugin.adapters.cae_simulation import creo_simulate
from qone_plugin.adapters.mcad_commercial.creo_runner import SUPPORTED_CREO_ACTIONS
from qone_plugin.server import create_server

REPORT_MMKS = """Principal System of Units: millimeter Kilogram Sec (mmKs)
Static Analysis "Bend":
Elements: 114
Load Set: Set1: SHAFT
in global X direction: 0
in global Y direction: 0
in global Z direction: -1e5
max_disp_mag: 0.004
max_stress_vm*: 10813
max_stress_prin*: 13995
strain_energy: 175
** Warning: results singularities

Analysis "Bend" Completed (12:00:00)
Run Completed
"""

REPORT_MMNS = """Principal System of Units: millimeter Newton Second (mmNs)
Static Analysis "Bracket":
Elements: 240
Load Set: Force1: TOP
in global X direction: 0
in global Y direction: -500
in global Z direction: 0
max_disp_mag: 0.12
max_stress_vm*: 42.5
max_stress_prin*: 51.0
strain_energy: 12.4

Analysis "Bracket" Completed (12:01:00)
Run Completed
"""

REPORT_IPS = """Principal System of Units: Inch Pound Second (IPS)
Static Analysis "Clip":
Elements: 80
Load Set: Pull1: EDGE
in global X direction: 10
in global Y direction: 0
in global Z direction: 0
max_disp_mag: 0.01
max_stress_vm*: 1000
max_stress_prin*: 1200
strain_energy: 0.5

Analysis "Clip" Completed (12:02:00)
Run Completed
"""

REPORT_MODAL = """Principal System of Units: millimeter Kilogram Sec (mmKs)
Modal Analysis "Modes":
Elements: 320
Mode 1: 125.4 Hz
Mode 2: 289.1 Hz

Analysis "Modes" Completed (12:03:00)
Run Completed
"""

REPORT_THERMAL = """Principal System of Units: millimeter Kilogram Sec (mmKs)
Steady-State Thermal Analysis "Heat":
Elements: 190
min_temp: 25.0
max_temp: 87.3
max_flux_mag: 0.42

Analysis "Heat" Completed (12:04:00)
Run Completed
"""


def _seed_study(root: Path, stem: str, report: str, reaction: tuple[float, float, float] = (0, 0, 100000)) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    db = root / f"{stem}.mdb"
    db.write_bytes(b"saved")
    db.with_suffix(".mcd").write_bytes(b"model")
    _write_results(root, stem, report, reaction)
    return db


def _write_results(folder: Path, stem: str, report: str, reaction: tuple[float, float, float]) -> None:
    (folder / f"{stem}.rpt").write_text(report, encoding="utf-8")
    res_dir = folder / stem
    res_dir.mkdir(exist_ok=True)
    load_tag = "Set1"
    for line in report.splitlines():
        if "Load Set:" in line:
            load_tag = line.split("Load Set:")[1].strip().split(":")[0].strip()
            break
    rx, ry, rz = reaction
    (res_dir / f"{stem}.r01").write_text(f"reactions 1 1 {load_tag}\nresultant {rx} {ry} {rz}\n", encoding="utf-8")
    for ext in ("s01", "d01"):
        (res_dir / f"{stem}.{ext}").write_bytes(b"field")


def test_mmks_replay_units_warnings_and_strict_baseline(tmp_path: Path) -> None:
    db = _seed_study(tmp_path / "Bend", "Bend", REPORT_MMKS)
    tool = create_server().tools["cae_run_analysis"]

    def _fake_engine(command: list[str], *, cwd: Path, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        folder = Path(cwd) / "Bend"
        assert not (folder / "Bend.rpt").exists()
        _write_results(folder, "Bend", REPORT_MMKS, (0, 0, 100000))
        return subprocess.CompletedProcess(command, 0, "", "")

    with patch("qone_plugin.adapters.cae_simulation.creo_simulate.find_engine", return_value=Path("msengine.bat")), \
         patch("subprocess.run", _fake_engine):
        res = tool(solver="creo_simulate", input_path=str(db), strict_baseline=True)

    assert res["ok"] is True
    assert res["metrics"]["von_mises_mpa"] == pytest.approx(10.813)
    assert res["metrics"]["strain_energy_n_mm"] == pytest.approx(0.175)
    assert res["reaction_n"] == [0.0, 0.0, 100.0]
    assert res["force_balanced"] is True
    assert res["baseline_match"] is True
    assert res["max_principal_strain"] is None
    assert "singularities" in res["warnings"][0]

    # Strict baseline rejects modified metrics; non-strict allows intentional iteration
    def _changed_engine(command: list[str], *, cwd: Path, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        folder = Path(cwd) / "Bend"
        _write_results(folder, "Bend", REPORT_MMKS.replace("10813", "11813"), (0, 0, 100000))
        return subprocess.CompletedProcess(command, 0, "", "")

    with patch("qone_plugin.adapters.cae_simulation.creo_simulate.find_engine", return_value=Path("msengine.bat")), \
         patch("subprocess.run", _changed_engine):
        strict_res = tool(solver="creo_simulate", input_path=str(db), strict_baseline=True)
        flex_res = tool(solver="creo_simulate", input_path=str(db), strict_baseline=False)

    assert strict_res["ok"] is False
    assert strict_res["baseline_match"] is False
    assert flex_res["ok"] is True
    assert flex_res["baseline_match"] is False


def test_mmns_ips_modal_and_thermal_reports(tmp_path: Path) -> None:
    p_mmns = tmp_path / "mmns.rpt"
    p_mmns.write_text(REPORT_MMNS, encoding="utf-8")
    r_mmns = creo_simulate.parse_simulate_report(p_mmns)
    assert r_mmns["metrics"]["von_mises_mpa"] == 42.5
    assert r_mmns["applied_n"] == [0.0, -500.0, 0.0]

    p_ips = tmp_path / "ips.rpt"
    p_ips.write_text(REPORT_IPS, encoding="utf-8")
    r_ips = creo_simulate.parse_simulate_report(p_ips)
    assert round(r_ips["applied_n"][0], 3) == 44.482
    assert round(r_ips["metrics"]["max_displacement_mm"], 3) == 0.254

    p_modal = tmp_path / "modal.rpt"
    p_modal.write_text(REPORT_MODAL, encoding="utf-8")
    r_modal = creo_simulate.parse_simulate_report(p_modal)
    assert r_modal["analysis_type"] == "modal"
    assert r_modal["metrics"]["first_frequency_hz"] == 125.4

    p_therm = tmp_path / "thermal.rpt"
    p_therm.write_text(REPORT_THERMAL, encoding="utf-8")
    r_therm = creo_simulate.parse_simulate_report(p_therm)
    assert r_therm["analysis_type"] == "thermal"
    assert r_therm["metrics"]["max_temp"] == 87.3


def test_reject_stale_incomplete_unknown_units_and_imbalance(tmp_path: Path) -> None:
    db = _seed_study(tmp_path / "Bend", "Bend", REPORT_MMKS)
    tool = create_server().tools["cae_run_analysis"]

    def _run_with(report: str | None, rx: tuple[float, float, float] = (0, 0, 100000)) -> dict[str, Any]:
        def _fake(command: list[str], *, cwd: Path, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if report is not None:
                _write_results(Path(cwd) / "Bend", "Bend", report, rx)
            return subprocess.CompletedProcess(command, 0, "", "")

        with patch("qone_plugin.adapters.cae_simulation.creo_simulate.find_engine", return_value=Path("msengine.bat")), \
             patch("subprocess.run", _fake):
            return tool(solver="creo_simulate", input_path=str(db))

    assert tool(solver="creo_simulate", input_path="bad.step")["status"] == "invalid_input"
    assert _run_with(None)["status"] == "invalid_results"
    assert _run_with(REPORT_MMKS.replace("Run Completed", ""))["status"] == "invalid_results"
    assert _run_with(REPORT_MMKS.replace("mmKs", "UNKNOWN"))["status"] == "invalid_results"
    assert _run_with(REPORT_MMKS, (0, 0, 90000))["status"] == "verification_failed"


def test_discover_studies_and_live_material_macro_routing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_study(tmp_path / "study_a", "CaseStatic", REPORT_MMKS)
    server = create_server()
    assert {"get_material", "set_material", "run_macro"}.issubset(set(SUPPORTED_CREO_ACTIONS))

    disc = server.tools["creo_simulate_discover_studies"](search_dir=str(tmp_path))
    assert disc["ok"] is True
    assert disc["count"] == 1
    assert disc["studies"][0]["study_name"] == "CaseStatic"
    assert disc["studies"][0]["analysis_type"] == "static"

    seen: list[dict[str, Any]] = []

    def _fake_creo_action(action: str, **kwargs: Any) -> dict[str, Any]:
        seen.append({"action": action, **kwargs})
        return {"ok": True, "action": action}

    monkeypatch.setattr(
        "qone_plugin.adapters.cae_simulation.run_creo_action",
        _fake_creo_action,
    )
    live = server.tools["cae_run_analysis"](
        solver="creo_simulate_live",
        model_name="case.prt",
        material_name="AL6061",
        macro="~ Command `ProCmdRegenAuto`;",
    )
    assert live["ok"] is True
    assert live["status"] == "live_completed"
    assert [s["action"] for s in seen] == ["set_material", "run_macro"]


def test_run_macro_blocks_unsafe_workbench_switches() -> None:
    from unittest.mock import MagicMock
    from qone_plugin.adapters.mcad_commercial.creo_bridge import _dispatch_with_session

    fake_session = MagicMock()
    res = _dispatch_with_session(
        conn=None,
        session=fake_session,
        win32com=None,
        payload={"action": "run_macro", "macro": "~ Command `ProCmdSimul`;"},
    )
    assert res["ok"] is False
    assert res["error"] == "unsafe_workbench_macro"
    fake_session.RunMacro.assert_not_called()
