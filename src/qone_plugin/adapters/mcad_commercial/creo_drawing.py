"""Pure-Python 2D drawing layout/ID helpers and generic PTC Creo pfcls COM 2D handlers.

Design invariants (verified against live PTC Creo 10.0.3.0 async COM):
- Keep all defaults 100% vendor- and company-neutral (no hardcoded org templates,
  PDM server aliases, or proprietary symbol names). Discover templates and symbols
  from the active Creo session config or caller arguments.
- Never call ``drw.CreateDrawingDimension(...)`` over async COM (triggers a blocking UI prompt).
- Always call ``instr.SetGroups(1, None)`` (DETAIL_SYMBOL_GROUP_ALL) on
  ``pfcDetailSymbolInstInstructions`` before ``CreateDetailItem`` so multi-group symbols
  never open an interactive dialog.
- Always activate the drawing window (``drw.Display(); win.Activate()``) BEFORE calling
  ``drw.CreateView(...)``.
- Compute exact on-sheet annotation coordinates from ``view.GetTransform().TransformPoint(pt)``
  (not assumed layout coordinates) so extension lines align precisely with part edges.
- Drawing/template names passed to ``CreateDrawingFromTemplate`` must be <= 31 characters.
- ``pfcDetailEntityInstructions`` has no writable ``.Sheet`` property and ``DetailEntityItem``
  uses ``.Draw()`` (not ``.Show()``).
- ``pfcMatrix3D`` for the ISO view must be exact right-handed orthonormal (det = +1).
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

STANDARD_SCALES: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0)
DEFAULT_VIEWS: tuple[str, ...] = ("front", "right", "bottom", "rear", "iso")
_VERSION_SUFFIX_RE = re.compile(r"(\.(?:prt|asm|drw|frm|sec|lay|mfg|rep|mrk|dgm))\.\d+$", re.IGNORECASE)
_DETAIL_SYM_GROUP_ALL = 1
_MDL_ASSEMBLY = 0
_MDL_PART = 1
_MDL_DRAWING = 2
_DETAIL_SYM_DEFINITION = 2
_DETAIL_SYM_INSTANCE = 3
_ITEM_DIMENSION = 10  # Verified EpfcModelItemType.ITEM_DIMENSION in Creo 10


# ---------------------------------------------------------------------------
# Pure-Python helpers (unit-testable without Windows or Creo)
# ---------------------------------------------------------------------------


def strip_creo_version_suffix(filename: str) -> str:
    """Strip trailing numeric Creo version suffixes (e.g. ``part.prt.2`` -> ``part.prt``)."""
    return _VERSION_SUFFIX_RE.sub(r"\1", str(filename).strip())


def sanitize_creo_name(name: str, max_len: int = 31) -> str:
    """Keep alphanumeric, ``_``, and ``-`` characters and truncate to <= ``max_len``."""
    cleaned = "".join(ch if (ch.isalnum() or ch in "_-") else "_" for ch in str(name).strip())
    cleaned = cleaned.strip("_-") or "creo_model"
    return cleaned[:max_len]


def assign_dimension_ids(
    items: list[dict[str, Any]],
    sheet_num: int = 1,
    start_seq: int = 1,
) -> list[dict[str, Any]]:
    """Assign sheet-scoped Dimension IDs (``sheet_num * 100 + seq``) to annotations.

    Preserves any explicit ``dim_id`` already present and avoids collisions with assigned IDs.
    Returns a new list of shallow-copied dicts.
    """
    used: set[str] = set()
    for item in items:
        explicit = item.get("dim_id")
        if explicit is not None and str(explicit).strip():
            used.add(str(explicit).strip())

    result: list[dict[str, Any]] = []
    seq = max(1, int(start_seq))
    base = max(1, int(sheet_num)) * 100
    for item in items:
        copied = dict(item)
        explicit = copied.get("dim_id")
        if explicit is not None and str(explicit).strip():
            copied["dim_id"] = str(explicit).strip()
        else:
            while str(base + seq) in used:
                seq += 1
            new_id = str(base + seq)
            copied["dim_id"] = new_id
            used.add(new_id)
            seq += 1
        result.append(copied)
    return result


def compute_drawing_layout(
    sheet_w: float,
    sheet_h: float,
    part_size: tuple[float, float, float],
    views: list[str] | None = None,
    scale: float | None = None,
) -> dict[str, Any]:
    """Compute a centered, non-overlapping 2D drawing view layout for standard sheets.

    Excludes border margins, top-left notes, top-right revision table, and the
    bottom-right title block. Picks the largest standard engineering scale fitting inside
    the usable zone (unless ``scale`` is explicitly provided).
    """
    sw = max(100.0, float(sheet_w))
    sh = max(80.0, float(sheet_h))
    px = max(1.0, float(part_size[0]))
    py = max(1.0, float(part_size[1]))
    pz = max(1.0, float(part_size[2]))

    requested = [str(v).strip().lower() for v in (views or list(DEFAULT_VIEWS))]
    requested = [v for v in requested if v in ("front", "right", "bottom", "rear", "iso")]
    if not requested:
        requested = list(DEFAULT_VIEWS)

    # Usable zone excluding borders (25 mm), top-left notes, top-right rev table,
    # and bottom-right title block (conservative bounding box).
    margin = min(25.0, sw * 0.04, sh * 0.05)
    usable_x0 = margin + 36.0  # Extra left room for vertical dimension text + ID tag
    usable_x1 = sw - margin
    usable_y0 = margin + 26.0
    usable_y1 = min(sh - margin, sh * 0.86)

    title_block_y_top = sh * 0.25
    title_block_x_left = sw * 0.68

    dim_pad = 30.0
    view_gap = 48.0
    iso_gap = 56.0

    iso_factor = 0.82
    iso_unscaled_w = max(px, py, pz) * 0.92 * iso_factor + (px + pz) * 0.35
    iso_unscaled_h = max(px, py, pz) * 0.92 * iso_factor + (py + pz) * 0.45

    def _layout_dims(sc: float) -> tuple[float, float, float, float, float]:
        iso_sc = round(sc * 0.85, 3) if sc >= 1.0 else sc
        main_w = 0.0
        parts_row: list[float] = []
        if "front" in requested:
            parts_row.append(px * sc)
        if "right" in requested:
            parts_row.append(pz * sc)
        if "rear" in requested:
            parts_row.append(px * sc)
        if parts_row:
            main_w += sum(parts_row) + view_gap * (len(parts_row) - 1)
        if "iso" in requested:
            if main_w > 0:
                main_w += iso_gap
            main_w += iso_unscaled_w * iso_sc

        total_w = main_w + 2.0 * dim_pad
        main_h = max(
            py * sc if any(v in requested for v in ("front", "right", "rear")) else 0.0,
            iso_unscaled_h * iso_sc if "iso" in requested else 0.0,
        )
        bot_h = (pz * sc + 42.0) if "bottom" in requested else 0.0
        total_h = main_h + bot_h + (2.0 * dim_pad if bot_h == 0 else dim_pad + 20.0)
        return total_w, total_h, main_h, bot_h, iso_sc

    avail_w = max(80.0, usable_x1 - usable_x0)
    avail_h = max(80.0, usable_y1 - usable_y0)

    if scale is not None and float(scale) > 0:
        chosen_scale = float(scale)
    else:
        chosen_scale = STANDARD_SCALES[0]
        for cand in reversed(STANDARD_SCALES):
            tw, th, _mh, _bh, _is = _layout_dims(cand)
            if tw <= avail_w and th <= avail_h:
                chosen_scale = cand
                break

    total_w, total_h, main_h, _bot_h, iso_scale = _layout_dims(chosen_scale)

    content_x0 = usable_x0 + max(0.0, (avail_w - total_w) / 2.0) + dim_pad
    block_y0 = usable_y0 + max(0.0, (avail_h - total_h) / 2.0)
    if "bottom" in requested:
        cy_bottom = block_y0 + (pz * chosen_scale) / 2.0 + 20.0
        cy_main = cy_bottom + (pz * chosen_scale) / 2.0 + 52.0 + main_h / 2.0
    else:
        cy_bottom = 0.0
        cy_main = block_y0 + dim_pad + main_h / 2.0

    max_cy_main = usable_y1 - dim_pad - main_h / 2.0
    if cy_main > max_cy_main:
        shift = cy_main - max_cy_main
        cy_main -= shift
        if "bottom" in requested:
            cy_bottom = max(usable_y0 + (pz * chosen_scale) / 2.0 + 8.0, cy_bottom - shift)

    view_specs: dict[str, dict[str, float]] = {}
    view_extents: dict[str, dict[str, float]] = {}
    cursor_x = content_x0

    def _register(name: str, cx: float, cy: float, w: float, h: float, sc: float) -> None:
        view_specs[name] = {
            "cx": round(cx, 2),
            "cy": round(cy, 2),
            "width": round(w, 2),
            "height": round(h, 2),
            "scale": round(sc, 4),
        }
        view_extents[name] = {
            "x0": round(cx - w / 2.0, 2),
            "y0": round(cy - h / 2.0, 2),
            "x1": round(cx + w / 2.0, 2),
            "y1": round(cy + h / 2.0, 2),
        }

    front_cx = None
    if "front" in requested:
        fw, fh = px * chosen_scale, py * chosen_scale
        front_cx = cursor_x + fw / 2.0
        _register("front", front_cx, cy_main, fw, fh, chosen_scale)
        cursor_x += fw + view_gap

    if "right" in requested:
        rw, rh = pz * chosen_scale, py * chosen_scale
        right_cx = cursor_x + rw / 2.0
        _register("right", right_cx, cy_main, rw, rh, chosen_scale)
        cursor_x += rw + view_gap

    if "rear" in requested:
        kw, kh = px * chosen_scale, py * chosen_scale
        rear_cx = cursor_x + kw / 2.0
        _register("rear", rear_cx, cy_main, kw, kh, chosen_scale)
        cursor_x += kw + iso_gap

    if "iso" in requested:
        iw, ih = iso_unscaled_w * iso_scale, iso_unscaled_h * iso_scale
        iso_cx = min(cursor_x + iw / 2.0, usable_x1 - iw / 2.0 - 8.0)
        iso_cy = cy_main
        if iso_cx + iw / 2.0 > title_block_x_left and iso_cy - ih / 2.0 < title_block_y_top:
            iso_cy = min(usable_y1 - ih / 2.0 - 6.0, title_block_y_top + ih / 2.0 + 18.0)
        _register("iso", iso_cx, iso_cy, iw, ih, iso_scale)

    if "bottom" in requested:
        bw, bh = px * chosen_scale, pz * chosen_scale
        bcx = front_cx if front_cx is not None else (usable_x0 + bw / 2.0 + 12.0)
        _register("bottom", bcx, cy_bottom, bw, bh, chosen_scale)

    return {
        "sheet_w": round(sw, 2),
        "sheet_h": round(sh, 2),
        "scale": round(chosen_scale, 4),
        "iso_scale": round(iso_scale, 4),
        "usable_zone": {
            "x0": round(usable_x0, 2),
            "y0": round(usable_y0, 2),
            "x1": round(usable_x1, 2),
            "y1": round(usable_y1, 2),
        },
        "views": view_specs,
        "view_extents": view_extents,
    }


def _build_default_annotations_from_layout(
    view_extents: dict[str, dict[str, float]],
    part_size: tuple[float, float, float],
    default_badge: str | None = None,
    feature_badge: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Generate standard overall/feature callouts and view titles from exact view extents."""
    px, py, pz = (
        round(float(part_size[0]), 2),
        round(float(part_size[1]), 2),
        round(float(part_size[2]), 2),
    )
    annotations: list[dict[str, Any]] = []
    titles: list[dict[str, Any]] = []

    # Generous vertical offset below Creo's auto-generated "SCALE X:Y" label (~14 mm tall)
    title_gap = 28.0

    if "front" in view_extents:
        fb = view_extents["front"]
        cx = 0.5 * (fb["x0"] + fb["x1"])
        annotations.append(
            {
                "type": "horizontal_dim",
                "x1": fb["x0"],
                "x2": fb["x1"],
                "y_edge": fb["y1"],
                "y_dim": fb["y1"] + 18.0,
                "text": f"{px:.2f} +/-0.15",
                "badge": default_badge,
            }
        )
        annotations.append(
            {
                "type": "vertical_dim",
                "y1": fb["y0"],
                "y2": fb["y1"],
                "x_edge": fb["x0"],
                "x_dim": fb["x0"] - 22.0,
                "text": f"{py:.2f} +/-0.20",
                "badge": default_badge,
            }
        )
        titles.append({"text": "FRONT VIEW", "x": cx - 16.0, "y": fb["y0"] - title_gap, "height": 3.5})

    if "right" in view_extents:
        rb = view_extents["right"]
        cx = 0.5 * (rb["x0"] + rb["x1"])
        annotations.append(
            {
                "type": "horizontal_dim",
                "x1": rb["x0"],
                "x2": rb["x1"],
                "y_edge": rb["y1"],
                "y_dim": rb["y1"] + 18.0,
                "text": f"{pz:.2f} +/-0.15",
                "badge": default_badge,
            }
        )
        titles.append({"text": "RIGHT VIEW", "x": cx - 15.0, "y": rb["y0"] - title_gap, "height": 3.5})

    if "rear" in view_extents:
        kb = view_extents["rear"]
        cx = 0.5 * (kb["x0"] + kb["x1"])
        annotations.append(
            {
                "type": "leader_callout",
                "tip_x": cx,
                "tip_y": kb["y1"] - 14.0,
                "knee_x": cx,
                "knee_y": kb["y1"] + 22.0,
                "shelf_len": 14.0,
                "text": "REAR PROFILE (3D BASIC)",
                "badge": feature_badge,
            }
        )
        titles.append({"text": "REAR VIEW", "x": cx - 15.0, "y": kb["y0"] - title_gap, "height": 3.5})

    if "bottom" in view_extents:
        bb = view_extents["bottom"]
        cx = 0.5 * (bb["x0"] + bb["x1"])
        cy = 0.5 * (bb["y0"] + bb["y1"])
        annotations.append(
            {
                "type": "leader_callout",
                "tip_x": bb["x1"] - 8.0,
                "tip_y": cy,
                "knee_x": bb["x1"] + 18.0,
                "knee_y": cy,
                "shelf_len": 12.0,
                "text": "BOTTOM PROFILE (SYM)",
            }
        )
        titles.append({"text": "BOTTOM VIEW", "x": cx - 16.0, "y": bb["y0"] - 20.0, "height": 3.5})

    if "iso" in view_extents:
        ib = view_extents["iso"]
        cx = 0.5 * (ib["x0"] + ib["x1"])
        titles.append({"text": "ISOMETRIC VIEW", "x": cx - 20.0, "y": ib["y0"] - title_gap, "height": 3.5})

    return annotations, titles


