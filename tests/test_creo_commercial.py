"""Unit tests for native PTC Creo commercial MCAD bridge."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from qone_plugin.adapters.mcad_commercial import McadCommercialAdapter
from qone_plugin.adapters.mcad_commercial.creo_probe import probe_creo_environment
from qone_plugin.adapters.mcad_commercial.creo_runner import run_creo_action, setup_creo_env
from qone_plugin.core.model_db import ModelDbManager
from qone_plugin.core.qone_bridge import QOneBridge
from qone_plugin.server import create_server


def _ready_probe() -> dict[str, Any]:
    return {
        "platform": "win32",
        "supported_platform": True,
        "available": True,
        "active_bridge": "native_pfcls_com",
        "creo_installations": [
            {
                "version_dir": "Creo 10.0.3.0",
                "install_root": r"C:\Program Files\PTC\Creo 10.0.3.0",
                "pfclscom_exe": r"C:\Program Files\PTC\Creo 10.0.3.0\Common Files\x86e_win64\obj\pfclscom.exe",
                "pro_comm_msg_exe": r"C:\Program Files\PTC\Creo 10.0.3.0\Common Files\x86e_win64\obj\pro_comm_msg.exe",
                "vb_api_register_bat": None,
            }
        ],
        "pro_comm_msg_exe": r"C:\Program Files\PTC\Creo 10.0.3.0\Common Files\x86e_win64\obj\pro_comm_msg.exe",
        "pfcls_com_registered": True,
        "pywin32_available": True,
        "creo_python": r"C:\Python312\python.exe",
        "running_sessions": [{"pid": 1234, "process_name": "xtop", "window_title": "Creo Parametric"}],
        "live_creo_ready": True,
        "missing_prerequisites": [],
    }


def test_probe_creo_environment_reports_unsupported_on_non_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("qone_plugin.adapters.mcad_commercial.creo_probe.sys.platform", "linux")
    res = probe_creo_environment()
    assert res["supported_platform"] is False
    assert res["available"] is False
    assert res["active_bridge"] == "unsupported_platform"
    assert "windows_os" in res["missing_prerequisites"]


def test_mcad_commercial_adapter_reports_ready_when_creo_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("QONE_COMMERCIAL_MCAD_URL", raising=False)
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.probe_creo_environment",
        _ready_probe,
    )
    adapter = McadCommercialAdapter()
    health = adapter.health().to_dict()
    assert health["available"] is True
    assert health["status"] == "ready"
    assert health["details"]["creo"]["active_bridge"] == "native_pfcls_com"


def test_run_creo_action_guardrails_for_missing_prereqs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Unsupported action
    bad = run_creo_action(action="delete_everything")
    assert bad["ok"] is False
    assert bad["error"] == "unsupported_action"

    # 2. Unregistered COM
    probe_no_com = _ready_probe()
    probe_no_com["pfcls_com_registered"] = False
    probe_no_com["available"] = False
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.probe_creo_environment",
        lambda: probe_no_com,
    )
    res_no_com = run_creo_action(action="session_info")
    assert res_no_com["ok"] is False
    assert res_no_com["error"] == "pfcls_com_not_registered"

    # 3. Missing pywin32
    probe_no_pywin32 = _ready_probe()
    probe_no_pywin32["pywin32_available"] = False
    probe_no_pywin32["creo_python"] = None
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.probe_creo_environment",
        lambda: probe_no_pywin32,
    )
    res_no_py = run_creo_action(action="session_info")
    assert res_no_py["ok"] is False
    assert res_no_py["error"] == "pywin32_unavailable"

    # 4. Creo not running
    probe_stopped = _ready_probe()
    probe_stopped["running_sessions"] = []
    probe_stopped["live_creo_ready"] = False
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.probe_creo_environment",
        lambda: probe_stopped,
    )
    res_stopped = run_creo_action(action="session_info")
    assert res_stopped["ok"] is False
    assert res_stopped["error"] == "creo_not_running"


def test_run_creo_action_import_step_indexes_model_db_and_passes_pro_comm_msg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.probe_creo_environment",
        _ready_probe,
    )
    captured: dict[str, Any] = {}

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured["cmd"] = cmd
        captured["env_pro_comm"] = (kwargs.get("env") or {}).get("PRO_COMM_MSG_EXE")
        captured["payload"] = json.loads(kwargs.get("input") or "{}")
        out = {
            "ok": True,
            "action": "import_step",
            "step_path": "C:/tmp/case.step",
            "model": {"file_name": "iphone18_pro_case.prt", "type": "part"},
            "bbox": {
                "min_x": 0.0,
                "min_y": 0.0,
                "min_z": 0.0,
                "max_x": 75.5,
                "max_y": 153.6,
                "max_z": 11.75,
            },
            "mass_properties": {"volume": 18450.5, "surface_area": 24310.0},
            "updated_parameters": ["MODEL_TARGET"],
            "saved": False,
        }
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=json.dumps(out), stderr="")

    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.subprocess.run",
        _fake_run,
    )

    db = ModelDbManager()
    server = create_server(model_db=db)
    res = server.tools["mcad_commercial_session"](
        suite="creo",
        action="import_step",
        step_path="C:/tmp/case.step",
        model_name="iphone18_pro_case",
        parameters={"MODEL_TARGET": "iPhone 18 Pro"},
    )
    assert res["ok"] is True
    assert captured["env_pro_comm"] == _ready_probe()["pro_comm_msg_exe"]
    assert captured["payload"]["action"] == "import_step"
    assert captured["payload"]["parameters"] == {"MODEL_TARGET": "iPhone 18 Pro"}
    assert res["model_db_indexed"]["tables"]["bodies"]["row_count"] == 1

    q = server.tools["qone_query_model_db"](action="query", sql="SELECT name, volume_mm3 FROM bodies")
    assert q["ok"] is True
    assert q["rows"][0]["name"] == "iphone18_pro_case.prt"
    assert q["rows"][0]["volume_mm3"] == 18450.5


def test_run_creo_action_export_step_checks_step_and_syncs_qone_bridge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.probe_creo_environment",
        _ready_probe,
    )
    out_step = tmp_path / "exported_case.step"

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        out_step.write_text(
            "ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('AP214_CORE'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
            encoding="utf-8",
        )
        out = {
            "ok": True,
            "action": "export_step",
            "model": {"file_name": "iphone18_pro_case.prt", "type": "part"},
            "output_path": str(out_step),
            "size_bytes": out_step.stat().st_size,
        }
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=json.dumps(out), stderr="")

    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.subprocess.run",
        _fake_run,
    )

    called_tools: list[str] = []

    def _requester(
        _url: str, _headers: dict[str, str], raw_body: bytes, _timeout: float
    ) -> tuple[int, bytes]:
        body = json.loads(raw_body.decode("utf-8"))
        called_tools.append(body["params"]["name"])
        resp = {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {"content": [{"type": "text", "text": json.dumps({"ok": True})}], "isError": False},
        }
        return 200, json.dumps(resp).encode("utf-8")

    bridge = QOneBridge(url="http://127.0.0.1:47891/mcp", requester=_requester)
    res = run_creo_action(
        action="export_step",
        output_path=str(out_step),
        drawing_id="draft-42",
        bridge=bridge,
    )
    assert res["ok"] is True
    assert res["step_check"]["header_valid"] is True
    assert res["bridge_sync"]["ok"] is True
    assert "update_draft_model3d" in called_tools


def test_creo_setup_dry_run_and_execute_python_tool_registered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe_missing_py = _ready_probe()
    probe_missing_py["pywin32_available"] = False
    probe_missing_py["creo_python"] = None
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.probe_creo_environment",
        lambda: probe_missing_py,
    )

    setup_res = setup_creo_env(dry_run=True)
    assert setup_res["ok"] is True
    assert setup_res["dry_run"] is True
    assert setup_res["installed"] is False

    server = create_server()
    assert "creo_setup" in server.tools
    assert "creo_execute_python" in server.tools


def test_run_creo_action_export_pdf_defaults_silent_and_syncs_qone_bridge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.probe_creo_environment",
        _ready_probe,
    )
    out_pdf = tmp_path / "drawing.pdf"
    captured_payload: dict[str, Any] = {}

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured_payload.update(json.loads(kwargs.get("input") or "{}"))
        out_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        out = {
            "ok": True,
            "action": "export_pdf",
            "model": {"file_name": "iphone18_pro_case_v2.drw", "type": "drawing"},
            "output_path": str(out_pdf),
            "launch_viewer": captured_payload.get("launch_viewer", False),
            "size_bytes": out_pdf.stat().st_size,
        }
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=json.dumps(out), stderr="")

    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.subprocess.run",
        _fake_run,
    )

    called_tools: list[str] = []

    def _requester(
        _url: str, _headers: dict[str, str], raw_body: bytes, _timeout: float
    ) -> tuple[int, bytes]:
        body = json.loads(raw_body.decode("utf-8"))
        called_tools.append(body["params"]["name"])
        resp = {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {"content": [{"type": "text", "text": json.dumps({"ok": True})}], "isError": False},
        }
        return 200, json.dumps(resp).encode("utf-8")

    bridge = QOneBridge(url="http://127.0.0.1:47891/mcp", requester=_requester)
    res = run_creo_action(
        action="export_pdf",
        output_path=str(out_pdf),
        drawing_id="draft-99",
        bridge=bridge,
    )
    assert res["ok"] is True
    assert captured_payload["launch_viewer"] is False
    assert res["launch_viewer"] is False
    assert res["bridge_sync"]["ok"] is True
    assert "update_draft_drawing2d" in called_tools
