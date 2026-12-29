"""Unit tests for generic Creo 2D drawing layout/helpers, high-level tools, and persistent worker."""

from __future__ import annotations

import json
import subprocess
import threading
import urllib.error
import urllib.request
from typing import Any

import pytest

from qone_plugin.adapters.mcad_commercial.creo_drawing import (
    assign_dimension_ids,
    compute_drawing_layout,
    sanitize_creo_name,
    select_extreme_edges_for_view,
    sheet_mm_to_screen,
    strip_creo_version_suffix,
)
from qone_plugin.adapters.mcad_commercial.creo_runner import (
    SUPPORTED_CREO_ACTIONS,
    run_creo_action,
)
from qone_plugin.adapters.mcad_commercial.creo_worker import (
    TOKEN_HEADER,
    _CreoWorkerServer,
)
from qone_plugin.server import create_server


def _ready_probe() -> dict[str, Any]:
    return {
        "platform": "win32",
        "supported_platform": True,
        "available": True,
        "active_bridge": "native_pfcls_com",
        "creo_installations": [],
        "pro_comm_msg_exe": r"C:\Program Files\PTC\Creo 10.0.3.0\Common Files\x86e_win64\obj\pro_comm_msg.exe",
        "pfcls_com_registered": True,
        "pywin32_available": True,
        "creo_python": r"C:\Python312\python.exe",
        "running_sessions": [{"pid": 1234, "process_name": "xtop", "window_title": "Creo"}],
        "live_creo_ready": True,
        "missing_prerequisites": [],
    }


def test_strip_creo_version_suffix_and_sanitize_name() -> None:
    assert strip_creo_version_suffix(r"C:\Desktop\case.prt.2") == r"C:\Desktop\case.prt"
    assert strip_creo_version_suffix("assy.asm.15") == "assy.asm"
    assert strip_creo_version_suffix("d_size.frm.4") == "d_size.frm"
    assert strip_creo_version_suffix("model.step") == "model.step"

    long_name = "sample_housing_contour_very_long_drawing_name_exceeds_31"
    sanitized = sanitize_creo_name(long_name)
    assert len(sanitized) == 31
    assert sanitized == "sample_housing_contour_very_lon"
    assert sanitize_creo_name("a b/c@d") == "a_b_c_d"


def test_assign_dimension_ids_multi_sheet_and_collision_safe() -> None:
    items = [
        {"type": "horizontal_dim", "text": "W"},
        {"type": "vertical_dim", "text": "H", "dim_id": "103"},
        {"type": "horizontal_dim", "text": "D"},
        {"type": "leader_callout", "text": "R"},
    ]
    out1 = assign_dimension_ids(items, sheet_num=1)
    assert [i["dim_id"] for i in out1] == ["101", "103", "102", "104"]

    out2 = assign_dimension_ids([{"text": "A"}, {"text": "B"}], sheet_num=2)
    assert [i["dim_id"] for i in out2] == ["201", "202"]


def test_sheet_mm_to_screen_inverts_creo_dsize_transform() -> None:
    tf = (0.8636, 0.0, -84.93125)
    assert [round(v, 2) for v in sheet_mm_to_screen(0.0, 0.0, tf)] == [0.0, 98.35]
    assert [round(v, 2) for v in sheet_mm_to_screen(863.6, 558.8, tf)] == [1000.0, 745.4]
    assert [round(v, 2) for v in sheet_mm_to_screen(431.8, 279.4, tf)] == [500.0, 421.87]


def test_compute_drawing_layout_centers_and_avoids_borders_and_title_block() -> None:
    # ANSI D-size (863.6 x 558.8 mm)
    layout_d = compute_drawing_layout(863.6, 558.8, (74.95, 152.45, 14.75))
    assert layout_d["scale"] >= 1.0
    uz = layout_d["usable_zone"]
    exts = layout_d["view_extents"]
    for vname, ext in exts.items():
        assert ext["x0"] >= uz["x0"] - 1.0, f"{vname} left out of usable zone"
        assert ext["x1"] <= uz["x1"] + 1.0, f"{vname} right out of usable zone"
        assert ext["y0"] >= uz["y0"] - 1.0, f"{vname} bottom out of usable zone"
        assert ext["y1"] <= uz["y1"] + 1.0, f"{vname} top out of usable zone"
    iso = exts["iso"]
    if iso["x1"] > 863.6 * 0.68:
        assert iso["y0"] >= 558.8 * 0.25

    # Verify generous inter-view spacing and balanced centering
    assert exts["right"]["x0"] - exts["front"]["x1"] >= 65.0
    assert exts["rear"]["x0"] - exts["right"]["x1"] >= 65.0
    assert exts["front"]["y0"] - exts["bottom"]["y1"] >= 60.0
    left_margin = min(e["x0"] for e in exts.values()) - uz["x0"]
    right_margin = uz["x1"] - max(e["x1"] for e in exts.values())
    assert abs(left_margin - right_margin) <= max(left_margin, right_margin) * 0.15 + 1.0
    bot_margin = min(e["y0"] for e in exts.values()) - uz["y0"]
    top_margin = uz["y1"] - max(e["y1"] for e in exts.values())
    assert abs(bot_margin - top_margin) <= max(bot_margin, top_margin) * 0.20 + 1.0

    # ANSI B-size (431.8 x 279.4 mm) picks a smaller scale automatically
    layout_b = compute_drawing_layout(431.8, 279.4, (74.95, 152.45, 14.75))
    assert layout_b["scale"] < layout_d["scale"]
    assert set(layout_b["views"].keys()) == {"front", "right", "bottom", "rear", "iso"}