# ---------------------------------------------------------------------------
# Creo pfcls COM helpers (Windows-only at runtime)
# ---------------------------------------------------------------------------


def _safe_call(fn: Any, *args: Any, default: Any = None) -> Any:
    if fn is None:
        return default
    try:
        return fn(*args)
    except Exception:
        return default


def _safe_attr(obj: Any, attr: str, default: Any = None) -> Any:
    try:
        return getattr(obj, attr)
    except Exception:
        return default


def _make_pt(win32com: Any, x: float, y: float, z: float = 0.0) -> Any:
    pt = win32com.client.Dispatch("pfcls.pfcPoint3D")
    pt.Set(0, float(x))
    pt.Set(1, float(y))
    pt.Set(2, float(z))
    return pt


def _make_mat(win32com: Any, rows: list[list[float]]) -> Any:
    m = win32com.client.Dispatch("pfcls.pfcMatrix3D")
    for r in range(4):
        for c in range(4):
            m.Set(r, c, float(rows[r][c]))
    return m


def _find_model(session: Any, model_name: str | None) -> Any:
    if not model_name:
        return _safe_attr(session, "CurrentModel")
    target = strip_creo_version_suffix(model_name).lower()
    stem = Path(target).stem.lower()
    models = _safe_call(getattr(session, "ListModels", None))
    if models is not None:
        count = int(_safe_attr(models, "Count", 0) or 0)
        for i in range(count):
            m = models.Item(i)
            fname = str(_safe_attr(m, "FileName", "") or "").lower()
            full = str(_safe_attr(m, "FullName", "") or "").lower()
            if target in (fname, full) or Path(fname).stem.lower() == stem:
                return m
    return None


