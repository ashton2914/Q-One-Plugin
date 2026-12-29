"""Standalone Windows COM helper for live PTC Creo VB API (pfcls) operations.

Invoked as a bounded subprocess by ``creo_runner.py`` with a JSON payload on stdin
and emits a single JSON response on stdout. Also exposes ``_dispatch_with_session``
for reuse by the optional persistent localhost worker (``creo_worker.py``).
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from qone_plugin.adapters.mcad_commercial.creo_drawing import (
    handle_annotate_drawing,
    handle_create_drawing,
    handle_list_symbols,
    handle_place_symbol,
    handle_retrieve_model,
    handle_set_drawing_params,
    handle_show_model_annotations,
    handle_windchill_info,
    sanitize_creo_name,
    strip_creo_version_suffix,
)

CREO_ASYNC_PROGID = "pfcls.pfcAsyncConnection"

# EpfcModelType enum values in PTC Creo VB API
MODEL_TYPE_NAMES: dict[int, str] = {
    0: "assembly",
    1: "part",
    2: "drawing",
    3: "2d_section",
    4: "layout",
    5: "dwg_format",
    6: "mfg",
    7: "report",
    8: "markup",
    9: "diagram",
}

IMPORT_MODEL_TYPE_PART = 1
IMPORT_MODEL_TYPE_ASSEMBLY = 0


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


def _model_type_label(type_code: Any) -> str:
    try:
        return MODEL_TYPE_NAMES.get(int(type_code), f"type_{type_code}")
    except (TypeError, ValueError):
        return str(type_code)


def _model_summary(model: Any) -> dict[str, Any]:
    if model is None:
        return {}
    mtype = _safe_attr(model, "Type")
    return {
        "file_name": _safe_attr(model, "FileName", ""),
        "full_name": _safe_attr(model, "FullName", ""),
        "instance_name": _safe_attr(model, "InstanceName", ""),
        "common_name": _safe_attr(model, "CommonName", ""),
        "type_code": mtype,
        "type": _model_type_label(mtype),
        "is_modified": bool(_safe_attr(model, "IsModified", False)),
    }


def _extract_bbox(model: Any) -> dict[str, float] | None:
    outline = _safe_attr(model, "GeomOutline")
    if outline is None:
        return None
    try:
        # pywin32 CDispatch objects are always callable(), so probe .Item(0) directly.
        p0 = outline.Item(0)
        p1 = outline.Item(1)
    except Exception:
        outline = _safe_call(outline)
        if outline is None:
            return None
        try:
            p0 = outline.Item(0)
            p1 = outline.Item(1)
        except Exception:
            return None
    try:
        x0, y0, z0 = float(p0.Item(0)), float(p0.Item(1)), float(p0.Item(2))
        x1, y1, z1 = float(p1.Item(0)), float(p1.Item(1)), float(p1.Item(2))
        return {
            "min_x": round(min(x0, x1), 4),
            "min_y": round(min(y0, y1), 4),
            "min_z": round(min(z0, z1), 4),
            "max_x": round(max(x0, x1), 4),
            "max_y": round(max(y0, y1), 4),
            "max_z": round(max(z0, z1), 4),
            "dx": round(abs(x1 - x0), 4),
            "dy": round(abs(y1 - y0), 4),
            "dz": round(abs(z1 - z0), 4),
        }
    except Exception:
        return None


def _extract_mass_properties(model: Any) -> dict[str, Any] | None:
    mp = _safe_call(getattr(model, "GetMassProperty", None), None)
    if mp is None:
        return None
    try:
        cog = _safe_attr(mp, "GravityCenter")
        cog_list = (
            [round(float(cog.Item(0)), 4), round(float(cog.Item(1)), 4), round(float(cog.Item(2)), 4)]
            if cog is not None
            else None
        )
        return {
            "volume": round(float(_safe_attr(mp, "Volume", 0.0)), 4),
            "surface_area": round(float(_safe_attr(mp, "SurfaceArea", 0.0)), 4),
            "mass": round(float(_safe_attr(mp, "Mass", 0.0)), 6),
            "density": round(float(_safe_attr(mp, "Density", 0.0)), 6),
            "center_of_gravity": cog_list,
        }
    except Exception:
        return None


def _extract_parameters(model: Any, limit: int = 100) -> dict[str, Any]:
    params_obj = _safe_call(getattr(model, "ListParams", None))
    if params_obj is None:
        return {}
    result: dict[str, Any] = {}
    count = int(_safe_attr(params_obj, "Count", 0) or 0)
    for idx in range(min(count, limit)):
        try:
            param = params_obj.Item(idx)
            name = str(param.Name)
            val = param.Value
            vtype = int(val.discr)
            if vtype == 0:  # STRING
                result[name] = str(val.StringValue)
            elif vtype == 1:  # INT
                result[name] = int(val.IntValue)
            elif vtype == 2:  # BOOL
                result[name] = bool(val.BoolValue)
            elif vtype == 3:  # DOUBLE
                result[name] = float(val.DoubleValue)
            else:
                result[name] = str(val)
        except Exception:
            continue
    return result


def _extract_features(model: Any, limit: int = 100) -> list[dict[str, Any]]:
    feats_obj = _safe_call(getattr(model, "ListFeaturesByType", None), True, None)
    if feats_obj is None:
        return []
    feats: list[dict[str, Any]] = []
    count = int(_safe_attr(feats_obj, "Count", 0) or 0)
    for idx in range(min(count, limit)):
        try:
            feat = feats_obj.Item(idx)
            feats.append(
                {
                    "id": int(_safe_attr(feat, "Id", -1)),
                    "name": str(_safe_attr(feat, "Name", "") or ""),
                    "type": str(_safe_attr(feat, "FeatTypeName", "") or ""),
                    "status": int(_safe_attr(feat, "Status", -1)),
                }
            )
        except Exception:
            continue
    return feats


def _find_model(session: Any, model_name: str | None) -> Any:
    if not model_name:
        return _safe_attr(session, "CurrentModel")

    target_low = strip_creo_version_suffix(model_name).lower()
    stem_low = Path(target_low).stem.lower()
    models = _safe_call(getattr(session, "ListModels", None))
    if models is not None:
        count = int(_safe_attr(models, "Count", 0) or 0)
        for idx in range(count):
            m = models.Item(idx)
            fname = str(_safe_attr(m, "FileName", "") or "").lower()
            full = str(_safe_attr(m, "FullName", "") or "").lower()
            if target_low in (fname, full) or Path(fname).stem.lower() == stem_low:
                return m
    return None


def _set_model_parameters(model: Any, parameters: dict[str, Any], win32_client: Any) -> list[str]:
    if not parameters:
        return []
    mpfc_model_item = win32_client.Dispatch("pfcls.MpfcModelItem")
    updated: list[str] = []
    for key, raw_val in parameters.items():
        try:
            if isinstance(raw_val, bool):
                pval = mpfc_model_item.CreateBoolParamValue(raw_val)
            elif isinstance(raw_val, int):
                pval = mpfc_model_item.CreateIntParamValue(raw_val)
            elif isinstance(raw_val, float):
                pval = mpfc_model_item.CreateDoubleParamValue(raw_val)
            else:
                pval = mpfc_model_item.CreateStringParamValue(str(raw_val))

            existing = _safe_call(model.GetParam, str(key))
            if existing is not None:
                existing.Value = pval
            else:
                model.CreateParam(str(key), pval)
            updated.append(str(key))
        except Exception:
            continue
    return updated


def _export_pdf_impl(
    session: Any,
    win32com: Any,
    model: Any,
    out_path: Path,
    launch_viewer: bool = False,
    color_depth: str = "mono",
) -> dict[str, Any]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_factory = win32com.client.Dispatch("pfcls.pfcPDFExportInstructions")
    instr = pdf_factory.Create()
    opts = win32com.client.Dispatch("pfcls.pfcPDFOptions")
    opt_factory = win32com.client.Dispatch("pfcls.pfcPDFOption")
    mpfc_arg = win32com.client.Dispatch("pfcls.MpfcArgument")

    # EpfcPDFOptionType.PDFOPT_LAUNCH_VIEWER == 5 (default True in Creo -> force False)
    launch_opt = opt_factory.Create()
    launch_opt.OptionType = 5
    launch_opt.OptionValue = mpfc_arg.CreateBoolArgValue(bool(launch_viewer))
    opts.Append(launch_opt)

    # EpfcPDFOptionType.PDFOPT_COLOR_DEPTH == 1 (color=0, gray=1, mono=2)
    # Default to monochrome (2) so dark-theme Creo edges never render white-on-white.
    color_map = {"color": 0, "gray": 1, "mono": 2}
    cd_opt = opt_factory.Create()
    cd_opt.OptionType = 1
    cd_opt.OptionValue = mpfc_arg.CreateIntArgValue(color_map.get(str(color_depth).lower(), 2))
    opts.Append(cd_opt)

    instr.Options = opts
    instr.FilePath = str(out_path)
    model.Export(str(out_path), instr)

    return {
        "ok": out_path.is_file(),
        "model": _model_summary(model),
        "output_path": str(out_path),
        "launch_viewer": bool(launch_viewer),
        "color_depth": str(color_depth).lower(),
        "size_bytes": out_path.stat().st_size if out_path.is_file() else 0,
    }


def _connect_live(win32_client: Any, timeout_s: int = 10) -> Any:
    async_factory = win32_client.Dispatch(CREO_ASYNC_PROGID)
    return async_factory.Connect(None, None, None, int(timeout_s))


def _dispatch_with_session(
    conn: Any,
    session: Any,
    win32com: Any,
    payload: dict[str, Any],
) -> dict[str, Any]:
    action = str(payload.get("action", "session_info")).strip()

    if action in ("attach_live", "session_info"):
        cur = _safe_attr(session, "CurrentModel")
        models = _safe_call(getattr(session, "ListModels", None))
        model_count = int(_safe_attr(models, "Count", 0) or 0) if models is not None else 0
        return {
            "ok": True,
            "action": action,
            "connected": True,
            "working_directory": str(_safe_call(session.GetCurrentDirectory, default="") or ""),
            "current_model": _model_summary(cur) if cur is not None else None,
            "loaded_model_count": model_count,
        }

    if action == "list_models":
        models = _safe_call(getattr(session, "ListModels", None))
        items: list[dict[str, Any]] = []
        if models is not None:
            count = int(_safe_attr(models, "Count", 0) or 0)
            for idx in range(count):
                items.append(_model_summary(models.Item(idx)))
        cur = _safe_attr(session, "CurrentModel")
        return {
            "ok": True,
            "action": action,
            "current_model": _safe_attr(cur, "FileName") if cur is not None else None,
            "models": items,
            "count": len(items),
        }

    if action == "get_model_info":
        model_name = payload.get("model_name")
        model = _find_model(session, model_name)
        if model is None:
            return {
                "ok": False,
                "error": "model_not_found",
                "message": (
                    f"Model {model_name!r} not found in Creo session."
                    if model_name
                    else "No active model is open in the Creo session."
                ),
            }
        return {
            "ok": True,
            "action": action,
            "model": _model_summary(model),
            "bbox": _extract_bbox(model),
            "mass_properties": _extract_mass_properties(model),
            "parameters": _extract_parameters(model),
            "features": _extract_features(model),
        }

    if action == "windchill_info":
        return handle_windchill_info(session, win32com, payload)

    if action == "retrieve_model":
        return handle_retrieve_model(session, win32com, payload, _model_summary)

    if action == "create_drawing":
        return handle_create_drawing(session, win32com, payload, _set_model_parameters, _model_summary)

    if action == "list_symbols":
        return handle_list_symbols(session, win32com, payload)

    if action == "place_symbol":
        return handle_place_symbol(session, win32com, payload)

    if action == "annotate_drawing":
        return handle_annotate_drawing(session, win32com, payload, _model_summary)

    if action == "show_model_annotations":
        return handle_show_model_annotations(session, win32com, payload)

    if action == "set_drawing_params":
        return handle_set_drawing_params(session, win32com, payload, _set_model_parameters, _model_summary)

    if action == "import_step":
        step_path_raw = payload.get("step_path") or payload.get("document_path")
        if not step_path_raw:
            return {
                "ok": False,
                "error": "missing_step_path",
                "message": "Provide 'step_path' (or 'document_path') for import_step.",
            }
        step_path = Path(str(step_path_raw)).resolve()
        if not step_path.is_file():
            return {
                "ok": False,
                "error": "step_not_found",
                "message": f"STEP file does not exist: {step_path}",
            }

        clean_name = sanitize_creo_name(payload.get("model_name") or step_path.stem, max_len=31)
        as_assembly = str(payload.get("model_type", "part")).lower() == "assembly"
        import_type = IMPORT_MODEL_TYPE_ASSEMBLY if as_assembly else IMPORT_MODEL_TYPE_PART

        prev_cwd = _safe_call(session.GetCurrentDirectory, default="")
        target_dir = payload.get("working_dir")
        if target_dir:
            Path(str(target_dir)).mkdir(parents=True, exist_ok=True)
            session.ChangeDirectory(str(Path(str(target_dir)).resolve()))

        imported = session.ImportNewModel(str(step_path), 4, import_type, clean_name, None)

        params = payload.get("parameters")
        updated_params: list[str] = []
        if isinstance(params, dict) and params:
            updated_params = _set_model_parameters(imported, params, win32com.client)

        if payload.get("regenerate", True):
            _safe_call(getattr(imported, "Regenerate", None), None)

        if payload.get("display", True):
            win = _safe_call(getattr(session, "CreateModelWindow", None), imported)
            if win is not None:
                _safe_call(getattr(imported, "Display", None))
                _safe_call(getattr(win, "Activate", None))
                _safe_call(getattr(win, "Repaint", None))
                _safe_call(getattr(win, "Refresh", None))

        saved = False
        if payload.get("save", False):
            _safe_call(getattr(imported, "Save", None))
            saved = True

        if target_dir and prev_cwd and payload.get("restore_cwd", False):
            _safe_call(session.ChangeDirectory, prev_cwd)

        return {
            "ok": True,
            "action": action,
            "step_path": str(step_path),
            "model": _model_summary(imported),
            "bbox": _extract_bbox(imported),
            "mass_properties": _extract_mass_properties(imported),
            "updated_parameters": updated_params,
            "saved": saved,
        }

    if action == "assemble_component":
        comp_name = payload.get("component_name")
        if not comp_name:
            return {
                "ok": False,
                "error": "missing_component_name",
                "message": "Provide 'component_name' to assemble into the active assembly.",
            }
        asm = _find_model(session, payload.get("assembly_name"))
        if asm is None or int(_safe_attr(asm, "Type", -1)) != 0:
            return {
                "ok": False,
                "error": "active_assembly_required",
                "message": "An active Creo assembly (.asm) is required for assemble_component.",
            }
        comp = _find_model(session, str(comp_name))
        if comp is None:
            return {
                "ok": False,
                "error": "component_not_found",
                "message": f"Component model {comp_name!r} is not loaded in Creo session.",
            }

        translation = payload.get("translation") or [0.0, 0.0, 0.0]
        tx, ty, tz = float(translation[0]), float(translation[1]), float(translation[2])
        rot = payload.get("rotation_matrix") or [
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
        ]

        matrix = win32com.client.Dispatch("pfcls.pfcMatrix3D")
        for r in range(3):
            for c in range(3):
                matrix.Set(r, c, float(rot[r][c]))
        matrix.Set(3, 0, tx)
        matrix.Set(3, 1, ty)
        matrix.Set(3, 2, tz)
        matrix.Set(0, 3, 0.0)
        matrix.Set(1, 3, 0.0)
        matrix.Set(2, 3, 0.0)
        matrix.Set(3, 3, 1.0)

        tf_factory = win32com.client.Dispatch("pfcls.pfcTransform3D")
        transform = tf_factory.Create(matrix)
        comp_feat = asm.AssembleComponent(comp, transform)
        if payload.get("regenerate", True):
            _safe_call(getattr(asm, "Regenerate", None), None)

        return {
            "ok": True,
            "action": action,
            "assembly": _model_summary(asm),
            "component": _model_summary(comp),
            "feature_id": int(_safe_attr(comp_feat, "Id", -1)),
            "translation": [tx, ty, tz],
        }

    if action == "export_step":
        output_raw = payload.get("output_path") or payload.get("step_path")
        if not output_raw:
            return {
                "ok": False,
                "error": "missing_output_path",
                "message": "Provide 'output_path' (or 'step_path') for export_step.",
            }
        model = _find_model(session, payload.get("model_name"))
        if model is None:
            return {
                "ok": False,
                "error": "model_not_found",
                "message": "No target model available to export.",
            }

        out_path = Path(str(output_raw)).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        flags_factory = win32com.client.Dispatch("pfcls.pfcGeomExportFlags")
        flags = flags_factory.Create()
        flags.AsSolids = True
        flags.AsSurfaces = False
        flags.AsWireframe = False
        flags.AsQuilts = False

        step_factory = win32com.client.Dispatch("pfcls.pfcSTEP3DExportInstructions")
        instr = step_factory.Create(1, flags)
        model.Export(str(out_path), instr)

        return {
            "ok": out_path.is_file(),
            "action": action,
            "model": _model_summary(model),
            "output_path": str(out_path),
            "size_bytes": out_path.stat().st_size if out_path.is_file() else 0,
        }

    if action == "export_pdf":
        output_raw = payload.get("output_path") or payload.get("pdf_path")
        if not output_raw:
            return {
                "ok": False,
                "error": "missing_output_path",
                "message": "Provide 'output_path' for export_pdf.",
            }
        model = _find_model(session, payload.get("model_name"))
        if model is None:
            return {
                "ok": False,
                "error": "model_not_found",
                "message": "No target model available to export as PDF.",
            }
        res = _export_pdf_impl(
            session=session,
            win32com=win32com,
            model=model,
            out_path=Path(str(output_raw)).resolve(),
            launch_viewer=bool(payload.get("launch_viewer", False)),
            color_depth=str(payload.get("color_depth", "mono")),
        )
        res["action"] = action
        return res

    if action == "capture_viewport":
        output_raw = payload.get("output_path")
        if not output_raw:
            return {
                "ok": False,
                "error": "missing_output_path",
                "message": "Provide 'output_path' for capture_viewport.",
            }
        cur_model = _find_model(session, payload.get("model_name"))
        out_path = Path(str(output_raw)).resolve()

        # Creo's ExportRasterImage fails with XToolkitGeneralError on 2D .drw windows.
        # Automatically fall back to silent monochrome PDF export for drawings.
        if cur_model is not None and int(_safe_attr(cur_model, "Type", -1)) == 2:
            pdf_out = out_path if out_path.suffix.lower() == ".pdf" else out_path.with_suffix(".pdf")
            pdf_res = _export_pdf_impl(
                session=session,
                win32com=win32com,
                model=cur_model,
                out_path=pdf_out,
                launch_viewer=False,
                color_depth=str(payload.get("color_depth", "mono")),
            )
            pdf_res["action"] = "capture_viewport"
            pdf_res["fallback"] = "export_pdf_mono"
            return pdf_res

        win = _safe_attr(session, "CurrentWindow")
        if win is None:
            return {
                "ok": False,
                "error": "no_active_window",
                "message": "No active Creo window is available to capture.",
            }

        out_path.parent.mkdir(parents=True, exist_ok=True)
        width_in = float(payload.get("width_in", 10.0))
        height_in = float(payload.get("height_in", 7.5))

        ext = out_path.suffix.lower()
        if ext in (".tif", ".tiff"):
            factory = win32com.client.Dispatch("pfcls.pfcTIFFImageExportInstructions")
        elif ext == ".bmp":
            factory = win32com.client.Dispatch("pfcls.pfcBitmapImageExportInstructions")
        else:
            factory = win32com.client.Dispatch("pfcls.pfcJPEGImageExportInstructions")

        instr = factory.Create(width_in, height_in)
        win.ExportRasterImage(str(out_path), instr)

        return {
            "ok": out_path.is_file(),
            "action": action,
            "output_path": str(out_path),
            "size_bytes": out_path.stat().st_size if out_path.is_file() else 0,
        }

    if action == "get_material":
        model = _find_model(session, payload.get("model_name"))
        if model is None:
            return {
                "ok": False,
                "error": "model_not_found",
                "message": "No active or named Creo part available for get_material.",
            }
        cur_mat = _safe_attr(model, "CurrentMaterial")
        cur_info = None
        if cur_mat is not None:
            cur_info = {
                "name": _safe_attr(cur_mat, "Name"),
                "description": _safe_attr(cur_mat, "Description"),
                "structural_type": _safe_attr(cur_mat, "StructuralMaterialType"),
                "thermal_type": _safe_attr(cur_mat, "ThermalMaterialType"),
            }
        mats: list[str] = []
        mat_seq = _safe_call(getattr(model, "ListMaterials", None))
        if mat_seq is not None:
            for i in range(int(_safe_attr(mat_seq, "Count", 0) or 0)):
                m_obj = mat_seq.Item(i)
                m_name = _safe_attr(m_obj, "Name")
                if m_name:
                    mats.append(str(m_name))
        unit_sys = _safe_call(getattr(model, "GetPrincipalUnits", None))
        return {
            "ok": True,
            "action": action,
            "model": _model_summary(model),
            "current_material": cur_info,
            "available_materials": mats,
            "unit_system": _safe_attr(unit_sys, "Name") if unit_sys is not None else None,
        }

    if action == "set_material":
        material_name = str(payload.get("material_name") or "").strip()
        if not material_name:
            return {
                "ok": False,
                "error": "missing_material_name",
                "message": "Provide 'material_name' for set_material.",
            }
        model = _find_model(session, payload.get("model_name"))
        if model is None:
            return {
                "ok": False,
                "error": "model_not_found",
                "message": "No active or named Creo part available for set_material.",
            }
        mat = _safe_call(getattr(model, "GetMaterial", None), material_name)
        if mat is None:
            mat = _safe_call(getattr(model, "RetrieveMaterial", None), material_name)
        if mat is None and bool(payload.get("create_if_missing", False)):
            mat = _safe_call(getattr(model, "CreateMaterial", None), material_name)
        if mat is None:
            return {
                "ok": False,
                "error": "material_not_found",
                "message": f"Material {material_name!r} could not be retrieved or created in Creo.",
            }
        model.CurrentMaterial = mat
        if payload.get("regenerate", True):
            _safe_call(getattr(model, "Regenerate", None))
        if payload.get("save", False):
            _safe_call(getattr(model, "Save", None))
        cur_mat = _safe_attr(model, "CurrentMaterial")
        unit_sys = _safe_call(getattr(model, "GetPrincipalUnits", None))
        return {
            "ok": True,
            "action": action,
            "model": _model_summary(model),
            "current_material": {
                "name": _safe_attr(cur_mat, "Name") if cur_mat is not None else material_name,
                "description": _safe_attr(cur_mat, "Description") if cur_mat is not None else None,
            },
            "unit_system": _safe_attr(unit_sys, "Name") if unit_sys is not None else None,
        }

    if action == "run_macro":
        macro = payload.get("macro")
        if not isinstance(macro, str) or not macro.strip():
            return {
                "ok": False,
                "error": "missing_macro",
                "message": "Provide non-empty Creo mapkey string 'macro' for run_macro.",
            }
        # Verified Creo 10.0.3.0 crash guardrail: workbench-switching UI macros over async COM
        # trigger EXCEPTION_ACCESS_VIOLATION in libui_sh / libdui_sh.
        unsafe_tokens = ("procmdsimul", "procmdmech", "procmdansys")
        if (not bool(payload.get("allow_unsafe_ui_macro", False))) and any(
            tok in macro.lower() for tok in unsafe_tokens
        ):
            return {
                "ok": False,
                "error": "unsafe_workbench_macro",
                "message": (
                    "Workbench-switching UI macros (e.g. ProCmdSimul) crash Creo 10's UI thread "
                    "(libui_sh) over async COM. Switch to Creo Simulate manually in the GUI or "
                    "replay saved .mdb studies headlessly via cae_run_analysis(solver='creo_simulate')."
                ),
            }
        session.RunMacro(macro)
        cur = _safe_attr(session, "CurrentModel")
        return {
            "ok": True,
            "action": action,
            "macro_executed": True,
            "current_model": _model_summary(cur) if cur is not None else None,
        }

    if action == "execute_python":
        script = payload.get("script")
        if not isinstance(script, str) or not script.strip():
            return {
                "ok": False,
                "error": "missing_script",
                "message": "Provide non-empty Python 'script' for execute_python.",
            }
        model = _find_model(session, payload.get("model_name"))
        user_result: dict[str, Any] = {}
        exec_globals: dict[str, Any] = {
            "__builtins__": __builtins__,
            "conn": conn,
            "session": session,
            "model": model,
            "win32com": win32com,
            "result": user_result,
            "Path": Path,
            "os": os,
        }
        exec(compile(script, "<creo_execute_python>", "exec"), exec_globals)
        cur = _safe_attr(session, "CurrentModel")
        return {
            "ok": True,
            "action": action,
            "result": user_result,
            "current_model": _model_summary(cur) if cur is not None else None,
        }

    return {
        "ok": False,
        "error": "unsupported_action",
        "message": f"Unsupported Creo action: {action!r}",
    }


def _handle_action(payload: dict[str, Any]) -> dict[str, Any]:
    import pythoncom  # type: ignore[import-not-found]
    import win32com.client  # type: ignore[import-not-found]

    timeout_s = int(payload.get("connect_timeout_s", 10))
    pythoncom.CoInitialize()
    conn = None
    try:
        conn = _connect_live(win32com.client, timeout_s=timeout_s)
        return _dispatch_with_session(conn, conn.Session, win32com, payload)
    finally:
        if conn is not None:
            try:
                conn.Disconnect(1)
            except Exception:
                pass
        pythoncom.CoUninitialize()


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        sys.stdout.write(
            json.dumps({"ok": False, "error": "invalid_json_payload", "message": str(exc)})
        )
        return 1

    try:
        response = _handle_action(payload)
    except Exception as exc:
        response = {
            "ok": False,
            "error": "creo_com_error",
            "message": str(exc),
            "traceback": traceback.format_exc(limit=6),
        }

    sys.stdout.write(json.dumps(response, default=str))
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