def test_new_creo_actions_and_tools_registered_and_routed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_actions = {
        "windchill_info",
        "retrieve_model",
        "create_drawing",
        "list_symbols",
        "place_symbol",
        "annotate_drawing",
        "show_model_annotations",
        "set_drawing_params",
    }
    assert expected_actions.issubset(set(SUPPORTED_CREO_ACTIONS))

    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.probe_creo_environment",
        _ready_probe,
    )
    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.send_worker_action",
        lambda _p, timeout_s=60.0: None,
    )

    seen_payloads: list[dict[str, Any]] = []

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        pl = json.loads(kwargs.get("input") or "{}")
        seen_payloads.append(pl)
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=json.dumps({"ok": True, "action": pl["action"]}),
            stderr="",
        )

    monkeypatch.setattr(
        "qone_plugin.adapters.mcad_commercial.creo_runner.subprocess.run",
        _fake_run,
    )

    server = create_server()
    for tool_name in ("creo_create_drawing", "creo_annotate_drawing", "creo_worker_control"):
        assert tool_name in server.tools

    r1 = server.tools["creo_create_drawing"](
        part_path=r"C:\Desktop\case.prt.2",
        drawing_name="case_dsize",
        format_path="wtpub://Windchill/Libraries/Standards/Formats/d_size.frm",
        save=True,
    )
    assert r1["ok"] is True
    assert r1["transport"] == "subprocess"
    assert seen_payloads[-1]["action"] == "create_drawing"
    assert seen_payloads[-1]["format_path"].startswith("wtpub://Windchill/")

    r2 = server.tools["creo_annotate_drawing"](
        model_name="case_dsize.drw",
        auto_from_layout=True,
        sheet_num=1,
        id_symbol_name="DIM_BALLOON",
        default_badge="SYM_CRITICAL",
    )
    assert r2["ok"] is True
    assert seen_payloads[-1]["action"] == "annotate_drawing"
    assert seen_payloads[-1]["auto_from_layout"] is True
    assert seen_payloads[-1]["associative"] is True
    assert seen_payloads[-1]["id_symbol_name"] == "DIM_BALLOON"
    assert seen_payloads[-1]["default_badge"] == "SYM_CRITICAL"

    r3 = server.tools["mcad_commercial_session"](
        suite="creo",
        action="place_symbol",
        model_name="case_dsize.drw",
        symbol_name="DIM_BALLOON",
        position=[100.0, 200.0],
        dim_id="101",
    )
    assert r3["ok"] is True
    assert seen_payloads[-1]["symbol_name"] == "DIM_BALLOON"
    assert seen_payloads[-1]["dim_id"] == "101"