def _get_part_bbox_3d(model: Any) -> tuple[list[float], list[float]] | None:
    outline = _safe_attr(model, "GeomOutline")
    if outline is not None:
        try:
            # pywin32 CDispatch objects are always callable(), so probe .Item(0) directly.
            p0, p1 = outline.Item(0), outline.Item(1)
            return (
                [float(p0.Item(0)), float(p0.Item(1)), float(p0.Item(2))],
                [float(p1.Item(0)), float(p1.Item(1)), float(p1.Item(2))],
            )
        except Exception:
            try:
                called = outline()
                p0, p1 = called.Item(0), called.Item(1)
                return (
                    [float(p0.Item(0)), float(p0.Item(1)), float(p0.Item(2))],
                    [float(p1.Item(0)), float(p1.Item(1)), float(p1.Item(2))],
                )
            except Exception:
                pass
    return None


def _get_part_size(model: Any) -> tuple[float, float, float]:
    bbox = _get_part_bbox_3d(model)
    if bbox is not None:
        bmin, bmax = bbox
        return (
            max(1.0, abs(bmax[0] - bmin[0])),
            max(1.0, abs(bmax[1] - bmin[1])),
            max(1.0, abs(bmax[2] - bmin[2])),
        )
    return (100.0, 100.0, 20.0)


def _get_view_exact_sheet_box(view: Any, part: Any, win32com: Any) -> dict[str, float] | None:
    """Compute exact rendered sheet-space bounding box via ``view.GetTransform().TransformPoint``.

    Falls back to ``view.Outline`` if ``GetTransform`` or ``GeomOutline`` is unavailable.
    """
    bbox = _get_part_bbox_3d(part)
    tf = _safe_call(getattr(view, "GetTransform", None))
    if bbox is not None and tf is not None:
        bmin, bmax = bbox
        xs: list[float] = []
        ys: list[float] = []
        try:
            for x in (bmin[0], bmax[0]):
                for y in (bmin[1], bmax[1]):
                    for z in (bmin[2], bmax[2]):
                        pt = _make_pt(win32com, x, y, z)
                        tp = tf.TransformPoint(pt)
                        xs.append(float(tp.Item(0)))
                        ys.append(float(tp.Item(1)))
            x0, x1 = min(xs), max(xs)
            y0, y1 = min(ys), max(ys)
            return {
                "x0": round(x0, 2),
                "y0": round(y0, 2),
                "x1": round(x1, 2),
                "y1": round(y1, 2),
                "cx": round(0.5 * (x0 + x1), 2),
                "cy": round(0.5 * (y0 + y1), 2),
                "width": round(x1 - x0, 2),
                "height": round(y1 - y0, 2),
            }
        except Exception:
            pass

    outline = _safe_attr(view, "Outline")
    if outline is not None:
        try:
            p0, p1 = outline.Item(0), outline.Item(1)
            x0, y0 = float(p0.Item(0)), float(p0.Item(1))
            x1, y1 = float(p1.Item(0)), float(p1.Item(1))
            return {
                "x0": round(min(x0, x1), 2),
                "y0": round(min(y0, y1), 2),
                "x1": round(max(x0, x1), 2),
                "y1": round(max(y0, y1), 2),
                "cx": round(0.5 * (x0 + x1), 2),
                "cy": round(0.5 * (y0 + y1), 2),
                "width": round(abs(x1 - x0), 2),
                "height": round(abs(y1 - y0), 2),
            }
        except Exception:
            pass
    return None


def _load_symbol_defs_and_prompts(drw: Any) -> tuple[dict[str, Any], dict[str, list[str]]]:
    sym_map: dict[str, Any] = {}
    prompt_map: dict[str, list[str]] = {}

    insts = _safe_call(getattr(drw, "ListDetailItems", None), _DETAIL_SYM_INSTANCE, 1)
    if insts is not None:
        for i in range(int(_safe_attr(insts, "Count", 0) or 0)):
            si = insts.Item(i)
            instr = _safe_call(getattr(si, "GetInstructions", None), True)
            if instr is None:
                continue
            sd_ref = _safe_attr(instr, "SymbolDef")
            sd_instr = _safe_call(getattr(sd_ref, "GetInstructions", None)) if sd_ref else None
            sname = str(_safe_attr(sd_instr, "Name", "") or "").strip().upper()
            tvs = _safe_attr(instr, "TextValues")
            if sname and tvs is not None:
                prompts = [
                    str(_safe_attr(tvs.Item(j), "Prompt", ""))
                    for j in range(int(_safe_attr(tvs, "Count", 0) or 0))
                ]
                if prompts:
                    prompt_map.setdefault(sname, prompts)

    sdefs = _safe_call(getattr(drw, "ListDetailItems", None), _DETAIL_SYM_DEFINITION, None)
    if sdefs is not None:
        count = int(_safe_attr(sdefs, "Count", 0) or 0)
        for i in range(count):
            sd = sdefs.Item(i)
            instr = _safe_call(getattr(sd, "GetInstructions", None))
            name = str(_safe_attr(instr, "Name", "") or "").strip().upper()
            if name:
                sym_map[name] = sd
    return sym_map, prompt_map


