"""Tests for Q-One-Plugin engineering adapters (TDD)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

from qone_plugin.adapters.base import CapabilityTier
from qone_plugin.adapters.cae_simulation import CaeSimulationAdapter
from qone_plugin.adapters.cots import CotsAdapter
from qone_plugin.adapters.cots.parametric import cots_generate_or_fetch
from qone_plugin.adapters.ecad import EcadAdapter
from qone_plugin.adapters.mcad_commercial import McadCommercialAdapter
from qone_plugin.adapters.mcad_opensource import McadOpensourceAdapter
from qone_plugin.adapters.mcad_opensource.drawing2d import generate_2d_drawing
from qone_plugin.adapters.mcad_opensource.runner import exec_cad_script
from qone_plugin.core.qone_bridge import QOneBridge
from qone_plugin.server import create_server


def test_mcad_opensource_exec_cad_script_validates_engine_and_pushes_to_bridge_mock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Unsupported engine must fail cleanly
    bad_engine = exec_cad_script(engine="unknown_cad", script="x = 1")
    assert bad_engine["ok"] is False
    assert bad_engine["error"] == "unsupported_engine"

    # 2. Missing engine must fail cleanly
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_opensource.runner.is_engine_available",
        lambda eng: False,
    )
    missing_engine = exec_cad_script(engine="build123d", script="x = 1")
    assert missing_engine["ok"] is False
    assert missing_engine["error"] == "engine_unavailable"

    # 3. Available engine executes bounded subprocess and pushes to QOneBridge
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_opensource.runner.is_engine_available",
        lambda eng: eng == "build123d",
    )

    step_out = tmp_path / "bracket.step"

    def _fake_subprocess_run(
        cmd: list[str],
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        step_out.write_text(
            "ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('AP214_CORE'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout="Exported bracket.step\n",
            stderr="",
        )

    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_opensource.runner.subprocess.run",
        _fake_subprocess_run,
    )

    captured_calls: list[str] = []

    def _bridge_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        tool_name = body["params"]["name"]
        captured_calls.append(tool_name)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"ok": True})}],
                    "isError": False,
                },
            },
        )

    transport = httpx.MockTransport(_bridge_handler)
    with httpx.Client(transport=transport) as client:
        bridge = QOneBridge(url="http://127.0.0.1:47891/mcp", http_client=client)
        result = exec_cad_script(
            engine="build123d",
            script="from build123d import Box\npart = Box(10, 10, 10)\n",
            step_path=str(step_out),
            drawing_id="draft-101",
            project_id="proj-1",
            summary="Test bracket",
            bridge=bridge,
        )

    assert result["ok"] is True
    assert result["engine"] == "build123d"
    assert result["step_path"] == str(step_out)
    assert result["step_check"]["header_valid"] is True
    assert result["bridge_sync"]["ok"] is True
    assert "write_draft_source" in captured_calls
    assert "update_draft_model3d" in captured_calls


def test_generate_2d_drawing_produces_valid_dxf_and_pdf_bytes(tmp_path: Path) -> None:
    pdf_path = tmp_path / "plate.pdf"
    dxf_path = tmp_path / "plate.dxf"

    res = generate_2d_drawing(
        output_pdf_path=pdf_path,
        output_dxf_path=dxf_path,
        part_name="Mounting Plate",
        part_number="MP-042",
        revision="B",
        bbox={
            "min_x": 0.0,
            "min_y": 0.0,
            "min_z": 0.0,
            "max_x": 120.0,
            "max_y": 80.0,
            "max_z": 12.0,
        },
    )

    assert res["ok"] is True
    assert res["dimensions_source"] == "explicit_bbox"
    assert pdf_path.is_file()
    assert dxf_path.is_file()

    pdf_bytes = pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert b"%%EOF" in pdf_bytes
    assert b"/Type /Page" in pdf_bytes
    assert len(pdf_bytes) > 200

    dxf_text = dxf_path.read_text(encoding="utf-8")
    assert "SECTION" in dxf_text
    assert "ENTITIES" in dxf_text
    assert "EOF" in dxf_text
    assert "LINE" in dxf_text


def test_cots_parametric_generates_iso_bolt_spec_and_step_when_kernel_present(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Pure-Python spec lookup without kernel
    spec_only = cots_generate_or_fetch(
        part_type="hex_bolt",
        standard="ISO 4017",
        size="M6",
        length_mm=20.0,
    )
    assert spec_only["ok"] is True
    assert spec_only["designation"] == "ISO 4017 - M6 x 20"
    assert spec_only["dimensions_mm"]["thread_diameter"] == 6.0
    assert spec_only["dimensions_mm"]["pitch"] == 1.0
    assert spec_only["dimensions_mm"]["wrench_size"] == 10.0
    assert spec_only["dimensions_mm"]["length"] == 20.0

    # 2. STEP export when kernel is mocked/present
    step_out = tmp_path / "m6x20.step"

    def _fake_step_exporter(spec: dict[str, Any], out_path: Path) -> bool:
        out_path.write_text(
            "ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('AP214_CORE'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
            encoding="utf-8",
        )
        return True

    monkeypatch.setattr(
        "qone_plugin.adapters.cots.parametric._export_fastener_step_with_kernel",
        _fake_step_exporter,
    )
    monkeypatch.setattr(
        "qone_plugin.adapters.cots.parametric._has_brep_kernel",
        lambda: True,
    )

    with_step = cots_generate_or_fetch(
        part_type="hex_bolt",
        standard="ISO 4017",
        size="M6",
        length_mm=20.0,
        output_step_path=str(step_out),
    )
    assert with_step["ok"] is True
    assert with_step["step_generated"] is True
    assert step_out.is_file()
    assert "ISO-10303-21;" in step_out.read_text(encoding="utf-8")


def test_stub_adapters_report_consistent_probe_and_pending_status() -> None:
    adapters = [
        (McadCommercialAdapter(), "mcad_commercial", "mcad", CapabilityTier.COMMERCIAL),
        (EcadAdapter(), "ecad", "ecad", CapabilityTier.ECAD),
        (CaeSimulationAdapter(), "cae_simulation", "simulation", CapabilityTier.SIMULATION),
    ]

    for adapter, expected_id, expected_domain, expected_tier in adapters:
        assert adapter.id == expected_id
        assert adapter.domain == expected_domain
        assert adapter.tier == expected_tier

        probe = adapter.probe()
        assert isinstance(probe, dict)
        assert "available" in probe

        health = adapter.health()
        health_dict = health.to_dict()
        assert health_dict["adapter_id"] == expected_id
        assert health_dict["domain"] == expected_domain
        assert health_dict["tier"] == expected_tier.value
        assert health_dict["status"] in ("not_configured", "ready", "pending_adapter")

    # Verify server registers all 5 adapters and their tools
    server = create_server()
    status_fn = server.tools["qone_status"]
    status_report = status_fn()
    for expected_id in ("mcad_opensource", "cots", "mcad_commercial", "ecad", "cae_simulation"):
        assert expected_id in status_report["adapters"]

    for expected_tool in (
        "exec_cad_script",
        "generate_2d_drawing",
        "setup_opensource_env",
        "cots_generate_or_fetch",
        "mcad_commercial_status",
        "ecad_status",
        "cae_simulation_status",
    ):
        assert expected_tool in server.tools

    # Verify commercial stub tool returns structured pending/not_configured response
    comm_res = server.tools["mcad_commercial_session"](suite="solidworks", action="list_sessions")
    assert comm_res["ok"] is False
    assert comm_res["status"] in ("not_configured", "pending_adapter")
    assert comm_res["adapter_id"] == "mcad_commercial"


def test_exec_cad_script_resolves_relative_step_path_and_indexes_model_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_opensource.runner.is_engine_available",
        lambda eng: eng == "build123d",
    )

    observed_env: dict[str, str] = {}

    def _fake_subprocess_run(
        cmd: list[str],
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        env = kwargs.get("env") or {}
        observed_env["QONE_OUTPUT_STEP"] = env.get("QONE_OUTPUT_STEP", "")
        # Write to the absolute QONE_OUTPUT_STEP path even though cwd is tmpdir
        Path(observed_env["QONE_OUTPUT_STEP"]).write_text(
            "ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('AP214_CORE'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_opensource.runner.subprocess.run",
        _fake_subprocess_run,
    )

    server = create_server()
    res = server.tools["exec_cad_script"](
        engine="build123d",
        script="part = 1\n",
        step_path="out/relative_part.step",
    )
    assert res["ok"] is True
    expected_abs = str((tmp_path / "out" / "relative_part.step").resolve())
    assert observed_env["QONE_OUTPUT_STEP"] == expected_abs
    assert res["step_path"] == expected_abs
    assert res["model_db_indexed"]["tables"]["bodies"]["row_count"] == 1

    # Verify qone_query_model_db immediately sees the indexed model
    db_res = server.tools["qone_query_model_db"](
        action="query",
        sql="SELECT name FROM bodies",
    )
    assert db_res["ok"] is True
    assert db_res["rows"][0]["name"] == "relative_part"


def test_cots_local_step_library_lookup_and_import(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "cots_lib"
    lib_dir.mkdir()
    nema_step = lib_dir / "nema17_stepper_motor.step"
    nema_step.write_text(
        "ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('AP214_CORE'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
        encoding="utf-8",
    )
    copied_step = tmp_path / "project_parts" / "motor.step"

    monkeypatch.setenv("QONE_COTS_LIBRARY_DIR", str(lib_dir))
    res = cots_generate_or_fetch(
        part_type="stepper_motor",
        query="nema17",
        output_step_path=str(copied_step),
    )

    assert res["ok"] is True
    assert res["source"] == "local_library"
    assert res["library_step_path"] == str(nema_step.resolve())
    assert res["step_path"] == str(copied_step.resolve())
    assert res["step_generated"] is True
    assert res["step_check"]["header_valid"] is True
    assert copied_step.is_file()


def test_runner_and_drawing2d_propagate_bridge_failures_and_step_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_opensource.runner.is_engine_available",
        lambda eng: eng == "build123d",
    )

    # 1. Explicit step_path missing after exit 0 returns step_output_missing
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_opensource.runner.subprocess.run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr=""),
    )
    missing_step = exec_cad_script(
        engine="build123d",
        script="x = 1\n",
        step_path=str(tmp_path / "missing.step"),
    )
    assert missing_step["ok"] is False
    assert missing_step["error"] == "step_output_missing"

    # 2. Bridge push failure propagates as ok=False, error='bridge_sync_failed'
    def _offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    with httpx.Client(transport=httpx.MockTransport(_offline_handler)) as client:
        offline_bridge = QOneBridge(url="http://127.0.0.1:47891/mcp", http_client=client)

        runner_fail = exec_cad_script(
            engine="build123d",
            script="x = 1\n",
            drawing_id="d1",
            bridge=offline_bridge,
        )
        assert runner_fail["ok"] is False
        assert runner_fail["error"] == "bridge_sync_failed"
        assert runner_fail["bridge_sync"]["error"] == "qone_desktop_offline"

        d2_fail = generate_2d_drawing(
            output_pdf_path=tmp_path / "out.pdf",
            drawing_id="d1",
            bridge=offline_bridge,
        )
        assert d2_fail["ok"] is False
        assert d2_fail["error"] == "bridge_sync_failed"
        assert d2_fail["dimensions_source"] == "fallback"
        assert d2_fail["bridge_sync"]["error"] == "qone_desktop_offline"

    # 3. Unreadable step_path in generate_2d_drawing fails cleanly
    d2_bad_step = generate_2d_drawing(
        output_pdf_path=tmp_path / "bad.pdf",
        step_path=tmp_path / "nonexistent.step",
    )
    assert d2_bad_step["ok"] is False
    assert d2_bad_step["error"] == "step_unreadable"


def test_cots_validates_positive_length_and_server_uses_custom_model_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from qone_plugin.core.model_db import ModelDbManager

    bad_len = cots_generate_or_fetch(part_type="hex_bolt", size="M6", length_mm=0)
    assert bad_len["ok"] is False
    assert bad_len["error"] == "invalid_cots_length"

    bad_neg = cots_generate_or_fetch(part_type="socket_cap_screw", size="M6", length_mm=-5.0)
    assert bad_neg["ok"] is False
    assert bad_neg["error"] == "invalid_cots_length"

    # create_server(model_db=custom_db) with registry=None wires adapters to custom_db
    custom_db = ModelDbManager()
    server = create_server(model_db=custom_db)

    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_opensource.runner.is_engine_available",
        lambda eng: eng == "build123d",
    )
    step_out = tmp_path / "custom_db_part.step"

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        step_out.write_text(
            "ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('AP214_CORE'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr("qone_plugin.adapters.mcad_opensource.runner.subprocess.run", _fake_run)

    res = server.tools["exec_cad_script"](
        engine="build123d",
        script="part = 1\n",
        step_path=str(step_out),
    )
    assert res["ok"] is True

    db_res = server.tools["qone_query_model_db"](action="query", sql="SELECT name FROM bodies")
    assert db_res["ok"] is True
    assert db_res["rows"][0]["name"] == "custom_db_part"

