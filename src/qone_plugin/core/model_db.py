"""Read-only SQLite B-Rep model database snapshot, query engine, and baseline diffing."""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

MAX_QUERY_ROWS = 500
DEFAULT_QUERY_ROWS = 200

FORBIDDEN_SQL_KEYWORDS: frozenset[str] = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "DROP",
        "ALTER",
        "CREATE",
        "REPLACE",
        "ATTACH",
        "DETACH",
        "PRAGMA",
        "VACUUM",
        "REINDEX",
        "BEGIN",
        "COMMIT",
        "ROLLBACK",
        "SAVEPOINT",
        "RELEASE",
        "ANALYZE",
    }
)

_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS components (
    comp_id TEXT PRIMARY KEY,
    parent_id TEXT,
    name TEXT NOT NULL,
    occurrence_count INTEGER NOT NULL DEFAULT 1,
    transform_json TEXT
);

CREATE TABLE IF NOT EXISTS bodies (
    body_id TEXT PRIMARY KEY,
    comp_id TEXT,
    name TEXT NOT NULL,
    volume_mm3 REAL,
    area_mm2 REAL,
    min_x REAL,
    min_y REAL,
    min_z REAL,
    max_x REAL,
    max_y REAL,
    max_z REAL
);

CREATE TABLE IF NOT EXISTS faces (
    face_id TEXT PRIMARY KEY,
    body_id TEXT NOT NULL,
    surf_type TEXT,
    area_mm2 REAL,
    radius_mm REAL,
    diameter_mm REAL,
    center_x REAL,
    center_y REAL,
    center_z REAL
);

CREATE TABLE IF NOT EXISTS parameters (
    name TEXT PRIMARY KEY,
    value REAL,
    expr TEXT,
    unit TEXT,
    comp_id TEXT
);

CREATE TABLE IF NOT EXISTS bbox_index (
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    name TEXT NOT NULL,
    min_x REAL,
    min_y REAL,
    min_z REAL,
    max_x REAL,
    max_y REAL,
    max_z REAL,
    PRIMARY KEY (entity_type, entity_id)
);
"""

_TABLES: tuple[str, ...] = (
    "meta",
    "components",
    "bodies",
    "faces",
    "parameters",
    "bbox_index",
)


class ReadOnlyQueryError(ValueError):
    """Raised when a SQL query violates the strict read-only SELECT policy."""


def _tokenize_sql_outside_literals(sql: str) -> list[str]:
    """Extract uppercase SQL keywords/identifiers and semicolons outside literals and comments."""
    tokens: list[str] = []
    n = len(sql)
    i = 0

    while i < n:
        ch = sql[i]

        if ch.isspace():
            i += 1
            continue

        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            newline_idx = sql.find("\n", i + 2)
            i = n if newline_idx == -1 else newline_idx + 1
            continue

        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end_idx = sql.find("*/", i + 2)
            if end_idx == -1:
                raise ReadOnlyQueryError("Unterminated SQL block comment.")
            i = end_idx + 2
            continue

        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            closed = False
            while i < n:
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise ReadOnlyQueryError("Unterminated SQL quoted literal or identifier.")
            tokens.append("<LITERAL>")
            continue

        if ch == "[":
            end_idx = sql.find("]", i + 1)
            if end_idx == -1:
                raise ReadOnlyQueryError("Unterminated SQL bracketed identifier.")
            i = end_idx + 1
            tokens.append("<IDENT>")
            continue

        if ch == ";":
            tokens.append(";")
            i += 1
            continue

        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            tokens.append(sql[start:i].upper())
            continue

        i += 1

    return tokens


def validate_read_only_sql(sql: str) -> str:
    """Validate that SQL is a single read-only SELECT (or WITH ... SELECT) statement."""
    if not isinstance(sql, str) or not sql.strip():
        raise ReadOnlyQueryError("SQL query must be a non-empty string.")

    tokens = _tokenize_sql_outside_literals(sql)
    if not tokens:
        raise ReadOnlyQueryError("SQL query contains no executable statement.")

    if ";" in tokens[:-1]:
        raise ReadOnlyQueryError("Multiple SQL statements are not permitted.")
    if tokens[-1] == ";":
        tokens = tokens[:-1]
        if not tokens:
            raise ReadOnlyQueryError("SQL query contains no executable statement.")

    first_tok = tokens[0]
    if first_tok not in ("SELECT", "WITH"):
        raise ReadOnlyQueryError(
            f"Only SELECT (or WITH ... SELECT) queries are permitted; got {first_tok!r}."
        )

    if first_tok == "WITH" and "SELECT" not in tokens[1:]:
        raise ReadOnlyQueryError("WITH query must contain a SELECT statement.")

    for tok in tokens:
        if tok in FORBIDDEN_SQL_KEYWORDS:
            raise ReadOnlyQueryError(f"Forbidden SQL keyword {tok!r} in read-only query.")

    return sql.strip().rstrip(";").strip()


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    return float(val)


def _bbox_tuple(row: dict[str, Any]) -> tuple[float | None, ...]:
    return (
        _to_float(row.get("min_x")),
        _to_float(row.get("min_y")),
        _to_float(row.get("min_z")),
        _to_float(row.get("max_x")),
        _to_float(row.get("max_y")),
        _to_float(row.get("max_z")),
    )


def _numeric_changed(
    base_val: Any,
    curr_val: Any,
    *,
    abs_tol: float | None = None,
    rel_pct_tol: float | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Detect numeric changes including None <-> numeric transitions."""
    if base_val is None and curr_val is None:
        return False, {}
    if (base_val is None) != (curr_val is None):
        return True, {
            "transition": "null_to_numeric" if base_val is None else "numeric_to_null",
            "previous": base_val,
            "new": curr_val,
        }

    b_num = float(base_val)
    c_num = float(curr_val)
    delta = c_num - b_num

    if rel_pct_tol is not None:
        pct = abs(delta) / max(abs(b_num), 1e-9) * 100.0
        changed = (abs(b_num) <= 1e-9 and abs(delta) > 1e-9) or pct > rel_pct_tol
        if changed:
            return True, {"delta": delta, "delta_pct": round(pct, 4)}
        return False, {}

    tol = 1e-9 if abs_tol is None else abs_tol
    if abs(delta) > tol:
        return True, {"delta": delta}
    return False, {}


