"""Tests for neutral STEP geometry checker and MCP tool registration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from qone_plugin.core import step_checker
from qone_plugin.core.step_checker import StepCheckResult, check_step_file
from qone_plugin.server import create_server

VALID_STEP_TEXT = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('Q-One test part'),'2;1');
FILE_NAME('bracket.step','2026-12-28T00:00:00',('Q-One'),('Q-One'),'','','');
FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));
ENDSEC;
DATA;
#10=PRODUCT('bracket','bracket','',(#11));
#20=MANIFOLD_SOLID_BREP('bracket_solid',#21);
ENDSEC;
END-ISO-10303-21;
"""


def test_step_checker_reports_missing_kernel_gracefully_when_ocp_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    step_path = tmp_path / "bracket.step"
    step_path.write_text(VALID_STEP_TEXT, encoding="utf-8")

    monkeypatch.setattr(step_checker, "_detect_available_kernel", lambda: None)

    result = check_step_file(step_path)
    assert isinstance(result, StepCheckResult)
    assert result.ok is False
    assert result.status == "kernel_unavailable"
    assert result.kernel_available is False
    assert result.kernel is None
    assert result.header_valid is True
    assert result.schema is not None
    assert "AP242" in result.schema
    assert result.geometry_valid is None
    assert "OCP" in result.message

    # Missing file is also handled cleanly without raising
    missing = check_step_file(tmp_path / "does_not_exist.step")
    assert missing.ok is False
    assert missing.status == "file_not_found"


def test_step_checker_validates_step_header_and_geometry_when_kernel_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    step_path = tmp_path / "bracket.step"
    step_path.write_text(VALID_STEP_TEXT, encoding="utf-8")

    baseline_path = tmp_path / "bracket_baseline.step"
    baseline_path.write_text(VALID_STEP_TEXT, encoding="utf-8")

    def _fake_inspect(path: Path) -> dict[str, Any]:
        if path == baseline_path:
            return {
                "transfer_ok": True,
                "geometry_valid": True,
                "solids": 1,
                "shells": 1,
                "faces": 14,
                "edges": 36,
                "vertices": 24,
                "volume_mm3": 12000.0,
                "surface_area_mm2": 4800.0,
                "bbox": {
                    "min_x": 0.0,
                    "min_y": 0.0,
                    "min_z": 0.0,
                    "max_x": 100.0,
                    "max_y": 60.0,
                    "max_z": 20.0,
                },
                "issues": [],
            }
        return {
            "transfer_ok": True,
            "geometry_valid": True,
            "solids": 1,
            "shells": 1,
            "faces": 16,
            "edges": 40,
            "vertices": 26,
            "volume_mm3": 12600.0,
            "surface_area_mm2": 4920.0,
            "bbox": {
                "min_x": 0.0,
                "min_y": 0.0,
                "min_z": 0.0,
                "max_x": 105.0,
                "max_y": 60.0,
                "max_z": 20.0,
            },
            "issues": [],
        }

    monkeypatch.setattr(step_checker, "_detect_available_kernel", lambda: "OCP")
    monkeypatch.setattr(step_checker, "_inspect_geometry_with_ocp", _fake_inspect)

    result = check_step_file(step_path, baseline_step_path=baseline_path)
    assert result.ok is True
    assert result.status == "passed"
    assert result.kernel_available is True
    assert result.kernel == "OCP"
    assert result.header_valid is True
    assert result.geometry_valid is True
    assert result.solids == 1
    assert result.faces == 16
    assert result.volume_mm3 == pytest.approx(12600.0)
    assert result.bbox["max_x"] == pytest.approx(105.0)
    assert result.baseline_diff is not None
    assert result.baseline_diff["volume_delta_mm3"] == pytest.approx(600.0)
    assert result.baseline_diff["max_bbox_shift_mm"] == pytest.approx(5.0)

    # Corrupt header should fail header validation even if file exists
    bad_step = tmp_path / "corrupt.step"
    bad_step.write_text("NOT A STEP FILE", encoding="utf-8")
    bad_result = check_step_file(bad_step)
    assert bad_result.ok is False
    assert bad_result.header_valid is False
    assert bad_result.status == "invalid_header"

    # Server registers qone_check_step
    server = create_server()
    check_fn = (
        server.tools["qone_check_step"]
        if hasattr(server, "tools")
        else server._tool_manager._tools["qone_check_step"].fn
    )
    tool_res = check_fn(step_path=str(step_path))
    assert tool_res["ok"] is True
    assert tool_res["geometry_valid"] is True
