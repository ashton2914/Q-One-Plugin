"""Tests for Q-One-Plugin core discovery, adapter registry, and Q-One MCP bridge."""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from qone_plugin.adapters.base import CapabilityTier, EngineeringAdapter, HealthStatus
from qone_plugin.core.discovery import discover_capabilities
from qone_plugin.core.qone_bridge import QOneBridge
from qone_plugin.core.registry import AdapterRegistry
from qone_plugin.core.secrets import get_qone_mcp_api_key, redact_secret


def test_discover_capabilities_handles_offline_qone_desktop_gracefully() -> None:
    def _offline_requester(
        _url: str, _headers: dict[str, str], _body: bytes, _timeout: float
    ) -> tuple[int, bytes]:
        raise urllib.error.URLError("Connection refused")

    report = discover_capabilities(
        qone_url="http://127.0.0.1:47891/mcp",
        probe_qone=True,
        requester=_offline_requester,
    )

    assert report["qone_desktop"]["reachable"] is False
    assert report["qone_desktop"]["url"] == "http://127.0.0.1:47891/mcp"
    assert "offline" in report["qone_desktop"]["status"].lower()
    assert isinstance(report["packages"], dict)
    assert isinstance(report["binaries"], dict)
    assert "build123d" in report["packages"]
    assert "freecadcmd" in report["binaries"]


def test_qone_bridge_sends_jsonrpc_with_optional_bearer_token(tmp_path: Path) -> None:
    captured_requests: list[tuple[dict[str, str], dict[str, Any]]] = []

    def _requester(
        _url: str, req_headers: dict[str, str], raw_body: bytes, _timeout: float
    ) -> tuple[int, bytes]:
        body = json.loads(raw_body.decode("utf-8"))
        headers = {k.lower(): v for k, v in req_headers.items()}
        captured_requests.append((headers, body))
        tool_name = body["params"]["name"]
        if tool_name == "list_open_projects":
            payload = {"projects": [{"projectId": "p1", "name": "Demo"}]}
        elif tool_name == "list_drafts":
            payload = {"drafts": [{"drawingId": "d1", "version": "Draft A"}]}
        elif tool_name == "create_draft_drawing":
            payload = {"drawingId": "d-new"}
        elif tool_name == "capture_draft_viewport":
            payload = {"imageBase64": "AQID", "width": 640, "height": 480}
        else:
            payload = {"ok": True}
        resp_bytes = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload)}],
                    "isError": False,
                },
            }
        ).encode("utf-8")
        return 200, resp_bytes

    bridge_with_auth = QOneBridge(
        url="http://127.0.0.1:47891/mcp",
        api_key="secret-token-123",
        requester=_requester,
    )
    projects = bridge_with_auth.list_open_projects()
    assert projects["ok"] is True
    assert projects["data"]["projects"][0]["projectId"] == "p1"

    step_file = tmp_path / "part.step"
    step_file.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
    pdf_file = tmp_path / "part.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")
    dxf_file = tmp_path / "part.dxf"
    dxf_file.write_text("0\nSECTION\n0\nEOF\n", encoding="utf-8")

    sync_res = bridge_with_auth.sync_sources_and_push_model(
        drawing_id="d1",
        sources=[{"path": "src/part.py", "kind": "python-build123d", "content": "x = 1"}],
        step_path=str(step_file),
        pdf_path=str(pdf_file),
        dxf_path=str(dxf_file),
        summary="Initial bracket",
    )
    assert sync_res["ok"] is True

    cap = bridge_with_auth.capture_viewport(drawing_id="d1", mode="3d")
    assert cap["ok"] is True
    assert cap["data"]["width"] == 640

    bridge_no_auth = QOneBridge(
        url="http://127.0.0.1:47891/mcp",
        api_key=None,
        requester=_requester,
    )
    drafts = bridge_no_auth.list_drafts()
    assert drafts["ok"] is True

    created = bridge_no_auth.create_draft(
        part_id="part-1",
        version="Draft B",
        adapter_id="mcad_opensource",
    )
    assert created["ok"] is True
    assert created["data"]["drawingId"] == "d-new"

    overview = bridge_no_auth.get_project_overview(project_id="p1")
    assert overview["ok"] is True
    ws = bridge_no_auth.get_draft_workspace(drawing_id="d1", project_id="p1")
    assert ws["ok"] is True
    src_read = bridge_no_auth.read_draft_source(drawing_id="d1", path="src/part.py", project_id="p1")
    assert src_read["ok"] is True
    src_del = bridge_no_auth.delete_draft_source(drawing_id="d1", path="src/part.py", project_id="p1")
    assert src_del["ok"] is True

    # Verify JSON-RPC 2.0 envelope, Bearer token, and exact camelCase keys
    first_headers, first_body = captured_requests[0]
    assert first_headers["authorization"] == "Bearer secret-token-123"
    assert first_body["jsonrpc"] == "2.0"
    assert first_body["method"] == "tools/call"
    assert first_body["params"]["name"] == "list_open_projects"

    by_tool = {body["params"]["name"]: body["params"]["arguments"] for _, body in captured_requests}
    assert set(("drawingId", "path", "kind", "content")) <= set(by_tool["write_draft_source"].keys())
    assert set(("drawingId", "filePath", "actor")) <= set(by_tool["update_draft_model3d"].keys())
    assert set(("drawingId", "pdfPath", "dxfPath", "actor")) <= set(by_tool["update_draft_drawing2d"].keys())
    assert set(("drawingId", "mode")) <= set(by_tool["capture_draft_viewport"].keys())
    assert set(("partId", "version", "adapterId", "actor")) <= set(by_tool["create_draft_drawing"].keys())

    last_headers, _ = captured_requests[-1]
    assert "authorization" not in last_headers


