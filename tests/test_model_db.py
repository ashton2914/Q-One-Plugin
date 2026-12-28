"""Tests for read-only SQLite B-Rep ModelDbManager and MCP tool registration."""

from __future__ import annotations

import pytest

from qone_plugin.core.model_db import ModelDbManager
from qone_plugin.server import create_server


def _sample_snapshot() -> dict:
    return {
        "meta": {
            "model_name": "bracket_assembly",
            "revision": "A",
            "units": "mm",
        },
        "components": [
            {"comp_id": "c_base", "parent_id": None, "name": "base_plate", "occurrence_count": 1},
            {"comp_id": "c_arm", "parent_id": "c_base", "name": "support_arm", "occurrence_count": 1},
        ],
        "bodies": [
            {
                "body_id": "b_base",
                "comp_id": "c_base",
                "name": "base_plate_solid",
                "volume_mm3": 12000.0,
                "area_mm2": 4800.0,
                "min_x": 0.0,
                "min_y": 0.0,
                "min_z": 0.0,
                "max_x": 100.0,
                "max_y": 60.0,
                "max_z": 2.0,
            },
            {
                "body_id": "b_arm",
                "comp_id": "c_arm",
                "name": "support_arm_solid",
                "volume_mm3": 3500.0,
                "area_mm2": 1650.0,
                "min_x": 10.0,
                "min_y": 10.0,
                "min_z": 2.0,
                "max_x": 35.0,
                "max_y": 50.0,
                "max_z": 42.0,
            },
        ],
        "faces": [
            {
                "face_id": "f1",
                "body_id": "b_base",
                "surf_type": "PLANE",
                "area_mm2": 6000.0,
                "radius_mm": None,
                "diameter_mm": None,
            },
            {
                "face_id": "f2",
                "body_id": "b_arm",
                "surf_type": "CYLINDER",
                "area_mm2": 314.16,
                "radius_mm": 5.0,
                "diameter_mm": 10.0,
            },
        ],
        "parameters": [
            {"name": "plate_thickness", "value": 2.0, "expr": "2 mm", "unit": "mm", "comp_id": "c_base"},
            {"name": "arm_height", "value": 40.0, "expr": "40 mm", "unit": "mm", "comp_id": "c_arm"},
        ],
    }


def test_model_db_rejects_non_select_sql_and_queries_seeded_snapshot() -> None:
    db = ModelDbManager()
    db.load_snapshot(_sample_snapshot())

    schema = db.schema()
    for table in ("meta", "components", "bodies", "faces", "parameters", "bbox_index"):
        assert table in schema["tables"]

    assert schema["tables"]["bodies"]["row_count"] == 2
    assert schema["tables"]["bbox_index"]["row_count"] == 2

    res = db.query("SELECT body_id, name, volume_mm3 FROM bodies ORDER BY body_id")
    assert res["row_count"] == 2
    assert res["rows"][0]["body_id"] == "b_arm"
    assert res["rows"][1]["volume_mm3"] == pytest.approx(12000.0)

    cte_res = db.query(
        "WITH big_bodies AS (SELECT name, volume_mm3 FROM bodies WHERE volume_mm3 > 5000) "
        "SELECT name FROM big_bodies"
    )
    assert cte_res["row_count"] == 1
    assert cte_res["rows"][0]["name"] == "base_plate_solid"

    forbidden_statements = [
        "DELETE FROM bodies",
        "DROP TABLE bodies",
        "INSERT INTO meta (key, value) VALUES ('x', 'y')",
        "UPDATE bodies SET volume_mm3 = 0",
        "ALTER TABLE bodies ADD COLUMN extra TEXT",
        "PRAGMA writable_schema = ON",
        "ATTACH DATABASE ':memory:' AS evil",
        "SELECT * FROM bodies; DROP TABLE bodies",
        "WITH x AS (SELECT 1) DELETE FROM bodies",
    ]
    for bad_sql in forbidden_statements:
        with pytest.raises(ValueError):
            db.query(bad_sql)


def test_model_db_baseline_diff_flags_out_of_scope_volume_or_bbox_shift() -> None:
    db = ModelDbManager()
    db.load_snapshot(_sample_snapshot())
    pin_info = db.pin_baseline()
    assert pin_info["pinned"] is True
    assert pin_info["body_count"] == 2

    # Case 1: Only the declared in-scope body changes -> passed=True
    in_scope_update = _sample_snapshot()
    in_scope_update["bodies"][1]["volume_mm3"] = 3800.0
    db.load_snapshot(in_scope_update)

    ok_diff = db.diff(declared_scope=["support_arm"])
    assert ok_diff["has_changes"] is True
    assert ok_diff["has_out_of_scope_changes"] is False
    assert ok_diff["passed"] is True
    assert ok_diff["out_of_scope_changes"] == []
    assert "b_base" in ok_diff["unchanged"]

    # Case 2: Out-of-scope base_plate also shifts bbox and changes volume -> flagged
    out_of_scope_update = _sample_snapshot()
    out_of_scope_update["bodies"][0]["volume_mm3"] = 13500.0
    out_of_scope_update["bodies"][0]["max_x"] = 112.0
    out_of_scope_update["bodies"][1]["volume_mm3"] = 3800.0
    db.load_snapshot(out_of_scope_update)

    flagged_diff = db.diff(declared_scope=["support_arm"])
    assert flagged_diff["has_changes"] is True
    assert flagged_diff["has_out_of_scope_changes"] is True
    assert flagged_diff["passed"] is False
    assert len(flagged_diff["out_of_scope_changes"]) == 1

    violation = flagged_diff["out_of_scope_changes"][0]
    assert violation["entity_id"] == "b_base"
    assert "volume_changed" in violation["change_kinds"]
    assert "bbox_shifted" in violation["change_kinds"]


