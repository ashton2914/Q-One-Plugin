"""2D orthographic projection DXF and vector PDF 1.4 generator."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from qone_plugin.core.qone_bridge import QOneBridge
from qone_plugin.core.step_checker import check_step_file

DEFAULT_VIEWS: tuple[str, ...] = ("front", "top", "right", "iso")


def _resolve_dimensions(
    bbox: dict[str, float] | None,
    step_path: str | Path | None,
) -> tuple[float, float, float, str]:
    """Resolve (dx, dy, dz, source) model extents in mm from explicit bbox, STEP, or fallback."""
    if bbox is not None:
        if all(k in bbox for k in ("min_x", "max_x", "min_y", "max_y", "min_z", "max_z")):
            dx = max(1.0, abs(float(bbox["max_x"]) - float(bbox["min_x"])))
            dy = max(1.0, abs(float(bbox["max_y"]) - float(bbox["min_y"])))
            dz = max(1.0, abs(float(bbox["max_z"]) - float(bbox["min_z"])))
            return (dx, dy, dz, "explicit_bbox")
        if all(k in bbox for k in ("dx", "dy", "dz")):
            return (
                max(1.0, float(bbox["dx"])),
                max(1.0, float(bbox["dy"])),
                max(1.0, float(bbox["dz"])),
                "explicit_bbox",
            )

    if step_path is not None:
        step_file = Path(step_path)
        if not step_file.is_file():
            raise ValueError(f"STEP file not found: {step_path}")
        res = check_step_file(step_file)
        if res.bbox is None:
            raise ValueError(f"Unable to read bounding box from STEP file: {step_path}")
        dx, dy, dz, _ = _resolve_dimensions(res.bbox, None)
        return (dx, dy, dz, "step")

    return (100.0, 60.0, 40.0, "fallback")


def _compute_view_segments(
    dx: float,
    dy: float,
    dz: float,
    views: list[str],
) -> tuple[list[tuple[float, float, float, float, str]], list[tuple[float, float, str]]]:
    """Compute 2D line segments (x1, y1, x2, y2, layer) and labels in sheet mm (A3 420x297)."""
    segments: list[tuple[float, float, float, float, str]] = []
    labels: list[tuple[float, float, str]] = []

    def _add_rect(x: float, y: float, w: float, h: float, layer: str = "VISIBLE") -> None:
        segments.append((x, y, x + w, y, layer))
        segments.append((x + w, y, x + w, y + h, layer))
        segments.append((x + w, y + h, x, y + h, layer))
        segments.append((x, y + h, x, y, layer))

    # Sheet border (420 x 297 mm with 10 mm margin)
    _add_rect(10.0, 10.0, 400.0, 277.0, "TITLEBLOCK")
    # Title block bottom-right (140 x 40 mm)
    _add_rect(270.0, 10.0, 140.0, 40.0, "TITLEBLOCK")
    segments.append((270.0, 25.0, 410.0, 25.0, "TITLEBLOCK"))

    max_extent = max(dx, dy, dz, 1.0)
    scale = min(1.0, 90.0 / max_extent)
    sx, sy, sz = dx * scale, dy * scale, dz * scale

    if "front" in views:
        fx, fy = 40.0, 165.0
        _add_rect(fx, fy, sx, sz, "VISIBLE")
        labels.append((fx, fy - 7.0, f"FRONT ({dx:.1f} x {dz:.1f} mm)"))

    if "top" in views:
        tx, ty = 40.0, 65.0
        _add_rect(tx, ty, sx, sy, "VISIBLE")
        labels.append((tx, ty - 7.0, f"TOP ({dx:.1f} x {dy:.1f} mm)"))

    if "right" in views:
        rx, ry = 185.0, 165.0
        _add_rect(rx, ry, sy, sz, "VISIBLE")
        labels.append((rx, ry - 7.0, f"RIGHT ({dy:.1f} x {dz:.1f} mm)"))

    if "iso" in views:
        ix, iy = 210.0, 75.0
        iso_x = sx * 0.65
        iso_y = sy * 0.38
        iso_z = sz * 0.65
        # Simple isometric wireframe box
        p000 = (ix, iy)
        p100 = (ix + iso_x, iy + iso_y * 0.5)
        p010 = (ix - iso_y, iy + iso_y * 0.5)
        p110 = (ix + iso_x - iso_y, iy + iso_y)
        p001 = (p000[0], p000[1] + iso_z)
        p101 = (p100[0], p100[1] + iso_z)
        p011 = (p010[0], p010[1] + iso_z)
        p111 = (p110[0], p110[1] + iso_z)
        for a, b in (
            (p000, p100), (p100, p110), (p110, p010), (p010, p000),
            (p001, p101), (p101, p111), (p111, p011), (p011, p001),
            (p000, p001), (p100, p101), (p110, p111), (p010, p011),
        ):
            segments.append((a[0], a[1], b[0], b[1], "VISIBLE"))
        labels.append((ix - iso_y, iy - 7.0, "ISOMETRIC"))

    return segments, labels


def _write_dxf(
    dxf_path: Path,
    segments: list[tuple[float, float, float, float, str]],
    labels: list[tuple[float, float, str]],
    title_lines: list[str],
) -> str:
    """Write a DXF file using ezdxf if available, otherwise pure-Python ASCII DXF."""
    dxf_path.parent.mkdir(parents=True, exist_ok=True)
    if importlib.util.find_spec("ezdxf") is not None:
        import ezdxf  # type: ignore[import-not-found]

        doc = ezdxf.new("R2010")
        for layer_name in ("VISIBLE", "HIDDEN", "DIMENSIONS", "TITLEBLOCK"):
            if layer_name not in doc.layers:
                doc.layers.add(layer_name)
        msp = doc.modelspace()
        for x1, y1, x2, y2, layer in segments:
            msp.add_line((x1, y1), (x2, y2), dxfattribs={"layer": layer})
        for lx, ly, text in labels:
            msp.add_text(text, height=3.5, dxfattribs={"layer": "DIMENSIONS", "insert": (lx, ly)})
        for idx, line in enumerate(title_lines):
            msp.add_text(
                line,
                height=3.5,
                dxfattribs={"layer": "TITLEBLOCK", "insert": (275.0, 40.0 - idx * 8.0)},
            )
        doc.saveas(str(dxf_path))
        return "ezdxf"

    # Pure-Python minimal valid ASCII DXF (R12/AC1009 compatible)
    lines: list[str] = [
        "0", "SECTION",
        "2", "HEADER",
        "9", "$ACADVER",
        "1", "AC1009",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "ENTITIES",
    ]
    for x1, y1, x2, y2, layer in segments:
        lines.extend([
            "0", "LINE",
            "8", layer,
            "10", f"{x1:.3f}",
            "20", f"{y1:.3f}",
            "30", "0.0",
            "11", f"{x2:.3f}",
            "21", f"{y2:.3f}",
            "31", "0.0",
        ])
    for lx, ly, text in labels:
        lines.extend([
            "0", "TEXT",
            "8", "DIMENSIONS",
            "10", f"{lx:.3f}",
            "20", f"{ly:.3f}",
            "30", "0.0",
            "40", "3.5",
            "1", text,
        ])
    for idx, text in enumerate(title_lines):
        lines.extend([
            "0", "TEXT",
            "8", "TITLEBLOCK",
            "10", "275.000",
            "20", f"{40.0 - idx * 8.0:.3f}",
            "30", "0.0",
            "40", "3.5",
            "1", text,
        ])
    lines.extend(["0", "ENDSEC", "0", "EOF", ""])
    dxf_path.write_text("\n".join(lines), encoding="utf-8")
    return "pure_python_dxf"


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _write_vector_pdf(
    pdf_path: Path,
    segments: list[tuple[float, float, float, float, str]],
    labels: list[tuple[float, float, str]],
    title_lines: list[str],
) -> None:
    """Write a valid single-page A3 landscape vector PDF 1.4 document in pure Python."""
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    # 1 mm = 72 / 25.4 pt
    mm_to_pt = 72.0 / 25.4
    page_w = 420.0 * mm_to_pt
    page_h = 297.0 * mm_to_pt

    stream_ops: list[str] = ["0.75 w", "0 0 0 RG"]
    for x1, y1, x2, y2, layer in segments:
        lw = "0.5 w" if layer == "TITLEBLOCK" else "0.9 w"
        stream_ops.append(
            f"{lw} {x1 * mm_to_pt:.2f} {y1 * mm_to_pt:.2f} m "
            f"{x2 * mm_to_pt:.2f} {y2 * mm_to_pt:.2f} l S"
        )
    for lx, ly, text in labels:
        safe = _escape_pdf_text(text)
        stream_ops.append(
            f"BT /F1 9 Tf {lx * mm_to_pt:.2f} {ly * mm_to_pt:.2f} Td ({safe}) Tj ET"
        )
    for idx, text in enumerate(title_lines):
        safe = _escape_pdf_text(text)
        ty = (40.0 - idx * 8.0) * mm_to_pt
        stream_ops.append(
            f"BT /F1 10 Tf {275.0 * mm_to_pt:.2f} {ty:.2f} Td ({safe}) Tj ET"
        )

    stream_bytes = ("\n".join(stream_ops) + "\n").encode("latin-1", errors="replace")

    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_w:.2f} {page_h:.2f}] "
            "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>\nendobj\n"
        ).encode("ascii"),
        (
            f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]

    header = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    buf = bytearray(header)
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_offset = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    buf.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    pdf_path.write_bytes(bytes(buf))


def generate_2d_drawing(
    output_pdf_path: str | Path,
    output_dxf_path: str | Path | None = None,
    step_path: str | Path | None = None,
    part_name: str = "Part",
    part_number: str = "PN-001",
    revision: str = "A",
    views: list[str] | None = None,
    bbox: dict[str, float] | None = None,
    drawing_id: str | None = None,
    project_id: str | None = None,
    summary: str | None = None,
    bridge: QOneBridge | None = None,
) -> dict[str, Any]:
    """Generate a 2D orthographic projection PDF (and optional DXF) and optionally sync to Q-One."""
    pdf_path = Path(output_pdf_path)
    dxf_path = Path(output_dxf_path) if output_dxf_path is not None else pdf_path.with_suffix(".dxf")
    active_views = list(views) if views else list(DEFAULT_VIEWS)

    try:
        dx, dy, dz, dimensions_source = _resolve_dimensions(bbox=bbox, step_path=step_path)
    except ValueError as exc:
        return {
            "ok": False,
            "error": "step_unreadable",
            "step_path": str(step_path) if step_path is not None else None,
            "message": str(exc),
        }

    segments, labels = _compute_view_segments(dx, dy, dz, active_views)
    title_lines = [
        f"PART: {part_name} ({part_number})",
        f"REV: {revision}  |  DIMS: {dx:.1f} x {dy:.1f} x {dz:.1f} mm",
        "UNITS: mm  |  PROJECTION: THIRD ANGLE",
    ]

    dxf_backend = _write_dxf(dxf_path, segments, labels, title_lines)
    _write_vector_pdf(pdf_path, segments, labels, title_lines)

    bridge_sync: dict[str, Any] | None = None
    if drawing_id:
        active_bridge = bridge or QOneBridge()
        bridge_sync = active_bridge.sync_sources_and_push_model(
            drawing_id=drawing_id,
            pdf_path=str(pdf_path),
            dxf_path=str(dxf_path),
            page_count=1,
            summary=summary or f"2D drawing for {part_name} Rev {revision}",
            project_id=project_id,
        )
        if not bridge_sync.get("ok"):
            return {
                "ok": False,
                "error": "bridge_sync_failed",
                "pdf_path": str(pdf_path),
                "dxf_path": str(dxf_path),
                "dxf_backend": dxf_backend,
                "page_count": 1,
                "views": active_views,
                "dimensions_mm": {"dx": dx, "dy": dy, "dz": dz},
                "dimensions_source": dimensions_source,
                "bridge_sync": bridge_sync,
                "message": bridge_sync.get("message") or "Failed to sync 2D drawing to Q-One Desktop.",
            }

    return {
        "ok": True,
        "pdf_path": str(pdf_path),
        "dxf_path": str(dxf_path),
        "dxf_backend": dxf_backend,
        "page_count": 1,
        "views": active_views,
        "dimensions_mm": {"dx": dx, "dy": dy, "dz": dz},
        "dimensions_source": dimensions_source,
        "bridge_sync": bridge_sync,
    }