def test_qone_bridge_offline_returns_clear_error_payload() -> None:
    def _offline(
        _url: str, _headers: dict[str, str], _body: bytes, _timeout: float
    ) -> tuple[int, bytes]:
        raise urllib.error.URLError("Connection refused")

    bridge = QOneBridge(url="http://127.0.0.1:47891/mcp", requester=_offline)
    res = bridge.list_drafts()

    assert res["ok"] is False
    assert res["error"] == "qone_desktop_offline"
    assert "127.0.0.1:47891" in res["message"]


class _DummyAdapter(EngineeringAdapter):
    id = "dummy_mcad"
    domain = "mcad"
    tier = CapabilityTier.OPENSOURCE

    def probe(self) -> dict[str, Any]:
        return {"available": True, "tools": ["dummy_build"]}

    def health(self) -> HealthStatus:
        return HealthStatus(
            adapter_id=self.id,
            domain=self.domain,
            tier=self.tier,
            available=True,
            status="ready",
            details={"version": "0.1.0"},
        )

    def register_tools(self, mcp: Any) -> list[str]:
        mcp.registered.append("dummy_build")
        return ["dummy_build"]


def test_registry_reports_adapter_health_and_tiers() -> None:
    registry = AdapterRegistry()
    adapter = _DummyAdapter()
    registry.register(adapter)

    assert registry.get("dummy_mcad") is adapter
    listed = registry.list_adapters()
    assert len(listed) == 1
    assert listed[0]["id"] == "dummy_mcad"
    assert listed[0]["domain"] == "mcad"
    assert listed[0]["tier"] == "opensource"

    report = registry.health_report()
    assert report["adapters"]["dummy_mcad"]["available"] is True
    assert report["adapters"]["dummy_mcad"]["tier"] == "opensource"
    assert report["adapters"]["dummy_mcad"]["status"] == "ready"

    class _FakeMcp:
        def __init__(self) -> None:
            self.registered: list[str] = []

    fake_mcp = _FakeMcp()
    tools = registry.register_all_tools(fake_mcp)
    assert tools == ["dummy_build"]
    assert fake_mcp.registered == ["dummy_build"]


def test_secrets_env_lookup_and_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QONE_MCP_API_KEY", raising=False)
    assert redact_secret(None) == "[unset]"
    assert redact_secret("   ") == "[unset]"

    monkeypatch.setenv("QONE_MCP_API_KEY", "tok-abc")
    assert get_qone_mcp_api_key() == "tok-abc"
    assert redact_secret(get_qone_mcp_api_key()) == "[set]"