def _place_symbol_non_interactive(
    drw: Any,
    win32com: Any,
    sym_map: dict[str, Any],
    prompt_map: dict[str, list[str]],
    sym_name: str,
    x: float,
    y: float,
    height: float = 4.0,
    dim_id: str | None = None,
    text_values: dict[str, str] | None = None,
    id_prompts: list[str] | None = None,
) -> dict[str, Any]:
    key = sym_name.strip().upper()
    sd = sym_map.get(key)
    if sd is None:
        return {"ok": False, "error": "symbol_not_found", "symbol_name": sym_name}

    instr = win32com.client.Dispatch("pfcls.pfcDetailSymbolInstInstructions").Create(sd)
    instr.ScaledHeight = float(height)
    # CRITICAL: Force DETAIL_SYMBOL_GROUP_ALL (1) to prevent interactive dialog blocking async COM.
    instr.SetGroups(_DETAIL_SYM_GROUP_ALL, None)

    leaders = win32com.client.Dispatch("pfcls.pfcDetailLeaders").Create()
    leaders.ItemAttachment = win32com.client.Dispatch("pfcls.pfcFreeAttachment").Create(
        _make_pt(win32com, x, y)
    )
    instr.InstAttachment = leaders

    values_to_apply: dict[str, str] = {}
    if text_values:
        for k, v in text_values.items():
            values_to_apply[str(k)] = str(v)
    elif dim_id is not None:
        target_prompts = list(id_prompts) if id_prompts else list(prompt_map.get(key, []))
        for prompt in target_prompts:
            values_to_apply[str(prompt)] = str(dim_id)

    if values_to_apply:
        vts = win32com.client.Dispatch("pfcls.pfcDetailVariantTexts")
        vt_factory = win32com.client.Dispatch("pfcls.pfcDetailVariantText")
        for prompt, val in values_to_apply.items():
            vts.Append(vt_factory.Create(prompt, val))
        instr.TextValues = vts

    inst = drw.CreateDetailItem(instr)
    _safe_call(getattr(inst, "Show", None))
    return {"ok": True, "symbol_name": key, "x": round(x, 2), "y": round(y, 2), "height": height}


def _add_note(
    drw: Any,
    win32com: Any,
    lines: list[str],
    x: float,
    y: float,
    text_height: float = 3.5,
) -> Any:
    tl_seq = win32com.client.Dispatch("pfcls.pfcDetailTextLines")
    txt_factory = win32com.client.Dispatch("pfcls.pfcDetailText")
    line_factory = win32com.client.Dispatch("pfcls.pfcDetailTextLine")
    for line in lines:
        txt = txt_factory.Create(str(line))
        txt.TextHeight = float(text_height)
        txts = win32com.client.Dispatch("pfcls.pfcDetailTexts")
        txts.Append(txt)
        tl_seq.Append(line_factory.Create(txts))
    nd = win32com.client.Dispatch("pfcls.pfcDetailNoteInstructions").Create(tl_seq)
    leaders = win32com.client.Dispatch("pfcls.pfcDetailLeaders").Create()
    leaders.ItemAttachment = win32com.client.Dispatch("pfcls.pfcFreeAttachment").Create(
        _make_pt(win32com, x, y)
    )
    nd.Leader = leaders
    item = drw.CreateDetailItem(nd)
    _safe_call(getattr(item, "Show", None))
    return item


def _draw_line(drw: Any, win32com: Any, line_factory: Any, ent_factory: Any, x1: float, y1: float, x2: float, y2: float) -> Any:
    curve = line_factory.Create(_make_pt(win32com, x1, y1), _make_pt(win32com, x2, y2))
    ei = ent_factory.Create(curve, None)
    # Note: DetailEntityInstructions has NO writable .Sheet; DetailEntityItem uses .Draw()
    it = drw.CreateDetailItem(ei)
    draw_fn = getattr(it, "Draw", None) or getattr(it, "Show", None)
    if draw_fn is not None:
        _safe_call(draw_fn)
    return it


def _draw_arrow(
    drw: Any,
    win32com: Any,
    line_factory: Any,
    ent_factory: Any,
    tip_x: float,
    tip_y: float,
    from_x: float,
    from_y: float,
    length: float = 4.2,
    half_w: float = 1.15,
) -> None:
    dx = tip_x - from_x
    dy = tip_y - from_y
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return
    ux, uy = dx / dist, dy / dist
    px, py = -uy, ux
    bx, by = tip_x - ux * length, tip_y - uy * length
    _draw_line(drw, win32com, line_factory, ent_factory, tip_x, tip_y, bx + px * half_w, by + py * half_w)
    _draw_line(drw, win32com, line_factory, ent_factory, tip_x, tip_y, bx - px * half_w, by - py * half_w)
    _draw_line(drw, win32com, line_factory, ent_factory, bx + px * half_w, by + py * half_w, bx - px * half_w, by - py * half_w)


def _split_windchill_or_local_path(raw_path: str) -> tuple[str | None, str]:
    text = str(raw_path).strip()
    if text.lower().startswith(("wtpub://", "wtws://")):
        idx = text.rfind("/")
        if idx > 0:
            return text[:idx], strip_creo_version_suffix(text[idx + 1 :])
        return None, strip_creo_version_suffix(text)
    cleaned = strip_creo_version_suffix(text)
    p = Path(cleaned)
    if p.parent and str(p.parent) not in ("", "."):
        return str(p.parent), p.name
    return None, p.name


def _retrieve_model_from_path(session: Any, win32com: Any, raw_path: str) -> Any:
    folder, fname = _split_windchill_or_local_path(raw_path)
    desc = win32com.client.Dispatch("pfcls.pfcModelDescriptor").CreateFromFileName(fname)
    if folder:
        if folder.lower().startswith(("wtpub://", "wtws://")):
            desc.Path = folder
        else:
            p_folder = Path(folder)
            if p_folder.is_dir():
                _safe_call(session.ChangeDirectory, str(p_folder.resolve()))
                desc.Path = str(p_folder.resolve())
    return session.RetrieveModel(desc)


def _resolve_default_template_name(session: Any) -> str:
    """Resolve default drawing template basename from Creo config option ``template_drawing``."""
    vals = _safe_call(getattr(session, "GetConfigOptionValues", None), "template_drawing")
    if vals is not None and int(_safe_attr(vals, "Count", 0) or 0) > 0:
        raw = str(vals.Item(0)).strip()
        if raw:
            stem = Path(raw.replace("\\", "/")).stem
            if stem:
                return sanitize_creo_name(stem, max_len=31)
    return "empty"


# ---------------------------------------------------------------------------
# Action handlers routed from creo_bridge._dispatch_with_session
# ---------------------------------------------------------------------------


