"""End-to-end stdio subprocess test for the zero-dependency Q-One-Plugin MCP server."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_server_stdio_subprocess_handles_initialize_tools_list_and_call() -> None:
    env = {
        **os.environ,
        "PYTHONPATH": str(REPO_ROOT / "src"),
    }
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0.0"},
            },
        },
        {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "qone_status", "arguments": {}},
        },
    ]
    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"

    proc = subprocess.run(
        [sys.executable, "-m", "qone_plugin.server"],
        input=stdin_payload,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"server exited {proc.returncode}: {proc.stderr}"

    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 3, f"Expected 3 JSON-RPC responses (notification has none), got {lines}"

    init_resp, list_resp, call_resp = (json.loads(line) for line in lines)
    assert init_resp["id"] == 1
    assert init_resp["result"]["serverInfo"]["name"] == "Q-One-Plugin"
    assert init_resp["result"]["protocolVersion"] == "2024-11-05"

    assert list_resp["id"] == 2
    tool_names = {t["name"] for t in list_resp["result"]["tools"]}
    assert {
        "qone_status",
        "qone_discover_capabilities",
        "qone_query_model_db",
        "qone_check_step",
        "qone_list_projects",
        "qone_get_project_overview",
        "qone_list_drafts",
        "qone_get_draft_workspace",
        "qone_create_draft",
        "qone_clone_drawing_to_draft",
        "qone_read_draft_source",
        "qone_write_draft_source",
        "qone_capture_viewport",
        "qone_export_draft_model3d",
        "exec_cad_script",
        "generate_2d_drawing",
        "cots_generate_or_fetch",
    } <= tool_names

    assert call_resp["id"] == 3
    assert call_resp["result"]["isError"] is False
    status_payload = json.loads(call_resp["result"]["content"][0]["text"])
    assert "version" in status_payload
    assert "adapters" in status_payload