def _get_registered_tool(server: object, name: str):
    if hasattr(server, "tools"):
        return server.tools[name]
    return server._tool_manager._tools[name].fn


def test_server_registers_qone_query_model_db_tool() -> None:
    db = ModelDbManager()
    db.load_snapshot(_sample_snapshot())
    server = create_server(model_db=db)
    query_fn = _get_registered_tool(server, "qone_query_model_db")

    res = query_fn(action="query", sql="SELECT name FROM components ORDER BY comp_id")
    assert res["ok"] is True
    assert res["row_count"] == 2

    rejected = query_fn(action="query", sql="DELETE FROM components")
    assert rejected["ok"] is False
    assert rejected["error"] == "read_only_sql_violation"

    # Also verify pin_baseline and diff via MCP tool
    pin_res = query_fn(action="pin_baseline")
    assert pin_res["ok"] is True
    assert pin_res["pinned"] is True

    diff_res = query_fn(action="diff", declared_scope=["support_arm"])
    assert diff_res["ok"] is True
    assert diff_res["passed"] is True

    # Invalid table SQL returns structured error and keeps DB writable for next load_snapshot
    err_res = query_fn(action="query", sql="SELECT * FROM nonexistent_table")
    assert err_res["ok"] is False
    assert err_res["error"] == "query_failed"
    reload_res = query_fn(action="load_snapshot", snapshot=_sample_snapshot())
    assert reload_res["ok"] is True


def test_model_db_diff_tracks_components_faces_and_none_transitions() -> None:
    db = ModelDbManager()
    base = _sample_snapshot()
    base["bodies"][0]["min_x"] = None
    db.load_snapshot(base)
    db.pin_baseline()

    updated = _sample_snapshot()
    # In-scope component occurrence & transform edit
    updated["components"][1]["occurrence_count"] = 2
    updated["components"][1]["transform"] = [1, 0, 0, 10]
    # In-scope face added
    updated["faces"].append(
        {
            "face_id": "f3",
            "body_id": "b_arm",
            "surf_type": "PLANE",
            "area_mm2": 120.0,
            "radius_mm": None,
            "diameter_mm": None,
        }
    )
    # Out-of-scope face None -> numeric radius transition on f1 (belongs to b_base)
    updated["faces"][0]["radius_mm"] = 12.5
    # Out-of-scope body None -> numeric bbox transition on b_base
    updated["bodies"][0]["min_x"] = 0.0
    db.load_snapshot(updated)

    diff_res = db.diff(declared_scope=["support_arm"])
    assert diff_res["has_changes"] is True
    assert diff_res["has_out_of_scope_changes"] is True
    assert diff_res["passed"] is False

    by_id = {(c["entity_type"], c["entity_id"]): c for c in diff_res["changes"]}
    assert ("component", "c_arm") in by_id
    assert by_id[("component", "c_arm")]["in_scope"] is True
    assert "occurrence_count_changed" in by_id[("component", "c_arm")]["change_kinds"]
    assert "transform_changed" in by_id[("component", "c_arm")]["change_kinds"]

    assert ("face", "f3") in by_id
    assert by_id[("face", "f3")]["in_scope"] is True
    assert by_id[("face", "f3")]["change_kinds"] == ["added"]

    assert ("face", "f1") in by_id
    assert by_id[("face", "f1")]["in_scope"] is False
    assert "radius_changed" in by_id[("face", "f1")]["change_kinds"]

    assert ("body", "b_base") in by_id
    assert by_id[("body", "b_base")]["in_scope"] is False
    assert "bbox_shifted" in by_id[("body", "b_base")]["change_kinds"]


def test_model_db_concurrent_queries_and_writes_are_thread_safe() -> None:
    import concurrent.futures

    db = ModelDbManager()
    db.load_snapshot(_sample_snapshot())
    db.pin_baseline()

    def _worker(idx: int) -> None:
        if idx % 3 == 0:
            snap = _sample_snapshot()
            snap["meta"]["iteration"] = str(idx)
            db.load_snapshot(snap)
        elif idx % 3 == 1:
            res = db.query("SELECT body_id, volume_mm3 FROM bodies")
            assert res["row_count"] == 2
        else:
            diff_res = db.diff(declared_scope=["support_arm"])
            assert diff_res["passed"] is True

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_worker, i) for i in range(48)]
        for fut in futures:
            fut.result()