def handle_windchill_info(session: Any, _win32com: Any, _payload: dict[str, Any]) -> dict[str, Any]:
    servers_obj = _safe_call(getattr(session, "ListServers", None))
    servers: list[dict[str, Any]] = []
    if servers_obj is not None:
        count = int(_safe_attr(servers_obj, "Count", 0) or 0)
        for i in range(count):
            srv = servers_obj.Item(i)
            servers.append(
                {
                    "alias": _safe_attr(srv, "Alias"),
                    "location": _safe_attr(srv, "Location"),
                    "active_workspace": _safe_attr(srv, "ActiveWorkspace"),
                    "context": _safe_attr(srv, "Context"),
                }
            )
    active_obj = _safe_call(getattr(session, "GetActiveServer", None))
    active = (
        {
            "alias": _safe_attr(active_obj, "Alias"),
            "location": _safe_attr(active_obj, "Location"),
            "active_workspace": _safe_attr(active_obj, "ActiveWorkspace"),
        }
        if active_obj is not None
        else None
    )

    cfg: dict[str, list[str] | None] = {}
    for opt in ("pro_format_dir", "pro_symbol_dir", "template_drawing", "start_model_dir"):
        vals = _safe_call(getattr(session, "GetConfigOptionValues", None), opt)
        if vals is not None:
            cfg[opt] = [str(vals.Item(i)) for i in range(int(_safe_attr(vals, "Count", 0) or 0))]
        else:
            cfg[opt] = None

    return {
        "ok": True,
        "action": "windchill_info",
        "servers": servers,
        "active_server": active,
        "config_options": cfg,
    }


def handle_retrieve_model(
    session: Any,
    win32com: Any,
    payload: dict[str, Any],
    model_summary_fn: Any,
) -> dict[str, Any]:
    raw_path = payload.get("document_path") or payload.get("model_path") or payload.get("path")
    if not raw_path:
        return {
            "ok": False,
            "error": "missing_path",
            "message": "Provide 'document_path' (local path or wtpub:// / wtws:// URL).",
        }
    model = _retrieve_model_from_path(session, win32com, str(raw_path))
    if payload.get("display", False):
        win = _safe_call(getattr(session, "GetModelWindow", None), model)
        if win is None:
            win = _safe_call(getattr(session, "CreateModelWindow", None), model)
        if win is not None:
            _safe_call(getattr(model, "Display", None))
            _safe_call(getattr(win, "Activate", None))
            _safe_call(getattr(win, "Repaint", None))
    return {
        "ok": model is not None,
        "action": "retrieve_model",
        "source": str(raw_path),
        "model": model_summary_fn(model) if model is not None else None,
    }


def handle_list_symbols(
    session: Any,
    _win32com: Any,
    payload: dict[str, Any],
) -> dict[str, Any]:
    drw = _find_model(session, payload.get("model_name"))
    sym_defs: list[dict[str, Any]] = []

    if drw is not None and int(_safe_attr(drw, "Type", -1)) == _MDL_DRAWING:
        sym_map, prompt_map = _load_symbol_defs_and_prompts(drw)
        sdefs = _safe_call(getattr(drw, "ListDetailItems", None), _DETAIL_SYM_DEFINITION, None)
        if sdefs is not None:
            for i in range(int(_safe_attr(sdefs, "Count", 0) or 0)):
                sd = sdefs.Item(i)
                instr = _safe_call(getattr(sd, "GetInstructions", None))
                name = str(_safe_attr(instr, "Name", "") or "")
                sym_defs.append(
                    {
                        "id": int(_safe_attr(sd, "Id", -1)),
                        "name": name,
                        "full_path": str(_safe_attr(instr, "FullPath", "") or ""),
                        "prompts": prompt_map.get(name.upper(), []),
                    }
                )
        _ = sym_map

    sym_dir_files: list[str] = []
    vals = _safe_call(getattr(session, "GetConfigOptionValues", None), "pro_symbol_dir")
    if vals is not None:
        for i in range(int(_safe_attr(vals, "Count", 0) or 0)):
            dpath = Path(str(vals.Item(i)))
            if dpath.is_dir():
                sym_dir_files.extend(p.name for p in sorted(dpath.glob("*.sym*"))[:50])

    return {
        "ok": True,
        "action": "list_symbols",
        "drawing": _safe_attr(drw, "FileName") if drw is not None else None,
        "symbols": sym_defs,
        "pro_symbol_dir_files": sym_dir_files,
    }


def handle_place_symbol(
    session: Any,
    win32com: Any,
    payload: dict[str, Any],
) -> dict[str, Any]:
    drw = _find_model(session, payload.get("model_name"))
    if drw is None or int(_safe_attr(drw, "Type", -1)) != _MDL_DRAWING:
        return {
            "ok": False,
            "error": "drawing_required",
            "message": "An active or named Creo drawing (.drw) is required for place_symbol.",
        }
    sym_name = payload.get("symbol_name")
    pos = payload.get("position")
    if not sym_name or not pos or len(pos) < 2:
        return {
            "ok": False,
            "error": "invalid_symbol_args",
            "message": "Provide 'symbol_name' and 'position' ([x, y]).",
        }
    sym_map, prompt_map = _load_symbol_defs_and_prompts(drw)
    placed = _place_symbol_non_interactive(
        drw=drw,
        win32com=win32com,
        sym_map=sym_map,
        prompt_map=prompt_map,
        sym_name=str(sym_name),
        x=float(pos[0]),
        y=float(pos[1]),
        height=float(payload.get("height", 4.0)),
        dim_id=payload.get("dim_id"),
        text_values=payload.get("text_values"),
        id_prompts=payload.get("id_prompts"),
    )
    if placed.get("ok"):
        _safe_call(getattr(drw, "Regenerate", None))
        win = _safe_call(getattr(session, "GetModelWindow", None), drw)
        if win is not None:
            _safe_call(getattr(win, "Repaint", None))
        if payload.get("save", False):
            _safe_call(getattr(drw, "Save", None))
    placed["action"] = "place_symbol"
    return placed


def handle_set_drawing_params(
    session: Any,
    win32com: Any,
    payload: dict[str, Any],
    set_params_fn: Any,
    model_summary_fn: Any,
) -> dict[str, Any]:
    drw = _find_model(session, payload.get("model_name"))
    if drw is None:
        return {
            "ok": False,
            "error": "model_not_found",
            "message": "No target drawing/model found for set_drawing_params.",
        }
    params = payload.get("parameters") or {}
    updated_drw = set_params_fn(drw, params, win32com.client)
    updated_part: list[str] = []
    if payload.get("apply_to_model", False) and int(_safe_attr(drw, "Type", -1)) == _MDL_DRAWING:
        models = _safe_call(getattr(drw, "ListModels", None))
        if models is not None and int(_safe_attr(models, "Count", 0) or 0) > 0:
            updated_part = set_params_fn(models.Item(0), params, win32com.client)
    if payload.get("regenerate", True):
        _safe_call(getattr(drw, "Regenerate", None))
    if payload.get("save", False):
        _safe_call(getattr(drw, "Save", None))
    return {
        "ok": True,
        "action": "set_drawing_params",
        "model": model_summary_fn(drw),
        "updated_drawing_parameters": updated_drw,
        "updated_model_parameters": updated_part,
    }