def test_persistent_worker_http_auth_and_runner_routing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "test-secret-token"
    worker = _CreoWorkerServer(
        port=0,
        token=token,
        action_handler=lambda p: {"ok": True, "echo_action": p.get("action"), "worker": True},
    )
    httpd = worker.build_httpd()
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base_url = f"http://127.0.0.1:{worker.port}"
    try:
        with urllib.request.urlopen(f"{base_url}/health", timeout=3.0) as resp:
            assert resp.status == 200
            h = json.loads(resp.read().decode("utf-8"))
            assert h["ok"] is True

        bad_req = urllib.request.Request(
            f"{base_url}/action",
            data=json.dumps({"action": "session_info"}).encode("utf-8"),
            headers={"Content-Type": "application/json", TOKEN_HEADER: "wrong"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad_req, timeout=3.0)
        assert exc_info.value.code == 401

        monkeypatch.setenv("QONE_CREO_WORKER_URL", base_url)
        monkeypatch.setenv("QONE_CREO_WORKER_TOKEN", token)
        monkeypatch.setattr(
            "qone_plugin.adapters.mcad_commercial.creo_runner.probe_creo_environment",
            _ready_probe,
        )
        res = run_creo_action(action="windchill_info", timeout_s=5.0)
        assert res["ok"] is True
        assert res["worker"] is True
        assert res["echo_action"] == "windchill_info"
        assert res["transport"] == "persistent_worker"
    finally:
        httpd.shutdown()
        httpd.server_close()
        t.join(timeout=2.0)


def test_select_extreme_edges_for_view_picks_outer_straight_edges_and_arcs() -> None:
    edges = [
        # Outer left/right vertical straight edges (curve_type=2)
        {"id": 10, "curve_type": 2, "p0": (-37.0, -70.0, 0.0), "p1": (-37.0, 70.0, 0.0)},
        {"id": 11, "curve_type": 2, "p0": (37.0, -70.0, 0.0), "p1": (37.0, 70.0, 0.0)},
        # Inner vertical edge (must not beat outer silhouette)
        {"id": 12, "curve_type": 2, "p0": (-20.0, -40.0, 0.0), "p1": (-20.0, 40.0, 0.0)},
        # Outer bottom/top horizontal straight edges
        {"id": 20, "curve_type": 2, "p0": (-30.0, -76.0, 0.0), "p1": (30.0, -76.0, 0.0)},
        {"id": 21, "curve_type": 2, "p0": (-30.0, 76.0, 0.0), "p1": (30.0, 76.0, 0.0)},
        # Front/back thickness edges along Z (visible in right view)
        {"id": 30, "curve_type": 2, "p0": (37.0, -60.0, -7.5), "p1": (37.0, 60.0, -7.5)},
        {"id": 31, "curve_type": 2, "p0": (37.0, -60.0, 7.5), "p1": (37.0, 60.0, 7.5)},
        # Corner fillet arc (curve_type=4)
        {
            "id": 40,
            "curve_type": 4,
            "p0": (30.0, 76.0, 0.0),
            "p1": (37.0, 69.0, 0.0),
            "pm": (35.0, 74.0, 0.0),
            "center": (30.0, 69.0, 0.0),
            "radius": 7.0,
        },
        # Tiny inner arc (smaller prominence)
        {
            "id": 41,
            "curve_type": 4,
            "p0": (0.0, 0.0, 0.0),
            "p1": (1.0, 1.0, 0.0),
            "pm": (0.7, 0.7, 0.0),
            "center": (0.0, 1.0, 0.0),
            "radius": 1.0,
        },
    ]

    # Front view (identity matrix scaled by 1.5, shifted by (200, 300))
    mat_front = [
        [1.5, 0.0, 0.0, 200.0],
        [0.0, 1.5, 0.0, 300.0],
        [0.0, 0.0, 1.5, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    sel_front = select_extreme_edges_for_view(edges, mat_front)
    assert sel_front["horizontal_pair"]["left_edge_id"] == 10
    assert sel_front["horizontal_pair"]["right_edge_id"] == 11
    assert sel_front["vertical_pair"]["bottom_edge_id"] == 20
    assert sel_front["vertical_pair"]["top_edge_id"] == 21
    assert sel_front["arc_candidates"][0]["id"] == 40
    assert sel_front["arc_candidates"][0]["radius"] == 7.0

    # Right view (rotated 90 deg around Y so Z -> -X on sheet)
    mat_right = [
        [0.0, 0.0, -1.0, 400.0],
        [0.0, 1.0, 0.0, 300.0],
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    sel_right = select_extreme_edges_for_view(edges, mat_right)
    assert {
        sel_right["horizontal_pair"]["left_edge_id"],
        sel_right["horizontal_pair"]["right_edge_id"],
    } == {30, 31}

    # Curved-only fallback when no straight vertical edges exist
    curved_only = [
        {"id": 50, "curve_type": 5, "p0": (-10.0, 0.0, 0.0), "p1": (-10.0, 20.0, 0.0)},
        {"id": 51, "curve_type": 5, "p0": (15.0, 0.0, 0.0), "p1": (15.0, 20.0, 0.0)},
    ]
    sel_curved = select_extreme_edges_for_view(curved_only, mat_front)
    assert sel_curved["horizontal_pair"]["left_edge_id"] == 50
    assert sel_curved["horizontal_pair"]["right_edge_id"] == 51