class ModelDbManager:
    """Thread-safe SQLite snapshot store for B-Rep assemblies with read-only SQL & diffing."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._db_path = str(db_path) if db_path is not None else ":memory:"
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._baseline: dict[str, Any] | None = None
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            with self._conn:
                self._conn.executescript(_SCHEMA_DDL)

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    def load_snapshot(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        """Replace all snapshot tables with data from a structured dictionary."""
        meta_raw = snapshot.get("meta") or {}
        if isinstance(meta_raw, dict):
            meta_rows = [(str(k), None if v is None else str(v)) for k, v in meta_raw.items()]
        else:
            meta_rows = [
                (str(item["key"]), None if item.get("value") is None else str(item["value"]))
                for item in meta_raw
            ]

        components = list(snapshot.get("components") or [])
        bodies = list(snapshot.get("bodies") or [])
        faces = list(snapshot.get("faces") or [])
        parameters = list(snapshot.get("parameters") or [])
        bbox_entries = snapshot.get("bbox_index")

        if bbox_entries is None:
            bbox_rows: list[tuple[Any, ...]] = []
            for body in bodies:
                coords = _bbox_tuple(body)
                if any(c is not None for c in coords):
                    bbox_rows.append(
                        (
                            "body",
                            str(body["body_id"]),
                            str(body.get("name") or body["body_id"]),
                            *coords,
                        )
                    )
        else:
            bbox_rows = [
                (
                    str(item["entity_type"]),
                    str(item["entity_id"]),
                    str(item.get("name") or item["entity_id"]),
                    *_bbox_tuple(item),
                )
                for item in bbox_entries
            ]

        with self._lock:
            with self._conn:
                for table in _TABLES:
                    self._conn.execute(f"DELETE FROM {table}")

                if meta_rows:
                    self._conn.executemany(
                        "INSERT INTO meta (key, value) VALUES (?, ?)",
                        meta_rows,
                    )

                if components:
                    self._conn.executemany(
                        "INSERT INTO components (comp_id, parent_id, name, occurrence_count, transform_json) "
                        "VALUES (?, ?, ?, ?, ?)",
                        [
                            (
                                str(c["comp_id"]),
                                None if c.get("parent_id") is None else str(c["parent_id"]),
                                str(c.get("name") or c["comp_id"]),
                                int(c.get("occurrence_count", 1)),
                                (
                                    json.dumps(c["transform"])
                                    if "transform" in c and c["transform"] is not None
                                    else c.get("transform_json")
                                ),
                            )
                            for c in components
                        ],
                    )

                if bodies:
                    self._conn.executemany(
                        "INSERT INTO bodies "
                        "(body_id, comp_id, name, volume_mm3, area_mm2, min_x, min_y, min_z, max_x, max_y, max_z) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [
                            (
                                str(b["body_id"]),
                                None if b.get("comp_id") is None else str(b["comp_id"]),
                                str(b.get("name") or b["body_id"]),
                                _to_float(b.get("volume_mm3")),
                                _to_float(b.get("area_mm2")),
                                _to_float(b.get("min_x")),
                                _to_float(b.get("min_y")),
                                _to_float(b.get("min_z")),
                                _to_float(b.get("max_x")),
                                _to_float(b.get("max_y")),
                                _to_float(b.get("max_z")),
                            )
                            for b in bodies
                        ],
                    )

                if faces:
                    self._conn.executemany(
                        "INSERT INTO faces "
                        "(face_id, body_id, surf_type, area_mm2, radius_mm, diameter_mm, center_x, center_y, center_z) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [
                            (
                                str(f["face_id"]),
                                str(f["body_id"]),
                                f.get("surf_type"),
                                _to_float(f.get("area_mm2")),
                                _to_float(f.get("radius_mm")),
                                _to_float(f.get("diameter_mm")),
                                _to_float(f.get("center_x")),
                                _to_float(f.get("center_y")),
                                _to_float(f.get("center_z")),
                            )
                            for f in faces
                        ],
                    )

                if parameters:
                    self._conn.executemany(
                        "INSERT INTO parameters (name, value, expr, unit, comp_id) VALUES (?, ?, ?, ?, ?)",
                        [
                            (
                                str(p["name"]),
                                _to_float(p.get("value")),
                                p.get("expr"),
                                p.get("unit"),
                                None if p.get("comp_id") is None else str(p["comp_id"]),
                            )
                            for p in parameters
                        ],
                    )

                if bbox_rows:
                    self._conn.executemany(
                        "INSERT INTO bbox_index "
                        "(entity_type, entity_id, name, min_x, min_y, min_z, max_x, max_y, max_z) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        bbox_rows,
                    )

            return self.schema()

    def schema(self) -> dict[str, Any]:
        """Return table columns and row counts for the current snapshot."""
        with self._lock:
            tables: dict[str, Any] = {}
            for table in _TABLES:
                col_rows = self._conn.execute(f"PRAGMA table_info({table})").fetchall()
                count_row = self._conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
                tables[table] = {
                    "columns": [str(row["name"]) for row in col_rows],
                    "row_count": int(count_row["cnt"]) if count_row is not None else 0,
                }
            return {"tables": tables}

    def query(self, sql: str, max_rows: int = DEFAULT_QUERY_ROWS) -> dict[str, Any]:
        """Execute a strictly read-only SELECT query against the SQLite snapshot."""
        clean_sql = validate_read_only_sql(sql)
        limit = max(1, min(int(max_rows), MAX_QUERY_ROWS))

        with self._lock:
            self._conn.execute("PRAGMA query_only = ON")
            try:
                cursor = self._conn.execute(clean_sql)
                columns = [desc[0] for desc in (cursor.description or [])]
                fetched = cursor.fetchmany(limit + 1)
                truncated = len(fetched) > limit
                if truncated:
                    fetched = fetched[:limit]
                rows = [{col: row[idx] for idx, col in enumerate(columns)} for row in fetched]
            finally:
                self._conn.execute("PRAGMA query_only = OFF")

        return {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
        }

    def _export_state(self) -> dict[str, Any]:
        """Export current snapshot tables as normalized Python dicts (caller must hold _lock)."""
        return {
            "meta": {
                str(r["key"]): r["value"]
                for r in self._conn.execute("SELECT key, value FROM meta ORDER BY key").fetchall()
            },
            "components": [
                dict(r)
                for r in self._conn.execute(
                    "SELECT comp_id, parent_id, name, occurrence_count, transform_json FROM components ORDER BY comp_id"
                ).fetchall()
            ],
            "bodies": [
                dict(r)
                for r in self._conn.execute(
                    "SELECT body_id, comp_id, name, volume_mm3, area_mm2, "
                    "min_x, min_y, min_z, max_x, max_y, max_z FROM bodies ORDER BY body_id"
                ).fetchall()
            ],
            "faces": [
                dict(r)
                for r in self._conn.execute(
                    "SELECT face_id, body_id, surf_type, area_mm2, radius_mm, diameter_mm, "
                    "center_x, center_y, center_z FROM faces ORDER BY face_id"
                ).fetchall()
            ],
            "parameters": [
                dict(r)
                for r in self._conn.execute(
                    "SELECT name, value, expr, unit, comp_id FROM parameters ORDER BY name"
                ).fetchall()
            ],
        }

    def pin_baseline(self) -> dict[str, Any]:
        """Pin the current model snapshot as the baseline for subsequent diff() calls."""
        with self._lock:
            state = self._export_state()
            self._baseline = copy.deepcopy(state)
            return {
                "pinned": True,
                "component_count": len(state["components"]),
                "body_count": len(state["bodies"]),
                "face_count": len(state["faces"]),
                "parameter_count": len(state["parameters"]),
            }

    def diff(
        self,
        declared_scope: list[str] | tuple[str, ...] | set[str] | None = None,
        position_tolerance_mm: float = 0.05,
        shape_tolerance_pct: float = 1.0,
    ) -> dict[str, Any]:
        """Compare the current snapshot against the pinned baseline and flag out-of-scope edits."""
        with self._lock:
            if self._baseline is None:
                raise ValueError("No baseline pinned; call pin_baseline() first.")

            baseline = copy.deepcopy(self._baseline)
            current = self._export_state()

        scope_set = {str(item).strip() for item in (declared_scope or []) if str(item).strip()}

        base_comps = {c["comp_id"]: c for c in baseline["components"]}
        curr_comps = {c["comp_id"]: c for c in current["components"]}

        base_bodies = {b["body_id"]: b for b in baseline["bodies"]}
        curr_bodies = {b["body_id"]: b for b in current["bodies"]}

        base_faces = {f["face_id"]: f for f in baseline["faces"]}
        curr_faces = {f["face_id"]: f for f in current["faces"]}

        def _comp_candidates(comp_id: str | None) -> set[str]:
            out: set[str] = set()
            if not comp_id:
                return out
            cid = str(comp_id)
            out.add(cid)
            for comp_map in (base_comps, curr_comps):
                comp = comp_map.get(cid)
                if comp and comp.get("name"):
                    out.add(str(comp["name"]))
            return out

        def _body_in_scope(body_row: dict[str, Any], other_row: dict[str, Any] | None = None) -> bool:
            candidates: set[str] = set()
            for row in (body_row, other_row):
                if not row:
                    continue
                if row.get("body_id"):
                    candidates.add(str(row["body_id"]))
                if row.get("name"):
                    candidates.add(str(row["name"]))
                candidates.update(_comp_candidates(row.get("comp_id")))
            return bool(candidates & scope_set)

        def _face_in_scope(face_row: dict[str, Any], other_row: dict[str, Any] | None = None) -> bool:
            candidates: set[str] = set()
            for row in (face_row, other_row):
                if not row:
                    continue
                if row.get("face_id"):
                    candidates.add(str(row["face_id"]))
                body_id = row.get("body_id")
                if body_id:
                    bid = str(body_id)
                    candidates.add(bid)
                    for body_map in (base_bodies, curr_bodies):
                        body = body_map.get(bid)
                        if body:
                            if body.get("name"):
                                candidates.add(str(body["name"]))
                            candidates.update(_comp_candidates(body.get("comp_id")))
            return bool(candidates & scope_set)

        changes: list[dict[str, Any]] = []
        unchanged: list[str] = []

        # 1. Diff components
        added_components = 0
        removed_components = 0
        modified_components = 0
        for comp_id in sorted(set(base_comps) | set(curr_comps)):
            bc = base_comps.get(comp_id)
            cc = curr_comps.get(comp_id)
            comp_candidates = _comp_candidates(comp_id)
            in_scope = bool(comp_candidates & scope_set)

            if bc is None and cc is not None:
                added_components += 1
                changes.append(
                    {
                        "entity_type": "component",
                        "entity_id": comp_id,
                        "name": cc["name"],
                        "comp_id": comp_id,
                        "change_kinds": ["added"],
                        "in_scope": in_scope,
                        "details": {"occurrence_count": cc.get("occurrence_count")},
                    }
                )
                continue

            if cc is None and bc is not None:
                removed_components += 1
                changes.append(
                    {
                        "entity_type": "component",
                        "entity_id": comp_id,
                        "name": bc["name"],
                        "comp_id": comp_id,
                        "change_kinds": ["removed"],
                        "in_scope": in_scope,
                        "details": {"occurrence_count": bc.get("occurrence_count")},
                    }
                )
                continue

            assert bc is not None and cc is not None
            comp_kinds: list[str] = []
            comp_details: dict[str, Any] = {}
            if bc.get("name") != cc.get("name"):
                comp_kinds.append("renamed")
                comp_details["previous_name"] = bc.get("name")
            if bc.get("parent_id") != cc.get("parent_id"):
                comp_kinds.append("parent_changed")
                comp_details["previous_parent_id"] = bc.get("parent_id")
                comp_details["new_parent_id"] = cc.get("parent_id")
            if bc.get("occurrence_count") != cc.get("occurrence_count"):
                comp_kinds.append("occurrence_count_changed")
                comp_details["previous_occurrence_count"] = bc.get("occurrence_count")
                comp_details["new_occurrence_count"] = cc.get("occurrence_count")
            if bc.get("transform_json") != cc.get("transform_json"):
                comp_kinds.append("transform_changed")
                comp_details["previous_transform_json"] = bc.get("transform_json")
                comp_details["new_transform_json"] = cc.get("transform_json")

            if comp_kinds:
                modified_components += 1
                changes.append(
                    {
                        "entity_type": "component",
                        "entity_id": comp_id,
                        "name": cc["name"],
                        "comp_id": comp_id,
                        "change_kinds": comp_kinds,
                        "in_scope": in_scope,
                        "details": comp_details,
                    }
                )

        # 2. Diff bodies
        added_bodies = 0
        removed_bodies = 0
        modified_bodies = 0
        for body_id in sorted(set(base_bodies) | set(curr_bodies)):
            base_b = base_bodies.get(body_id)
            curr_b = curr_bodies.get(body_id)

            if base_b is None and curr_b is not None:
                added_bodies += 1
                changes.append(
                    {
                        "entity_type": "body",
                        "entity_id": body_id,
                        "name": curr_b["name"],
                        "comp_id": curr_b.get("comp_id"),
                        "change_kinds": ["added"],
                        "in_scope": _body_in_scope(curr_b),
                        "details": {"volume_mm3": curr_b.get("volume_mm3")},
                    }
                )
                continue

            if curr_b is None and base_b is not None:
                removed_bodies += 1
                changes.append(
                    {
                        "entity_type": "body",
                        "entity_id": body_id,
                        "name": base_b["name"],
                        "comp_id": base_b.get("comp_id"),
                        "change_kinds": ["removed"],
                        "in_scope": _body_in_scope(base_b),
                        "details": {"volume_mm3": base_b.get("volume_mm3")},
                    }
                )
                continue

            assert base_b is not None and curr_b is not None
            change_kinds: list[str] = []
            details: dict[str, Any] = {}

            vol_changed, vol_info = _numeric_changed(
                base_b.get("volume_mm3"),
                curr_b.get("volume_mm3"),
                rel_pct_tol=shape_tolerance_pct,
            )
            if vol_changed:
                change_kinds.append("volume_changed")
                if "delta" in vol_info:
                    details["volume_delta_mm3"] = vol_info["delta"]
                    details["volume_delta_pct"] = vol_info["delta_pct"]
                else:
                    details["volume_transition"] = vol_info

            area_changed, area_info = _numeric_changed(
                base_b.get("area_mm2"),
                curr_b.get("area_mm2"),
                rel_pct_tol=shape_tolerance_pct,
            )
            if area_changed:
                change_kinds.append("area_changed")
                if "delta" in area_info:
                    details["area_delta_mm2"] = area_info["delta"]
                    details["area_delta_pct"] = area_info["delta_pct"]
                else:
                    details["area_transition"] = area_info

            bbox_axes = ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z")
            axis_deltas: dict[str, Any] = {}
            max_shift = 0.0
            for axis in bbox_axes:
                axis_changed, axis_info = _numeric_changed(
                    base_b.get(axis),
                    curr_b.get(axis),
                    abs_tol=position_tolerance_mm,
                )
                if axis_changed:
                    if "delta" in axis_info:
                        axis_deltas[axis] = axis_info["delta"]
                        max_shift = max(max_shift, abs(float(axis_info["delta"])))
                    else:
                        axis_deltas[axis] = axis_info
            if axis_deltas:
                change_kinds.append("bbox_shifted")
                details["max_bbox_shift_mm"] = round(max_shift, 6)
                details["bbox_deltas_mm"] = axis_deltas

            if base_b.get("name") != curr_b.get("name"):
                change_kinds.append("renamed")
                details["previous_name"] = base_b.get("name")

            if base_b.get("comp_id") != curr_b.get("comp_id"):
                change_kinds.append("component_reassigned")
                details["previous_comp_id"] = base_b.get("comp_id")

            if change_kinds:
                modified_bodies += 1
                changes.append(
                    {
                        "entity_type": "body",
                        "entity_id": body_id,
                        "name": curr_b["name"],
                        "comp_id": curr_b.get("comp_id"),
                        "change_kinds": change_kinds,
                        "in_scope": _body_in_scope(curr_b, base_b),
                        "details": details,
                    }
                )
            else:
                unchanged.append(body_id)

        # 3. Diff faces
        added_faces = 0
        removed_faces = 0
        modified_faces = 0
        for face_id in sorted(set(base_faces) | set(curr_faces)):
            bf = base_faces.get(face_id)
            cf = curr_faces.get(face_id)

            if bf is None and cf is not None:
                added_faces += 1
                changes.append(
                    {
                        "entity_type": "face",
                        "entity_id": face_id,
                        "name": face_id,
                        "body_id": cf.get("body_id"),
                        "change_kinds": ["added"],
                        "in_scope": _face_in_scope(cf),
                        "details": {"surf_type": cf.get("surf_type"), "area_mm2": cf.get("area_mm2")},
                    }
                )
                continue

            if cf is None and bf is not None:
                removed_faces += 1
                changes.append(
                    {
                        "entity_type": "face",
                        "entity_id": face_id,
                        "name": face_id,
                        "body_id": bf.get("body_id"),
                        "change_kinds": ["removed"],
                        "in_scope": _face_in_scope(bf),
                        "details": {"surf_type": bf.get("surf_type"), "area_mm2": bf.get("area_mm2")},
                    }
                )
                continue

            assert bf is not None and cf is not None
            face_kinds: list[str] = []
            face_details: dict[str, Any] = {}

            if bf.get("body_id") != cf.get("body_id"):
                face_kinds.append("body_reassigned")
                face_details["previous_body_id"] = bf.get("body_id")

            if bf.get("surf_type") != cf.get("surf_type"):
                face_kinds.append("surf_type_changed")
                face_details["previous_surf_type"] = bf.get("surf_type")
                face_details["new_surf_type"] = cf.get("surf_type")

            f_area_changed, f_area_info = _numeric_changed(
                bf.get("area_mm2"),
                cf.get("area_mm2"),
                rel_pct_tol=shape_tolerance_pct,
            )
            if f_area_changed:
                face_kinds.append("area_changed")
                face_details["area"] = f_area_info

            f_rad_changed, f_rad_info = _numeric_changed(
                bf.get("radius_mm"),
                cf.get("radius_mm"),
                abs_tol=position_tolerance_mm,
            )
            if f_rad_changed:
                face_kinds.append("radius_changed")
                face_details["radius"] = f_rad_info

            f_diam_changed, f_diam_info = _numeric_changed(
                bf.get("diameter_mm"),
                cf.get("diameter_mm"),
                abs_tol=position_tolerance_mm,
            )
            if f_diam_changed:
                face_kinds.append("diameter_changed")
                face_details["diameter"] = f_diam_info

            if face_kinds:
                modified_faces += 1
                changes.append(
                    {
                        "entity_type": "face",
                        "entity_id": face_id,
                        "name": face_id,
                        "body_id": cf.get("body_id"),
                        "change_kinds": face_kinds,
                        "in_scope": _face_in_scope(cf, bf),
                        "details": face_details,
                    }
                )

        # 4. Diff parameters
        base_params = {p["name"]: p for p in baseline["parameters"]}
        curr_params = {p["name"]: p for p in current["parameters"]}
        for pname in sorted(set(base_params) | set(curr_params)):
            bp = base_params.get(pname)
            cp = curr_params.get(pname)
            candidates = {pname}
            for p_row in (bp, cp):
                if p_row and p_row.get("comp_id"):
                    candidates.update(_comp_candidates(p_row["comp_id"]))
            in_scope = bool(candidates & scope_set)

            if bp is None and cp is not None:
                changes.append(
                    {
                        "entity_type": "parameter",
                        "entity_id": pname,
                        "name": pname,
                        "comp_id": cp.get("comp_id"),
                        "change_kinds": ["added"],
                        "in_scope": in_scope,
                        "details": {"value": cp.get("value")},
                    }
                )
            elif cp is None and bp is not None:
                changes.append(
                    {
                        "entity_type": "parameter",
                        "entity_id": pname,
                        "name": pname,
                        "comp_id": bp.get("comp_id"),
                        "change_kinds": ["removed"],
                        "in_scope": in_scope,
                        "details": {"value": bp.get("value")},
                    }
                )
            elif bp is not None and cp is not None:
                param_changed, _ = _numeric_changed(bp.get("value"), cp.get("value"))
                if param_changed:
                    changes.append(
                        {
                            "entity_type": "parameter",
                            "entity_id": pname,
                            "name": pname,
                            "comp_id": cp.get("comp_id"),
                            "change_kinds": ["value_changed"],
                            "in_scope": in_scope,
                            "details": {"previous_value": bp.get("value"), "new_value": cp.get("value")},
                        }
                    )

        out_of_scope_changes = [c for c in changes if not c["in_scope"]]
        return {
            "has_changes": bool(changes),
            "has_out_of_scope_changes": bool(out_of_scope_changes),
            "passed": not bool(out_of_scope_changes),
            "declared_scope": sorted(scope_set),
            "tolerances": {
                "position_tolerance_mm": position_tolerance_mm,
                "shape_tolerance_pct": shape_tolerance_pct,
            },
            "summary": {
                "added_components": added_components,
                "removed_components": removed_components,
                "modified_components": modified_components,
                "added_bodies": added_bodies,
                "removed_bodies": removed_bodies,
                "modified_bodies": modified_bodies,
                "unchanged_bodies": len(unchanged),
                "added_faces": added_faces,
                "removed_faces": removed_faces,
                "modified_faces": modified_faces,
                "out_of_scope_count": len(out_of_scope_changes),
            },
            "changes": changes,
            "out_of_scope_changes": out_of_scope_changes,
            "unchanged": unchanged,
        }