def handle_show_model_annotations(
    session: Any,
    _win32com: Any,
    payload: dict[str, Any],
) -> dict[str, Any]:
    drw = _find_model(session, payload.get("model_name"))
    if drw is None or int(_safe_attr(drw, "Type", -1)) != _MDL_DRAWING:
        return {
            "ok": False,
            "error": "drawing_required",
            "message": "An active or named Creo drawing (.drw) is required for show_model_annotations.",
        }
    models = _safe_call(getattr(drw, "ListModels", None))
    if models is None or int(_safe_attr(models, "Count", 0) or 0) == 0:
        return {
            "ok": True,
            "action": "show_model_annotations",
            "mode": "no_model",
            "model_dim_count": 0,
            "shown_count": 0,
        }
    part = models.Item(0)
    dims = _safe_call(getattr(part, "ListItems", None), _ITEM_DIMENSION)
    dim_count = int(_safe_attr(dims, "Count", 0) or 0) if dims is not None else 0
    if dim_count == 0:
        return {
            "ok": True,
            "action": "show_model_annotations",
            "mode": "imported_solid_no_driving_dims",
            "model_dim_count": 0,
            "shown_count": 0,
            "message": "Model has no native driving dimensions (imported STEP/IGES solid). Use annotate_drawing.",
        }

    shown = 0
    views = _safe_call(getattr(drw, "List2DViews", None))
    vcount = int(_safe_attr(views, "Count", 0) or 0) if views is not None else 0
    for i in range(dim_count):
        dim_item = dims.Item(i)
        for vi in range(vcount):
            try:
                view = views.Item(vi)
                if _safe_call(getattr(dim_item, "IsShown", None), view, default=False):
                    break
                res = _safe_call(getattr(drw, "ShowModelAnnotation", None), dim_item, view)
                if res is not None:
                    shown += 1
                    break
            except Exception:
                continue
    _safe_call(getattr(drw, "Regenerate", None))
    return {
        "ok": True,
        "action": "show_model_annotations",
        "mode": "native_model_dimensions",
        "model_dim_count": dim_count,
        "shown_count": shown,
    }


def handle_create_drawing(
    session: Any,
    win32com: Any,
    payload: dict[str, Any],
    set_params_fn: Any,
    model_summary_fn: Any,
) -> dict[str, Any]:
    part_path = payload.get("part_path") or payload.get("document_path")
    part_name = payload.get("part_name") or payload.get("model_name")
    part = None
    if part_path:
        part = _retrieve_model_from_path(session, win32com, str(part_path))
    elif part_name:
        part = _find_model(session, str(part_name))
    else:
        cur = _safe_attr(session, "CurrentModel")
        if cur is not None and int(_safe_attr(cur, "Type", -1)) in (_MDL_PART, _MDL_ASSEMBLY):
            part = cur

    if part is None:
        return {
            "ok": False,
            "error": "part_not_found",
            "message": "Provide 'part_path' or load a 3D part/assembly in Creo before create_drawing.",
        }

    format_path = payload.get("format_path")
    frm = None
    if format_path:
        frm = _retrieve_model_from_path(session, win32com, str(format_path))

    raw_drw_name = payload.get("drawing_name") or f"{Path(str(_safe_attr(part, 'FileName', 'drawing'))).stem}_drw"
    drw_name = sanitize_creo_name(raw_drw_name, max_len=31)
    raw_tpl = payload.get("template_name")
    template_name = (
        sanitize_creo_name(str(raw_tpl), max_len=31)
        if raw_tpl
        else _resolve_default_template_name(session)
    )

    working_dir = payload.get("working_dir")
    if working_dir:
        Path(str(working_dir)).mkdir(parents=True, exist_ok=True)
        _safe_call(session.ChangeDirectory, str(Path(str(working_dir)).resolve()))
    elif part_path and not str(part_path).lower().startswith(("wtpub://", "wtws://")):
        parent = Path(strip_creo_version_suffix(str(part_path))).parent
        if parent.is_dir():
            _safe_call(session.ChangeDirectory, str(parent.resolve()))

    existing = _safe_call(getattr(session, "GetModel", None), drw_name, _MDL_DRAWING)
    if existing is not None:
        try:
            w_old = _safe_call(getattr(session, "GetModelWindow", None), existing)
            if w_old is not None:
                _safe_call(getattr(w_old, "Close", None))
            _safe_call(getattr(existing, "Erase", None))
        except Exception:
            pass

    part_fname = strip_creo_version_suffix(str(_safe_attr(part, "FileName", "")))
    pdesc = win32com.client.Dispatch("pfcls.pfcModelDescriptor").CreateFromFileName(part_fname)
    opts = win32com.client.Dispatch("pfcls.pfcDrawingCreateOptions")
    opts.Append(1)  # DRAWINGCREATE_DISPLAY_DRAWING
    drw = session.CreateDrawingFromTemplate(drw_name, template_name, pdesc, opts)

    # CRITICAL: Activate drawing window BEFORE calling drw.CreateView(...)
    win = _safe_call(getattr(session, "GetModelWindow", None), drw)
    if win is None:
        win = _safe_call(getattr(session, "CreateModelWindow", None), drw)
    _safe_call(getattr(drw, "Display", None))
    if win is not None:
        _safe_call(getattr(win, "Activate", None))

    if frm is not None:
        drw.SetSheetFormat(1, frm, 1, None)

    sheet_info = drw.GetSheetInfo(1)
    sheet_w = float(_safe_attr(sheet_info, "Width", 863.6))
    sheet_h = float(_safe_attr(sheet_info, "Height", 558.8))

    old_views = _safe_call(getattr(drw, "List2DViews", None))
    if old_views is not None:
        for i in range(int(_safe_attr(old_views, "Count", 0) or 0) - 1, -1, -1):
            _safe_call(getattr(old_views.Item(i), "Delete", None), True)

    part_bbox = _get_part_bbox_3d(part)
    part_size = _get_part_size(part)
    mid_x = 0.5 * (part_bbox[0][0] + part_bbox[1][0]) if part_bbox else 0.0
    mid_y = 0.5 * (part_bbox[0][1] + part_bbox[1][1]) if part_bbox else 0.0

    layout = compute_drawing_layout(
        sheet_w=sheet_w,
        sheet_h=sheet_h,
        part_size=part_size,
        views=payload.get("views"),
        scale=payload.get("scale"),
    )
    drw.SetSheetScale(1, float(layout["scale"]), part)

    mat_front = _make_mat(win32com, [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]])
    mat_back = _make_mat(win32com, [[-1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, -1.0, 0.0], [0.0, 0.0, 0.0, 1.0]])
    c45 = math.cos(math.radians(-45.0))
    s45 = math.sin(math.radians(-45.0))
    ca = math.cos(math.radians(35.264389682754654))
    sa = math.sin(math.radians(35.264389682754654))
    mat_iso = _make_mat(
        win32com,
        [
            [c45, 0.0, s45, 0.0],
            [sa * s45, ca, -sa * c45, 0.0],
            [-ca * s45, sa, ca * c45, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ],
    )
    tf_front = win32com.client.Dispatch("pfcls.pfcTransform3D").Create(mat_front)
    tf_back = win32com.client.Dispatch("pfcls.pfcTransform3D").Create(mat_back)
    tf_iso = win32com.client.Dispatch("pfcls.pfcTransform3D").Create(mat_iso)

    gen_factory = win32com.client.Dispatch("pfcls.pfcGeneralViewCreateInstructions")
    proj_factory = win32com.client.Dispatch("pfcls.pfcProjectionViewCreateInstructions")

    v_specs = layout["views"]
    v_front = None
    created_views: dict[str, Any] = {}

    if "front" in v_specs:
        s = v_specs["front"]
        vi = gen_factory.Create(part, 1, _make_pt(win32com, s["cx"] - mid_x * s["scale"], s["cy"] - mid_y * s["scale"]), tf_front)
        vi.Scale = float(s["scale"])
        v_front = drw.CreateView(vi)
        created_views["front"] = v_front

    if "right" in v_specs:
        s = v_specs["right"]
        if v_front is not None:
            vi = proj_factory.Create(v_front, _make_pt(win32com, s["cx"], s["cy"] - mid_y * s["scale"]))
            created_views["right"] = drw.CreateView(vi)
        else:
            vi = gen_factory.Create(part, 1, _make_pt(win32com, s["cx"], s["cy"] - mid_y * s["scale"]), tf_front)
            vi.Scale = float(s["scale"])
            created_views["right"] = drw.CreateView(vi)

    if "bottom" in v_specs:
        s = v_specs["bottom"]
        if v_front is not None:
            vi = proj_factory.Create(v_front, _make_pt(win32com, s["cx"] - mid_x * s["scale"], s["cy"]))
            created_views["bottom"] = drw.CreateView(vi)
        else:
            vi = gen_factory.Create(part, 1, _make_pt(win32com, s["cx"] - mid_x * s["scale"], s["cy"]), tf_front)
            vi.Scale = float(s["scale"])
            created_views["bottom"] = drw.CreateView(vi)

    if "rear" in v_specs:
        s = v_specs["rear"]
        vi = gen_factory.Create(part, 1, _make_pt(win32com, s["cx"] + mid_x * s["scale"], s["cy"] - mid_y * s["scale"]), tf_back)
        vi.Scale = float(s["scale"])
        created_views["rear"] = drw.CreateView(vi)

    if "iso" in v_specs:
        s = v_specs["iso"]
        vi = gen_factory.Create(part, 1, _make_pt(win32com, s["cx"], s["cy"]), tf_iso)
        vi.Scale = float(s["scale"])
        created_views["iso"] = drw.CreateView(vi)

    updated_params: list[str] = []
    params = payload.get("parameters")
    if isinstance(params, dict) and params:
        updated_params = set_params_fn(drw, params, win32com.client)

    annotations_info: dict[str, Any] | None = None
    if payload.get("show_model_annotations", False):
        annotations_info = handle_show_model_annotations(session, win32com, {"model_name": drw_name})

    _safe_call(getattr(drw, "Regenerate", None))
    if win is not None:
        _safe_call(getattr(win, "Repaint", None))

    exact_boxes: dict[str, dict[str, float]] = {}
    for vname, vobj in created_views.items():
        box = _get_view_exact_sheet_box(vobj, part, win32com)
        if box is not None:
            exact_boxes[vname] = box

    saved = False
    if payload.get("save", False):
        _safe_call(getattr(drw, "Save", None))
        saved = True

    return {
        "ok": True,
        "action": "create_drawing",
        "drawing": model_summary_fn(drw),
        "part": model_summary_fn(part),
        "format_loaded": _safe_attr(frm, "FileName") if frm is not None else None,
        "template_used": template_name,
        "part_size_mm": [round(v, 3) for v in part_size],
        "layout": layout,
        "exact_view_boxes": exact_boxes,
        "views_created": list(created_views.keys()),
        "updated_parameters": updated_params,
        "model_annotations": annotations_info,
        "saved": saved,
    }


def _place_id_tag_or_symbol(
    drw: Any,
    win32com: Any,
    sym_map: dict[str, Any],
    prompt_map: dict[str, list[str]],
    dim_id: str,
    x: float,
    y: float,
    id_symbol_name: str | None = None,
    id_prompts: list[str] | None = None,
    height: float = 4.2,
) -> None:
    if id_symbol_name and id_symbol_name.strip().upper() in sym_map:
        _place_symbol_non_interactive(
            drw=drw,
            win32com=win32com,
            sym_map=sym_map,
            prompt_map=prompt_map,
            sym_name=id_symbol_name,
            x=x,
            y=y,
            height=height,
            dim_id=dim_id,
            id_prompts=id_prompts,
        )
    else:
        _add_note(drw, win32com, [f"[{dim_id}]"], x - 5.0, y - 1.5, 3.4)


def handle_annotate_drawing(
    session: Any,
    win32com: Any,
    payload: dict[str, Any],
    model_summary_fn: Any,
) -> dict[str, Any]:
    drw = _find_model(session, payload.get("model_name"))
    if drw is None or int(_safe_attr(drw, "Type", -1)) != _MDL_DRAWING:
        return {
            "ok": False,
            "error": "drawing_required",
            "message": "An active or named Creo drawing (.drw) is required for annotate_drawing.",
        }

    sheet_num = int(payload.get("sheet_num", 1))
    annotations = list(payload.get("annotations") or [])
    view_titles = list(payload.get("view_titles") or [])
    id_symbol_name = payload.get("id_symbol_name")
    id_prompts = payload.get("id_prompts")
    default_badge = payload.get("default_badge")
    feature_badge = payload.get("feature_badge")

    sym_map, prompt_map = _load_symbol_defs_and_prompts(drw)

    # Optional auto-detection of a template symbol that carries variable text prompts
    if not id_symbol_name and payload.get("auto_detect_id_symbol", False):
        for sname, prompts in prompt_map.items():
            if prompts:
                id_symbol_name = sname
                break

    exact_boxes_used: dict[str, dict[str, float]] = {}
    if (not annotations) and payload.get("auto_from_layout", True):
        models = _safe_call(getattr(drw, "ListModels", None))
        if models is not None and int(_safe_attr(models, "Count", 0) or 0) > 0:
            part = models.Item(0)
            part_size = _get_part_size(part)
            view_names = list(payload.get("views") or DEFAULT_VIEWS)
            drw_views = _safe_call(getattr(drw, "List2DViews", None))
            vcount = int(_safe_attr(drw_views, "Count", 0) or 0) if drw_views is not None else 0

            # Measure EXACT on-sheet view geometry using view.GetTransform().TransformPoint(...)
            for idx, vname in enumerate(view_names):
                if idx < vcount:
                    box = _get_view_exact_sheet_box(drw_views.Item(idx), part, win32com)
                    if box is not None:
                        exact_boxes_used[vname] = box

            if not exact_boxes_used:
                sheet_info = drw.GetSheetInfo(sheet_num)
                layout = compute_drawing_layout(
                    sheet_w=float(_safe_attr(sheet_info, "Width", 863.6)),
                    sheet_h=float(_safe_attr(sheet_info, "Height", 558.8)),
                    part_size=part_size,
                    views=view_names,
                    scale=payload.get("scale"),
                )
                exact_boxes_used = layout["view_extents"]

            auto_ann, auto_titles = _build_default_annotations_from_layout(
                exact_boxes_used,
                part_size,
                default_badge=default_badge,
                feature_badge=feature_badge,
            )
            annotations = auto_ann
            if not view_titles:
                view_titles = auto_titles

    numbered = assign_dimension_ids(annotations, sheet_num=sheet_num)
    line_factory = win32com.client.Dispatch("pfcls.pfcLineDescriptor")
    ent_factory = win32com.client.Dispatch("pfcls.pfcDetailEntityInstructions")

    placed_items: list[dict[str, Any]] = []
    for item in numbered:
        atype = str(item.get("type", "leader_callout")).strip().lower()
        dim_id = str(item["dim_id"])
        text = str(item.get("text", "")).strip()
        badge = item.get("badge")
        item_sym = item.get("symbol_name") or id_symbol_name

        if atype == "horizontal_dim":
            x1 = float(item["x1"])
            x2 = float(item["x2"])
            y_edge = float(item["y_edge"])
            y_dim = float(item["y_dim"])
            sgn = 1.0 if y_dim > y_edge else -1.0
            _draw_line(drw, win32com, line_factory, ent_factory, x1, y_edge + sgn * 2.5, x1, y_dim + sgn * 3.5)
            _draw_line(drw, win32com, line_factory, ent_factory, x2, y_edge + sgn * 2.5, x2, y_dim + sgn * 3.5)
            _draw_line(drw, win32com, line_factory, ent_factory, x1, y_dim, x2, y_dim)
            _draw_arrow(drw, win32com, line_factory, ent_factory, x1, y_dim, x2, y_dim)
            _draw_arrow(drw, win32com, line_factory, ent_factory, x2, y_dim, x1, y_dim)
            cx = 0.5 * (x1 + x2)
            ty = y_dim + (5.5 if sgn > 0 else -8.0)
            if text:
                _add_note(drw, win32com, [text], cx - 10.0, ty, 3.6)
            _place_id_tag_or_symbol(drw, win32com, sym_map, prompt_map, dim_id, cx - 22.0, ty + 1.5, item_sym, id_prompts)
            if badge and str(badge).strip().upper() in sym_map:
                _place_symbol_non_interactive(drw, win32com, sym_map, prompt_map, str(badge), cx - 33.0, ty + 1.5, 3.2)

        elif atype == "vertical_dim":
            y1 = float(item["y1"])
            y2 = float(item["y2"])
            x_edge = float(item["x_edge"])
            x_dim = float(item["x_dim"])
            sgn = 1.0 if x_dim > x_edge else -1.0
            _draw_line(drw, win32com, line_factory, ent_factory, x_edge + sgn * 2.5, y1, x_dim + sgn * 3.5, y1)
            _draw_line(drw, win32com, line_factory, ent_factory, x_edge + sgn * 2.5, y2, x_dim + sgn * 3.5, y2)
            _draw_line(drw, win32com, line_factory, ent_factory, x_dim, y1, x_dim, y2)
            _draw_arrow(drw, win32com, line_factory, ent_factory, x_dim, y1, x_dim, y2)
            _draw_arrow(drw, win32com, line_factory, ent_factory, x_dim, y2, x_dim, y1)
            cy = 0.5 * (y1 + y2)
            tx = x_dim - 44.0 if sgn < 0 else x_dim + 6.0
            if text:
                _add_note(drw, win32com, [text], tx, cy - 1.5, 3.6)
            _place_id_tag_or_symbol(drw, win32com, sym_map, prompt_map, dim_id, tx - 12.0, cy, item_sym, id_prompts)
            if badge and str(badge).strip().upper() in sym_map:
                _place_symbol_non_interactive(drw, win32com, sym_map, prompt_map, str(badge), tx - 23.0, cy, 3.2)

        else:  # leader_callout
            tip_x = float(item["tip_x"])
            tip_y = float(item["tip_y"])
            knee_x = float(item["knee_x"])
            knee_y = float(item["knee_y"])
            shelf_len = float(item.get("shelf_len", 12.0))
            _draw_line(drw, win32com, line_factory, ent_factory, tip_x, tip_y, knee_x, knee_y)
            _draw_arrow(drw, win32com, line_factory, ent_factory, tip_x, tip_y, knee_x, knee_y)
            sx2 = knee_x + shelf_len
            _draw_line(drw, win32com, line_factory, ent_factory, knee_x, knee_y, sx2, knee_y)
            if shelf_len >= 0:
                if badge and str(badge).strip().upper() in sym_map:
                    _place_symbol_non_interactive(drw, win32com, sym_map, prompt_map, str(badge), sx2 + 5.5, knee_y, 3.2)
                    sym_x = sx2 + 16.5
                else:
                    sym_x = sx2 + 8.5
                txt_x = sym_x + 12.5
            else:
                txt_x = sx2 - 44.0
                sym_x = txt_x - 12.0
                if badge and str(badge).strip().upper() in sym_map:
                    _place_symbol_non_interactive(drw, win32com, sym_map, prompt_map, str(badge), sym_x - 11.0, knee_y, 3.2)
            lines = text.splitlines() if text else []
            if lines:
                _add_note(drw, win32com, lines, txt_x, knee_y - 1.5, 3.4)
            _place_id_tag_or_symbol(drw, win32com, sym_map, prompt_map, dim_id, sym_x, knee_y, item_sym, id_prompts)

        placed_items.append({"dim_id": dim_id, "type": atype, "text": text, "badge": badge})

    for title in view_titles:
        t_text = str(title.get("text", "")).strip()
        if t_text:
            _add_note(
                drw,
                win32com,
                [t_text],
                float(title.get("x", 0.0)),
                float(title.get("y", 0.0)),
                float(title.get("height", 3.5)),
            )

    _safe_call(getattr(drw, "Regenerate", None))
    win = _safe_call(getattr(session, "GetModelWindow", None), drw)
    if win is not None:
        _safe_call(getattr(win, "Repaint", None))

    saved = False
    if payload.get("save", False):
        _safe_call(getattr(drw, "Save", None))
        saved = True

    return {
        "ok": True,
        "action": "annotate_drawing",
        "drawing": model_summary_fn(drw),
        "exact_view_boxes": exact_boxes_used,
        "id_symbol_used": id_symbol_name,
        "annotations_placed": placed_items,
        "view_titles_placed": len(view_titles),
        "saved": saved,
    }


__all__ = [
    "DEFAULT_VIEWS",
    "STANDARD_SCALES",
    "assign_dimension_ids",
    "compute_drawing_layout",
    "handle_annotate_drawing",
    "handle_create_drawing",
    "handle_list_symbols",
    "handle_place_symbol",
    "handle_retrieve_model",
    "handle_set_drawing_params",
    "handle_show_model_annotations",
    "handle_windchill_info",
    "sanitize_creo_name",
    "strip_creo_version_suffix",
]
