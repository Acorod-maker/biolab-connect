"""九個實驗共用的工作區與本機草稿流程。"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import math
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import uuid
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, session, url_for

from contracts.schemas import AnalysisSummary, ObservationRow, QualityFlag, RunMetadata, ThreeSentences
from core.ai_assistant.engine import build_assistant_response
from core.ingest.parser import (
    MAX_FILE_BYTES,
    OPTIONAL_COLUMNS,
    REQUIRED_COLUMNS,
    SAMPLE_ROLE_ALIASES,
    import_observations,
    infer_column_mapping,
)
from core.redo.presentation import analysis_presentation, display_context, saved_source_label
from core.redo.reports import export_csv, export_html, export_results_csv, export_xlsx
from core.redo.versioning import compare_redo_runs, observation_fingerprint
from experiments.registry import get_experiment, list_all_experiments
from web.db import SourceFile, StoredRun, create_redo_draft, get_db_path, get_parent_run, get_run, list_runs_for_experiment, save_run

bp_workspace = Blueprint("workspace", __name__)
_draft_lock = threading.RLock()
_draft_pattern = re.compile(r"[0-9a-f]{32}\Z")

FIELD_LABELS_ZH: dict[str, str] = {
    "sample_id": "樣本編號",
    "sample_role": "樣本類型",
    "biological_repeat_id": "生物重複編號",
    "technical_repeat_id": "技術重複編號",
    "known_conc": "已知標準濃度",
    "dilution_factor": "稀釋倍數",
    "value": "量測值",
    "unit": "單位",
    "well_pos": "孔位",
    "time_min": "時間（分）",
    "lane_id": "泳道",
    "wavelength_nm": "量測波長",
    "standard_protein": "標準蛋白種類",
    "reagent_batch": "試劑批次號",
    "reaction_time_min": "反應時間",
    "assay_method": "定量方法",
    "concentration_unit": "標準濃度單位",
    "group_id": "組別",
    "extra": "其他註記",
    "substrate_conc": "受質濃度",
    "condition_val": "pH／溫度數值",
    "background": "背景強度",
    "membrane_id": "膜編號",
    "gene_name": "基因名稱",
    "group_name": "分組名稱",
    "volume_ml": "體積 (mL)",
    "path_length_mode": "量測光徑模式",
    "time_unit": "輸入時間單位",
    "od_linear_upper_limit": "OD 線性上限",
    "fit_mode": "對數期擬合模式",
    "fit_t_start": "手動擬合起點",
    "fit_t_end": "手動擬合終點",
    "pooling_threshold": "分餾合併門檻",
    "target_enzyme": "目標酵素名稱",
    "activity_unit": "酵素活性單位",
    "protein_assay_method": "蛋白定量方法",
}

ROLE_LABELS_ZH: dict[str, str] = {
    "blank": "空白組 (blank)",
    "standard": "標準品 (standard)",
    "unknown": "未知樣本 (unknown)",
    "positive_ctrl": "陽性對照 (positive_ctrl)",
    "negative_ctrl": "無模板／陰性對照 (negative_ctrl)",
    "marker": "分子量標準 Ladder (marker)",
    "reference": "參考／內參 (reference)",
}

_NUMERIC_EXTRA_FIELDS = {"substrate_conc", "condition_val", "background", "volume_ml"}


def _manual_entry_schema(plugin, existing_rows: list[ObservationRow]) -> dict[str, Any]:
    """依各實驗卡帶自動產生「免 CSV 逐筆輸入」欄位定義與智慧預設值。"""
    demo_rows: list[ObservationRow] = []
    try:
        _, demo_rows = plugin.load_demo_dataset()
    except Exception:
        demo_rows = []

    default_unit = existing_rows[-1].unit if existing_rows else (demo_rows[0].unit if demo_rows else "OD")
    demo_roles = []
    for r in demo_rows:
        if r.sample_role not in demo_roles:
            demo_roles.append(r.sample_role)
    all_roles = ["blank", "standard", "unknown", "positive_ctrl", "negative_ctrl", "marker", "reference"]
    ordered_roles = demo_roles + [r for r in all_roles if r not in demo_roles]
    role_options = [{"value": r, "label": ROLE_LABELS_ZH.get(r, r)} for r in ordered_roles]

    extra_keys: list[str] = []
    for r in demo_rows:
        for k in (r.extra or {}):
            if k not in extra_keys:
                extra_keys.append(k)

    standard_numeric = {"known_conc", "dilution_factor", "value", "time_min"}
    fields: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for spec in plugin.get_template_columns():
        name = spec.get("name", "").strip()
        if not name or name in seen_names or name in {"run_id", "group_id"}:
            continue
        seen_names.add(name)
        is_extra = name not in (REQUIRED_COLUMNS | OPTIONAL_COLUMNS)
        input_type = "select" if name == "sample_role" else (
            "number" if (name in standard_numeric or name in _NUMERIC_EXTRA_FIELDS) else "text"
        )
        default_val = ""
        if name == "biological_repeat_id":
            default_val = existing_rows[-1].biological_repeat_id if existing_rows else "B1"
        elif name == "technical_repeat_id":
            default_val = existing_rows[-1].technical_repeat_id if existing_rows else "T1"
        elif name == "unit":
            default_val = default_unit
        elif name == "lane_id":
            default_val = f"L{len(existing_rows) + 1}"
        fields.append({
            "name": name,
            "form_name": f"extra_{name}" if is_extra else name,
            "label": spec.get("label") or FIELD_LABELS_ZH.get(name, name),
            "required": spec.get("required", "") == "必填",
            "hint": spec.get("required", ""),
            "type": input_type,
            "default": default_val,
        })

    if "unit" not in seen_names:
        fields.append({
            "name": "unit",
            "form_name": "unit",
            "label": "單位",
            "required": True,
            "hint": "必填",
            "type": "text",
            "default": default_unit,
        })
        seen_names.add("unit")

    for k in extra_keys:
        if k in seen_names:
            continue
        seen_names.add(k)
        fields.append({
            "name": k,
            "form_name": f"extra_{k}",
            "label": FIELD_LABELS_ZH.get(k, k),
            "required": False,
            "hint": "選填",
            "type": "number" if k in _NUMERIC_EXTRA_FIELDS else "text",
            "default": "",
        })

    return {
        "fields": fields,
        "role_options": role_options,
        "default_unit": default_unit,
    }

FLAG_LABELS_ZH: dict[str, str] = {
    "OUTLIER_RETAINED": "偏離趨勢資料點已保留",
    "REPEAT_INFO_INSUFFICIENT": "重複量測資訊不足",
    "BIOLOGICAL_REPEATS_INSUFFICIENT": "獨立生物重複不足",
    "MISSING_DILUTION": "缺少稀釋倍數",
    "MISSING_FIELD": "缺少必要欄位",
    "OUT_OF_RANGE": "超出標準曲線範圍",
    "NO_EXTRAPOLATION": "超出校正範圍未外插",
    "HIGH_BACKGROUND": "空白背景訊號偏高",
    "HIGH_TECH_CV": "技術重複變異係數偏高",
    "EDGE_EFFECT_SUSPECTED": "疑似 96 孔盤邊緣效應",
    "CURVE_FALLBACK": "擬合模型已自動切換降級",
    "INSUFFICIENT_STANDARDS": "標準品點數不足",
    "NTC_CONTAMINATION": "無模板對照疑似污染",
    "POS_CTRL_FAILED": "陽性對照失敗（未見條帶）",
    "POS_CTRL_SIZE_MISMATCH": "陽性對照片段大小偏離預期",
    "SIZE_MISMATCH_EXPECTED": "樣本片段大小偏離預期",
    "PRIMER_DIMER": "疑似引子二聚體",
    "PRIMER_DIMER_SUSPECTED": "疑似引子二聚體（< 120 bp）",
    "MULTIPLE_BANDS_DETECTED": "同泳道出現多條條帶",
    "OUT_OF_LADDER_RANGE": "超出同膠 Ladder 範圍（不外插）",
    "INSUFFICIENT_LADDER": "同膠 Ladder 條帶不足 2 條",
    "LADDER_NON_MONOTONIC": "Ladder 條帶距離順序異常",
    "SATURATION_RETAINED": "高訊號疑似過曝（已保留）",
    "SIGNAL_SATURATED": "訊號達偵測上限（疑似過曝）",
    "NEGATIVE_NET_SIGNAL": "扣背景後訊號為負值",
    "MISSING_LOADING_CONTROL": "缺少內參蛋白對照",
    "UNSTABLE_LOADING_CONTROL": "內參蛋白強度波動過大",
    "UNSTABLE_LOADING_CTRL": "內參訊號不穩定",
    "SINGLE_MEMBRANE_REPLICATE": "單膜重複不可視為獨立生物重複",
    "SINGLE_MEMBRANE_WARNING": "單膜泳道不可直接充當獨立生物重複",
    "AUTO_REFERENCE_FALLBACK": "已自動選用基準組計算倍數",
    "CQ_ZERO_FORBIDDEN": "未檢出不可填 0",
    "HIGH_OD_UNCORRECTED": "高濁度未核對稀釋倍數",
    "HIGH_OD_UNDILUTED": "高濁度未稀釋（已排除於自動對數期擬合）",
    "PATH_LENGTH_PLATE_NOTE": "96 孔盤光徑線性上限提醒",
    "MEDIUM_CONTAMINATION_SUSPECTED": "空白培養基疑似污染",
    "NON_POSITIVE_OD": "扣空白後 OD 非正值",
    "INSUFFICIENT_TIMEPOINTS": "有效時間點不足",
    "MANUAL_WINDOW_TOO_SMALL": "手動擬合區間點數不足",
    "RECOVERY_OVER_100": "回收率超過 100%",
    "SPECIFIC_ACTIVITY_DROP": "純化後比活性下降",
    "MISSING_VOLUME": "缺少步驟體積",
    "MISSING_PROTEIN_CONC": "缺少蛋白質濃度",
    "UNSATURATED_CURVE": "受質尚未達飽和區間",
    "LOW_R2": "線性擬合度偏低",
    "MODEL_INVALID": "模型參數異常無法推算",
    "INVALID_VALUE": "量測數值無效",
    "NO_DATA": "尚未提供有效觀測資料",
}

ROLE_GUIDE_ITEMS: list[tuple[str, str, str]] = [
    ("blank", "空白 / 空白組", "僅含溶劑或試劑的背景對照，用來扣除背景值"),
    ("standard", "標準品", "已知濃度的標準液（如 BSA 序列稀釋），用來畫標準曲線"),
    ("unknown", "未知樣本 / 待測", "你要量測或估算結果的實驗樣本"),
    ("positive_ctrl", "陽性對照", "預期一定會有訊號的對照組（如 PCR 已知模板）"),
    ("negative_ctrl", "陰性對照 / NTC", "不含目標物或無模板對照，用來檢查是否污染"),
    ("marker", "分子量標準", "電泳 Ladder 或標準分子量標記"),
    ("reference", "參考 / 內參", "參考基因、內參蛋白或校正基準組"),
]


def _extract_raw_headers(content: bytes, filename: str) -> list[str]:
    """安全讀取 CSV 或 Excel 的標題列，供自動對應中文欄名使用。"""
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".csv":
            text = content.decode("utf-8-sig")
            row = next(csv.reader(io.StringIO(text, newline="")), [])
            return [str(cell).strip() for cell in row]
        if suffix == ".xlsx":
            from openpyxl import load_workbook

            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
            try:
                sheet = wb.active
                if sheet is None:
                    return []
                first = next(sheet.iter_rows(max_row=1, values_only=True), ())
                return [str(cell).strip() if cell is not None else "" for cell in first]
            finally:
                wb.close()
    except Exception:
        return []
    return []


def _parse_user_column_mapping() -> dict[str, str]:
    raw = request.form.get("column_mapping", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {str(k).strip(): str(v).strip() for k, v in parsed.items() if str(k).strip() and str(v).strip()}
    except ValueError:
        pass
    return {}


def _template_columns_and_samples(plugin) -> tuple[list[str], list[list[Any]]]:
    """回傳該實驗的友善欄位順序與精選範例數據列（直接覆寫即可上傳）。"""
    core_order = ["group_id", "sample_id", "sample_role", "biological_repeat_id", "technical_repeat_id"]
    columns = list(core_order)
    for spec in plugin.get_template_columns():
        name = spec.get("name", "").strip()
        if name and name not in columns and name != "run_id":
            columns.append(name)
    for required_col in ("value", "unit"):
        if required_col not in columns:
            columns.append(required_col)

    sample_rows: list[list[Any]] = []
    try:
        _, demo_rows = plugin.load_demo_dataset()
    except Exception:
        demo_rows = []
    # 挑出代表性範例列（保留各 sample_role，最多 10 列避免過長）
    picked: list[ObservationRow] = []
    if len(demo_rows) <= 10:
        picked = list(demo_rows)
    else:
        seen_roles: set[str] = set()
        for row in demo_rows:
            if row.sample_role not in seen_roles:
                picked.append(row)
                seen_roles.add(row.sample_role)
        for row in demo_rows:
            if len(picked) >= 10:
                break
            if row not in picked:
                picked.append(row)

    standard_fields = REQUIRED_COLUMNS | OPTIONAL_COLUMNS
    for row in picked:
        row_dict = row.to_dict()
        extra = row_dict.get("extra") or {}
        values: list[Any] = []
        for col in columns:
            if col == "group_id":
                values.append("Group_01")
            elif col in standard_fields:
                val = row_dict.get(col)
                values.append("" if val is None else val)
            else:
                val = extra.get(col)
                values.append("" if val is None else val)
        sample_rows.append(values)
    return columns, sample_rows


def read_draft_summary_for_api(exp_id: str, draft_id: str) -> AnalysisSummary | None:
    """供 /api/assistant 讀取目前草稿的分析摘要（不改動草稿檔案）。"""
    if not draft_id or not _draft_pattern.fullmatch(draft_id):
        return None
    plugin = get_experiment(exp_id)
    if plugin is None:
        return None
    with _draft_lock:
        try:
            with _path(draft_id).open(encoding="utf-8") as handle:
                data = json.load(handle)
        except (FileNotFoundError, OSError, ValueError):
            return None
        if data.get("metadata", {}).get("exp_id") != exp_id:
            return None
        run = _deserialize(data)
        if run.summary is not None:
            return run.summary
        if run.observations and run.metadata.method_version:
            try:
                return plugin.analyze(run.observations, run.metadata)
            except Exception:
                return None
    return None


def append_draft_ai_history(exp_id: str, draft_id: str, entry: dict[str, Any]) -> None:
    """將右側 AI 助手的提問紀錄寫入草稿（不變更 revision，不影響表單併發鎖）。"""
    if not draft_id or not _draft_pattern.fullmatch(draft_id):
        return
    with _draft_lock:
        path = _path(draft_id)
        if not path.exists():
            return
        try:
            with path.open(encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return
        if data.get("metadata", {}).get("exp_id") != exp_id:
            return
        history = list(data.get("ai_history") or [])
        history.append(entry)
        data["ai_history"] = history[-50:]
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
                temp_name = handle.name
                json.dump(data, handle, ensure_ascii=False, allow_nan=False)
            os.replace(temp_name, path)
        finally:
            if temp_name and os.path.exists(temp_name):
                os.unlink(temp_name)


def _plugin(exp_id):
    plugin = get_experiment(exp_id)
    if plugin is None:
        abort(404, description="找不到實驗卡帶")
    return plugin


def _csrf():
    if "workspace_csrf" not in session:
        session["workspace_csrf"] = secrets.token_urlsafe(32)
    return session["workspace_csrf"]


def _check_csrf():
    supplied = request.form.get("csrf_token", "")
    expected = session.get("workspace_csrf", "")
    if not expected or not secrets.compare_digest(supplied, expected):
        abort(400, description="驗證已過期，請重新載入頁面。")


@bp_workspace.before_request
def _limit_upload_size():
    if request.endpoint == "workspace.import_file" and request.content_length is not None:
        if request.content_length > MAX_FILE_BYTES + 128 * 1024:
            abort(413, description="上傳檔案過大，請使用不超過 10 MB 的檔案。")


@bp_workspace.errorhandler(sqlite3.Error)
def _database_error(exc):
    current_app.logger.exception("工作區資料庫操作失敗")
    return "資料庫操作失敗；請確認資料庫可用後重試，原有版本不會被覆寫。", 503


def _path(draft_id):
    if not _draft_pattern.fullmatch(draft_id):
        abort(404)
    db_path = get_db_path().resolve()
    parent = db_path.parent
    root = Path(__file__).resolve().parent.parent
    try:
        parent.relative_to(root)
    except ValueError:
        pass
    else:
        try:
            parent.relative_to(root / "instance")
        except ValueError:
            key = hashlib.sha256(str(db_path).encode("utf-8")).hexdigest()[:16]
            parent = root / "instance" / ("drafts-" + key)
    return parent / "workspace_drafts" / (draft_id + ".json")


def _serialize(run, *, ai_safe=False):
    source = None
    if run.source_file:
        source = {"filename": run.source_file.filename, "content": base64.b64encode(run.source_file.content).decode("ascii")}
    return {"metadata": run.metadata.to_dict(), "rows": [row.to_dict() for row in run.observations],
            "summary": run.summary.to_dict() if run.summary else None, "source": source, "ai_safe": ai_safe}


def _deserialize(data):
    summary = data.get("summary")
    if summary is not None:
        summary = dict(summary)
        summary["quality_flags"] = [QualityFlag(**flag) for flag in summary["quality_flags"]]
        summary["three_sentences"] = ThreeSentences(**summary["three_sentences"])
        summary = AnalysisSummary(**summary)
    source = data.get("source")
    return StoredRun(
        RunMetadata(**data["metadata"]), [ObservationRow(**row) for row in data["rows"]], summary,
        SourceFile(source["filename"], base64.b64decode(source["content"], validate=True)) if source else None,
    )


def _write_draft(draft_id, data):
    path = _path(draft_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    data["revision"] = uuid.uuid4().hex
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temp_name = handle.name
            json.dump(data, handle, ensure_ascii=False, allow_nan=False)
        os.replace(temp_name, path)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)


def _read_draft(exp_id, draft_id):
    try:
        with _path(draft_id).open(encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        abort(404, description="找不到草稿，請重新載入示範或匯入資料。")
    if data["metadata"]["exp_id"] != exp_id:
        abort(404)
    return data


def _demo(plugin):
    metadata, rows = plugin.load_demo_dataset()
    summary = plugin.analyze(rows, metadata)
    draft_id = uuid.uuid4().hex
    run_id = "DRAFT-" + draft_id
    run = StoredRun(replace(metadata, run_id=run_id), [replace(row, run_id=run_id) for row in rows],
                    replace(summary, run_id=run_id))
    data = _serialize(run, ai_safe=True)
    _write_draft(draft_id, data)
    return draft_id


def _render(plugin, run, *, draft_id=None, data=None, issues=(), tab=1, initial=False):
    parent = get_run(run.metadata.parent_run_id) if run.metadata.parent_run_id else None
    comparison = None
    if parent and draft_id is None:
        comparison = compare_redo_runs(parent.metadata, run.metadata, parent.observations, run.observations,
                                       parent.summary, run.summary)
    assistant_summary = run.summary
    if assistant_summary is None:
        assistant_summary = AnalysisSummary(
            run_id=run.metadata.run_id or "PRE-UPLOAD",
            exp_id=plugin.exp_id,
            method_version=run.metadata.method_version or (plugin.method_versions[0] if plugin.method_versions else ""),
            status="ok",
            three_sentences=ThreeSentences(
                what_calculated=plugin.one_line_principle,
                based_on_what=f"需準備：{plugin.input_summary}",
                what_cannot_claim="尚未上傳本次實驗數據；上傳並分析後，小助手將依據你的實際數值協助排查。",
            ),
        )
    assistant = build_assistant_response(assistant_summary, plugin.get_diagnostic_rules()).to_dict()
    history_metadata = list_runs_for_experiment(plugin.exp_id, limit=30)
    source_ids = set()
    if history_metadata:
        with closing(sqlite3.connect(get_db_path().resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'run_source_files'"
            ).fetchone()
            if has_table:
                placeholders = ",".join("?" for _ in history_metadata)
                source_ids = {row[0] for row in conn.execute(
                    f"SELECT run_id FROM run_source_files WHERE run_id IN ({placeholders})",
                    [item.run_id for item in history_metadata],
                )}
    history = [{"meta": item, "has_source_file": item.run_id in source_ids} for item in history_metadata]
    tpl_columns, tpl_samples = _template_columns_and_samples(plugin)
    summary_dict = run.summary.to_dict() if run.summary else None
    quality_issue_count = 0
    if summary_dict:
        quality_issue_count = len(summary_dict.get("quality_flags") or []) + len(summary_dict.get("missing_fields") or [])
    ai_history = list(data.get("ai_history") or []) if data else []
    exp_field_labels = dict(FIELD_LABELS_ZH)
    if plugin.exp_id == "exp05_pcr_gel":
        exp_field_labels["known_conc"] = "Ladder 已知大小 (bp)"
        exp_field_labels["value"] = "遷移距離（無條帶填 0）"
        exp_field_labels["ladder_markers"] = "同膠 DNA Ladder 條帶"
    status_strip = _build_run_status_strip(plugin, run, exp_field_labels)
    return render_template(
        "workspace.html", plugin=plugin, all_plugins=list_all_experiments(), meta=run.metadata,
        rows=run.observations, rows_data=[row.to_dict() for row in run.observations],
        summary=summary_dict,
        analysis_display=analysis_presentation(plugin.exp_id, run.summary),
        saved_source=saved_source_label(run.metadata, run.source_file is not None),
        display=display_context(run.summary),
        status_strip=status_strip,
        assistant=assistant, ai_safe=True,
        ai_history=ai_history, quality_issue_count=quality_issue_count,
        field_labels=exp_field_labels, flag_labels=FLAG_LABELS_ZH,
        role_guide=ROLE_GUIDE_ITEMS,
        manual_schema=_manual_entry_schema(plugin, run.observations),
        template_preview={"columns": tpl_columns, "rows": tpl_samples[:4]},
        draft_id=draft_id, revision=data.get("revision") if data else None,
        csrf_token=_csrf(), history=history,
        issues=issues or (data.get("issues", []) if data else []), selected_tab=tab, comparison=comparison,
        is_saved=draft_id is None and not initial, initial=initial, source_file=run.source_file,
    )


def _build_run_status_strip(plugin, run: StoredRun, field_labels: dict[str, str]) -> dict[str, Any]:
    """組合工作區頂部科學狀態條：方法版本、核心已確認條件、生物重複數 n 與 QC 紅綠燈。"""
    conds = run.metadata.conditions or {}
    highlights: list[dict[str, str]] = []
    seen_keys: set[str] = set()
    for spec in plugin.get_condition_fields():
        key = spec.get("name", "")
        if not key or key in seen_keys:
            continue
        val = conds.get(key)
        if val is None or str(val).strip() == "":
            continue
        seen_keys.add(key)
        label = spec.get("label") or field_labels.get(key, key)
        # 精簡過長標籤（例如括號說明），保留科學關鍵詞
        short_label = label.split("（", 1)[0].split("(", 1)[0].strip()
        val_text = str(val).strip()
        if len(val_text) > 22:
            val_text = val_text[:20] + "…"
        highlights.append({"label": short_label, "value": val_text})
        if len(highlights) >= 3:
            break

    # 計算獨立生物重複數 n（優先計算未知樣本，若無則計算非空白/Ladder 樣本）
    target_rows = [r for r in run.observations if r.sample_role == "unknown"]
    if not target_rows:
        target_rows = [r for r in run.observations if r.sample_role not in {"blank", "marker", "negative_ctrl"}]
    bio_ids = {r.biological_repeat_id.strip() for r in target_rows if (r.biological_repeat_id or "").strip()}
    bio_n = len(bio_ids)

    if run.summary is None:
        qc = {"tone": "pending", "label": "尚未分析"}
    else:
        flags = run.summary.quality_flags or []
        missing = run.summary.missing_fields or []
        blockers = sum(1 for f in flags if f.severity == "blocker")
        warnings = sum(1 for f in flags if f.severity == "warning")
        infos = sum(1 for f in flags if f.severity == "info")
        if blockers > 0 or run.summary.status == "error":
            qc = {"tone": "blocker", "label": f"QC 阻擋 {blockers} 項" if blockers else "QC 分析失敗"}
        elif warnings > 0 or missing:
            count = warnings + len(missing)
            qc = {"tone": "warn", "label": f"QC 提醒 {count} 項"}
        elif infos > 0:
            qc = {"tone": "info", "label": f"QC 通過（附註 {infos}）"}
        else:
            qc = {"tone": "ok", "label": "QC 通過"}

    return {
        "method": run.metadata.method_version or "",
        "highlights": highlights,
        "bio_n": bio_n,
        "qc": qc,
    }


def _form_metadata(plugin, run):
    meta = run.metadata
    method = request.form.get("method_version", "").strip()
    course = request.form.get("course_name", "").strip()
    if not method or method not in plugin.method_versions:
        raise ValueError("請選擇實驗方法。")
    field_names = {spec["name"] for spec in plugin.get_condition_fields()}
    conditions = {name: value for name, value in meta.conditions.items() if name not in field_names}
    for spec in plugin.get_condition_fields():
        name = spec["name"]
        value = request.form.get("condition_" + name, "").strip()
        if not value:
            continue
        if spec["type"] == "number":
            try:
                number = float(value)
            except ValueError as exc:
                raise ValueError(f"{spec['label']} 必須是有效數值。") from exc
            if not math.isfinite(number):
                raise ValueError(f"{spec['label']} 必須是有限數值。")
            conditions[name] = number
        elif spec["type"] == "select":
            if value not in spec.get("options", []):
                raise ValueError(f"{spec['label']} 的選項無效。")
            conditions[name] = value
        else:
            conditions[name] = value
    return replace(meta, course_name=course, method_version=method, conditions=conditions)


@bp_workspace.get("/experiment/<exp_id>")
def experiment_view(exp_id):
    plugin = _plugin(exp_id)
    run = StoredRun(RunMetadata("", exp_id, "", "", ""), [], None)
    return _render(plugin, run, initial=True)


@bp_workspace.get("/experiment/<exp_id>/draft/<draft_id>")
def draft_view(exp_id, draft_id):
    plugin = _plugin(exp_id)
    data = _read_draft(exp_id, draft_id)
    tab = request.args.get("tab", 1, type=int)
    return _render(plugin, _deserialize(data), draft_id=draft_id, data=data, tab=tab if 1 <= tab <= 7 else 1)


@bp_workspace.get("/experiment/<exp_id>/run/<run_id>")
def run_view(exp_id, run_id):
    plugin = _plugin(exp_id)
    run = get_run(run_id)
    if run is None or run.metadata.exp_id != exp_id:
        abort(404)
    tab = request.args.get("tab", 4, type=int)
    return _render(plugin, run, tab=tab if 1 <= tab <= 7 else 4)


@bp_workspace.post("/experiment/<exp_id>/demo")
def start_demo(exp_id):
    _check_csrf()
    draft_id = _demo(_plugin(exp_id))
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=4))


@bp_workspace.post("/experiment/<exp_id>/draft")
def start_draft(exp_id):
    _check_csrf()
    _plugin(exp_id)
    draft_id = uuid.uuid4().hex
    metadata = RunMetadata("DRAFT-" + draft_id, exp_id, "", "", "")
    _write_draft(draft_id, _serialize(StoredRun(metadata, [], None)))
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))


@bp_workspace.get("/experiment/<exp_id>/template.csv")
def template_csv(exp_id):
    plugin = _plugin(exp_id)
    columns, sample_rows = _template_columns_and_samples(plugin)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(columns)
    writer.writerows(sample_rows)
    return send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv",
                     as_attachment=True, download_name=f"{exp_id}-template.csv")


@bp_workspace.get("/experiment/<exp_id>/template.xlsx")
def template_xlsx(exp_id):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    plugin = _plugin(exp_id)
    columns, sample_rows = _template_columns_and_samples(plugin)
    wb = Workbook()
    sheet = wb.active
    sheet.title = "數據填寫表"
    header_fill = PatternFill(start_color="E2F5EE", end_color="E2F5EE", fill_type="solid")
    header_font = Font(bold=True, color="183143")
    sheet.append(columns)
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = header_font
    for row in sample_rows:
        sheet.append(row)

    guide = wb.create_sheet("填寫說明")
    guide.append(["項目", "說明"])
    for cell in guide[1]:
        cell.fill = header_fill
        cell.font = header_font
    guide.append(["使用方式", "直接修改「數據填寫表」中的範例數值後存檔，回到網頁「02 輸入數據」上傳即可。"])
    guide.append(["提醒 1：不要留公式", "請貼上純數值，不要保留 =AVERAGE()、=B2-B1 等 Excel 公式，避免原始量測值被覆蓋。"])
    guide.append(["提醒 2：保留異常點", "偏離趨勢的點位請照實填入，系統會標記提醒而不會自動刪除。"])
    guide.append(["提醒 3：生物重複 vs 技術重複", "同一管樣本分裝測 3 孔 → 生物重複都填 B1、技術重複填 T1 / T2 / T3；3 個獨立培養樣本 → 生物重複填 B1 / B2 / B3。"])
    guide.append(["", ""])
    guide.append(["欄位名稱", "中文意思與填寫要求"])
    spec_map = {s["name"]: s for s in plugin.get_template_columns()}
    for col in columns:
        spec = spec_map.get(col)
        label = spec["label"] if spec else FIELD_LABELS_ZH.get(col, col)
        req = f"（{spec['required']}）" if spec and spec.get("required") else ""
        guide.append([col, f"{label}{req}"])
    guide.append(["", ""])
    guide.append(["sample_role 允許值（英文或中文皆可）", "用途說明"])
    for code, zh_alias, desc in ROLE_GUIDE_ITEMS:
        guide.append([f"{code}（或填：{zh_alias}）", desc])

    output = io.BytesIO()
    wb.save(output)
    wb.close()
    return send_file(
        io.BytesIO(output.getvalue()),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=f"{exp_id}-template.xlsx",
    )


def _extract_upload_or_pasted_csv() -> tuple[bytes, str, bool] | tuple[None, None, bool]:
    """支援檔案上傳（.csv/.xlsx）或直接從 Excel/試算表複製貼上（TSV/CSV）。"""
    pasted = request.form.get("pasted_table", "")
    if pasted and pasted.strip():
        lines = [line for line in pasted.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]
        if not lines:
            return None, None, True
        first_line = lines[0]
        if "\t" in first_line:
            out = io.StringIO(newline="")
            writer = csv.writer(out)
            for row in csv.reader(lines, delimiter="\t"):
                writer.writerow([cell.strip() for cell in row])
            content = out.getvalue().encode("utf-8")
        else:
            content = ("\n".join(lines) + "\n").encode("utf-8")
        if len(content) > MAX_FILE_BYTES:
            return content[: MAX_FILE_BYTES + 1], "pasted_table.csv", True
        return content, "pasted_table.csv", True

    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return None, None, False
    content = upload.stream.read(MAX_FILE_BYTES + 1)
    return content, upload.filename, False


@bp_workspace.post("/experiment/<exp_id>/import")
def direct_import(exp_id):
    """免先手動建立空白草稿，使用者直接上傳檔案或貼上試算表時自動建立草稿並匯入。"""
    _check_csrf()
    plugin = _plugin(exp_id)
    content, filename, is_pasted = _extract_upload_or_pasted_csv()
    empty_run = StoredRun(RunMetadata("", exp_id, "", "", ""), [], None)
    if content is None or not filename:
        flash("請先貼上試算表內容，或選擇 CSV／Excel 檔案。" if is_pasted else "請先選擇 CSV 或 Excel 檔案。", "error")
        return _render(plugin, empty_run, tab=2, initial=True)
    group = request.form.get("group_id", "").strip() or None
    headers = _extract_raw_headers(content, filename)
    mapping = infer_column_mapping(headers, _parse_user_column_mapping())
    result = import_observations(
        io.BytesIO(content),
        filename=filename,
        group_id=group,
        column_mapping=mapping or None,
        template_columns=plugin.get_template_columns(),
        restore_report_csv=True,
    )
    if not result.ok:
        return _render(plugin, empty_run, issues=result.issues, tab=2, initial=True)
    draft_id = uuid.uuid4().hex
    run_id = "DRAFT-" + draft_id
    rows = [replace(row, run_id=run_id) for row in result.rows]
    meta = RunMetadata(run_id, exp_id, "", rows[0].group_id, "", is_synthetic_demo=request.form.get("synthetic") == "yes")
    updated = _serialize(StoredRun(meta, rows, None, SourceFile(Path(filename).name, content)))
    updated["issues"] = [issue.__dict__ for issue in result.issues]
    _write_draft(draft_id, updated)
    source_desc = "貼上批次匯入" if is_pasted else "匯入"
    flash(f"{source_desc}完成，已讀取 {len(rows)} 筆資料！請至「03 條件與紀錄」確認實驗條件後執行分析。", "success")
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))


def _build_manual_observation(plugin, run_id: str, group_id: str, existing_rows: list[ObservationRow]) -> ObservationRow:
    """將網頁「逐筆輸入」表單解析為驗證過的 ObservationRow。"""
    schema = _manual_entry_schema(plugin, existing_rows)
    sample_id = request.form.get("sample_id", "").strip()
    if not sample_id:
        raise ValueError("請填寫樣本編號。")

    raw_role = request.form.get("sample_role", "").strip()
    normalized_role = SAMPLE_ROLE_ALIASES.get(raw_role) or SAMPLE_ROLE_ALIASES.get(raw_role.lower())
    if normalized_role is None:
        raise ValueError("請選擇有效的樣本類型。")

    bio_id = request.form.get("biological_repeat_id", "").strip() or "B1"
    tech_id = request.form.get("technical_repeat_id", "").strip() or "T1"
    unit = request.form.get("unit", "").strip() or schema["default_unit"]

    raw_value = request.form.get("value", "").strip()
    if not raw_value:
        raise ValueError("請填寫量測數值（無條帶可填 0）。")
    try:
        value = float(raw_value)
        if not math.isfinite(value):
            raise ValueError
    except ValueError as exc:
        raise ValueError("量測數值必須為有效數字。") from exc

    def _opt_float(name: str, label: str) -> float | None:
        raw = request.form.get(name, "").strip()
        if not raw:
            return None
        try:
            num = float(raw)
            if not math.isfinite(num):
                raise ValueError
            return num
        except ValueError as exc:
            raise ValueError(f"「{label}」必須為有效數字。") from exc

    known_conc = _opt_float("known_conc", "已知濃度／bp")
    dilution_factor = _opt_float("dilution_factor", "稀釋倍數")
    time_min = _opt_float("time_min", "時間")
    well_pos = request.form.get("well_pos", "").strip() or None
    lane_id = request.form.get("lane_id", "").strip() or None

    extra: dict[str, Any] = {}
    for key, val in request.form.items():
        if not key.startswith("extra_"):
            continue
        extra_name = key.removeprefix("extra_").strip()
        cleaned = val.strip()
        if not extra_name or not cleaned:
            continue
        if extra_name in _NUMERIC_EXTRA_FIELDS:
            try:
                num = float(cleaned)
                if not math.isfinite(num):
                    raise ValueError
                extra[extra_name] = num
            except ValueError as exc:
                raise ValueError(f"「{FIELD_LABELS_ZH.get(extra_name, extra_name)}」必須為有效數字。") from exc
        else:
            extra[extra_name] = cleaned

    return ObservationRow(
        run_id=run_id,
        group_id=group_id,
        sample_id=sample_id,
        sample_role=normalized_role,
        biological_repeat_id=bio_id,
        technical_repeat_id=tech_id,
        value=value,
        unit=unit,
        known_conc=known_conc,
        dilution_factor=dilution_factor,
        well_pos=well_pos,
        time_min=time_min,
        lane_id=lane_id,
        extra=extra,
    )


@bp_workspace.post("/experiment/<exp_id>/add-row")
def direct_add_row(exp_id):
    """免 CSV、免先建草稿：直接逐筆新增第一筆資料時自動建立草稿。"""
    _check_csrf()
    plugin = _plugin(exp_id)
    empty_run = StoredRun(RunMetadata("", exp_id, "", "", ""), [], None)
    draft_id = uuid.uuid4().hex
    run_id = "DRAFT-" + draft_id
    group_id = request.form.get("group_id", "").strip() or "Group_01"
    try:
        row = _build_manual_observation(plugin, run_id, group_id, [])
    except ValueError as exc:
        flash(str(exc), "error")
        return _render(plugin, empty_run, tab=2, initial=True)
    default_method = plugin.method_versions[0] if plugin.method_versions else ""
    meta = RunMetadata(run_id, exp_id, "", group_id, default_method, is_synthetic_demo=False)
    _write_draft(draft_id, _serialize(StoredRun(meta, [row], None)))
    flash(f"已新增第 1 筆資料（{row.sample_id}），可繼續輸入下一筆！", "success")
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))


@bp_workspace.post("/experiment/<exp_id>/draft/<draft_id>/add-row")
def draft_add_row(exp_id, draft_id):
    """於目前草稿中逐筆追加一筆新資料（免重傳 CSV）。"""
    _check_csrf()
    plugin = _plugin(exp_id)
    with _draft_lock:
        data = _read_draft(exp_id, draft_id)
        run = _deserialize(data)
        if request.form.get("revision") != data["revision"]:
            abort(409, description="草稿已在其他頁面變更；請重新載入後再試。")
        group_id = run.metadata.group_id or request.form.get("group_id", "").strip() or "Group_01"
        try:
            row = _build_manual_observation(plugin, run.metadata.run_id, group_id, run.observations)
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))
        rows = list(run.observations) + [row]
        meta = run.metadata
        if not meta.group_id:
            meta = replace(meta, group_id=group_id)
        if not meta.method_version and plugin.method_versions:
            meta = replace(meta, method_version=plugin.method_versions[0])
        updated = _serialize(StoredRun(meta, rows, None, run.source_file))
        updated["ai_history"] = data.get("ai_history", [])
        _write_draft(draft_id, updated)
    flash(f"已新增「{row.sample_id}」（目前共 {len(rows)} 筆），可繼續輸入或前往分析。", "success")
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))


@bp_workspace.post("/experiment/<exp_id>/draft/<draft_id>/delete-row")
def draft_delete_row(exp_id, draft_id):
    """允許在尚未正式儲存的全新草稿中移除誤打的單筆資料（重做草稿不可刪除原版紀錄）。"""
    _check_csrf()
    _plugin(exp_id)
    with _draft_lock:
        data = _read_draft(exp_id, draft_id)
        run = _deserialize(data)
        if request.form.get("revision") != data["revision"]:
            abort(409, description="草稿已在其他頁面變更；請重新載入後再試。")
        if run.metadata.parent_run_id:
            flash("重做草稿不可直接刪除前一版本的原始紀錄。", "error")
            return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))
        try:
            idx = int(request.form.get("row_index", "-1"))
        except ValueError:
            idx = -1
        if idx < 0 or idx >= len(run.observations):
            flash("找不到要刪除的資料列。", "error")
            return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))
        removed = run.observations[idx]
        rows = [r for i, r in enumerate(run.observations) if i != idx]
        updated = _serialize(StoredRun(run.metadata, rows, None, run.source_file))
        updated["ai_history"] = data.get("ai_history", [])
        _write_draft(draft_id, updated)
    flash(f"已移除第 {idx + 1} 列（{removed.sample_id}），目前剩餘 {len(rows)} 筆。", "info")
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))


@bp_workspace.post("/experiment/<exp_id>/draft/<draft_id>/import")
def import_file(exp_id, draft_id):
    _check_csrf()
    plugin = _plugin(exp_id)
    with _draft_lock:
        data = _read_draft(exp_id, draft_id)
        run = _deserialize(data)
        if request.form.get("revision") != data["revision"]:
            abort(409, description="草稿已在其他頁面變更；請重新載入後再試。")
        content, filename, is_pasted = _extract_upload_or_pasted_csv()
        if content is None or not filename:
            flash("請先貼上試算表內容，或選擇 CSV／Excel 檔案。" if is_pasted else "請選擇 CSV 或 Excel 檔案。", "error")
            return _render(plugin, run, draft_id=draft_id, data=data, tab=2)
        group = request.form.get("group_id", "").strip() or None
        headers = _extract_raw_headers(content, filename)
        mapping = infer_column_mapping(headers, _parse_user_column_mapping())
        result = import_observations(io.BytesIO(content), filename=filename, group_id=group,
                                     column_mapping=mapping or None,
                                     template_columns=plugin.get_template_columns(), restore_report_csv=True)
        if not result.ok:
            return _render(plugin, run, draft_id=draft_id, data=data, issues=result.issues, tab=2)
        rows = [replace(row, run_id=run.metadata.run_id) for row in result.rows]
        if run.metadata.parent_run_id and rows[0].group_id != run.metadata.group_id:
            flash("重做資料的組別必須與前一版本一致；原草稿未變更。", "error")
            return _render(plugin, run, draft_id=draft_id, data=data, tab=2)
        if run.metadata.parent_run_id:
            parent = get_run(run.metadata.parent_run_id)
            if parent is None:
                abort(409, description="找不到前一版本，無法確認資料來源。")
            old = Counter(observation_fingerprint(row) for row in parent.observations)
            new = Counter(observation_fingerprint(row) for row in rows)
            if old - new:
                flash("重做草稿不可直接刪除或改寫前一版本的原始量測列；若需補填空白欄位（如稀釋倍數），請直接使用下方表格補填。", "error")
                return _render(plugin, run, draft_id=draft_id, data=data, tab=2)
            meta = replace(run.metadata, is_synthetic_demo=(run.metadata.is_synthetic_demo
                                                            or request.form.get("synthetic") == "yes"))
        elif run.source_file:
            if rows[0].group_id != run.metadata.group_id:
                flash("重新匯入的組別與目前草稿不同；請建立新的空白草稿。原草稿未變更。", "error")
                return _render(plugin, run, draft_id=draft_id, data=data, tab=2)
            meta = replace(run.metadata, is_synthetic_demo=(run.metadata.is_synthetic_demo
                                                            or request.form.get("synthetic") == "yes"))
        else:
            meta = RunMetadata(run.metadata.run_id, exp_id, "", rows[0].group_id, "",
                               is_synthetic_demo=request.form.get("synthetic") == "yes")
        updated = _serialize(StoredRun(meta, rows, None, SourceFile(Path(filename).name, content)))
        updated["issues"] = [issue.__dict__ for issue in result.issues]
        _write_draft(draft_id, updated)
    source_desc = "貼上批次匯入" if is_pasted else "匯入"
    flash(f"{source_desc}完成，共 {len(rows)} 筆資料；請核對條件後執行分析。", "success")
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))


@bp_workspace.post("/experiment/<exp_id>/draft/<draft_id>/edit-rows")
def edit_draft_rows(exp_id, draft_id):
    """允許在草稿中直接補填缺失欄位（如稀釋倍數、已知濃度）或微調草稿儲存格，免回 Excel 重傳。"""
    _check_csrf()
    plugin = _plugin(exp_id)
    with _draft_lock:
        data = _read_draft(exp_id, draft_id)
        run = _deserialize(data)
        if request.form.get("revision") != data["revision"]:
            abort(409, description="草稿已在其他頁面變更；請重新載入後再試。")
        raw_edits = request.form.get("edits_json", "").strip()
        try:
            edits = json.loads(raw_edits) if raw_edits else []
            if not isinstance(edits, list):
                raise ValueError("編輯資料格式不正確。")
        except ValueError:
            flash("無法讀取修改內容，請重試。", "error")
            return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))

        rows = list(run.observations)
        is_redo = bool(run.metadata.parent_run_id)
        numeric_fields = {"known_conc", "dilution_factor", "value", "time_min"}
        text_fields = {"sample_id", "sample_role", "biological_repeat_id", "technical_repeat_id", "unit", "well_pos", "lane_id"}
        allowed_fields = numeric_fields | text_fields
        changed_notes: list[str] = []
        try:
            for item in edits:
                if not isinstance(item, dict):
                    continue
                idx = int(item.get("index", -1))
                field = str(item.get("field", "")).strip()
                raw_val = "" if item.get("value") is None else str(item.get("value")).strip()
                if idx < 0 or idx >= len(rows) or field not in allowed_fields:
                    continue
                current_row = rows[idx]
                old_val = getattr(current_row, field)
                if is_redo and old_val is not None and str(old_val).strip() != "":
                    raise ValueError(f"重做草稿僅能補填原本空白的欄位（第 {idx + 1} 列的「{FIELD_LABELS_ZH.get(field, field)}」已有原始紀錄，不可覆寫）。")
                if field in numeric_fields:
                    if raw_val == "":
                        if field == "value":
                            raise ValueError(f"第 {idx + 1} 列的量測值不可留空。")
                        new_val = None
                    else:
                        num = float(raw_val)
                        if not math.isfinite(num):
                            raise ValueError(f"第 {idx + 1} 列的「{FIELD_LABELS_ZH.get(field, field)}」必須為有效數值。")
                        new_val = num
                elif field == "sample_role":
                    normalized = SAMPLE_ROLE_ALIASES.get(raw_val) or SAMPLE_ROLE_ALIASES.get(raw_val.lower())
                    if normalized is None:
                        raise ValueError(f"第 {idx + 1} 列的樣本類型「{raw_val}」無效。")
                    new_val = normalized
                else:
                    if raw_val == "" and field in {"sample_id", "biological_repeat_id", "technical_repeat_id", "unit"}:
                        raise ValueError(f"第 {idx + 1} 列的「{FIELD_LABELS_ZH.get(field, field)}」不可留空。")
                    new_val = raw_val or None
                if new_val != old_val:
                    rows[idx] = replace(current_row, **{field: new_val})
                    changed_notes.append(f"第 {idx + 1} 列 {current_row.sample_id} 補填 {FIELD_LABELS_ZH.get(field, field)}={new_val}")
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))

        if not changed_notes:
            flash("沒有變更任何欄位。", "info")
            return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))

        meta = run.metadata
        if is_redo:
            meta = replace(meta, operation_events=meta.operation_events + [{
                "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "note": "；".join(changed_notes[:5]) + ("…" if len(changed_notes) > 5 else ""),
            }])
        summary = None
        if meta.method_version and plugin.is_implemented:
            try:
                summary = plugin.analyze(rows, meta)
            except Exception:
                summary = None
        run = StoredRun(meta, rows, summary, run.source_file)
        data.update(_serialize(run))
        _write_draft(draft_id, data)
    if summary is not None:
        flash(f"已更新 {len(changed_notes)} 筆欄位並自動重新分析！", "success")
        return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=4))
    flash(f"已更新 {len(changed_notes)} 筆欄位；請至「03 條件與紀錄」確認實驗方法後執行分析。", "success")
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=3))


@bp_workspace.post("/experiment/<exp_id>/draft/<draft_id>/<action>")
def update_draft(exp_id, draft_id, action):
    _check_csrf()
    if action not in {"analyze", "record", "update", "save"}:
        abort(404)
    plugin = _plugin(exp_id)
    with _draft_lock:
        data = _read_draft(exp_id, draft_id)
        run = _deserialize(data)
        if request.form.get("revision") != data["revision"]:
            abort(409, description="草稿已在其他頁面變更；請重新載入後再試。")
        try:
            metadata = _form_metadata(plugin, run)
            note = request.form.get("event_note", "").strip()
            changed = (metadata.conditions != run.metadata.conditions or metadata.method_version != run.metadata.method_version
                       or metadata.course_name != run.metadata.course_name)
            if action == "update":
                if note:
                    metadata = replace(metadata, operation_events=metadata.operation_events + [
                        {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "note": note}
                    ])
                if changed:
                    run = StoredRun(metadata, run.observations, None, run.source_file)
                    data.update(_serialize(run))
                    _write_draft(draft_id, data)
                    flash("實驗條件已更新，請重新執行分析以更新圖表。", "success")
                elif note:
                    run = StoredRun(metadata, run.observations, run.summary, run.source_file)
                    data.update(_serialize(run))
                    _write_draft(draft_id, data)
                    flash("已儲存過程紀錄。", "success")
                else:
                    flash("條件沒有變動。", "info")
                return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=3))
            if action == "record":
                if not note:
                    raise ValueError("請先輸入過程紀錄或備註內容。")
                metadata = replace(metadata, operation_events=metadata.operation_events + [
                    {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "note": note}
                ])
                # 若只有新增文字紀錄而未改動條件，保留既有分析結果不清空
                kept_summary = None if changed else run.summary
                run = StoredRun(metadata, run.observations, kept_summary, run.source_file)
                data.update(_serialize(run))
                _write_draft(draft_id, data)
                flash("已新增過程紀錄。" if kept_summary is not None else "已新增紀錄與條件變更，請重新執行分析。", "success")
                return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=3))
            if action == "analyze":
                if not plugin.is_implemented:
                    raise ValueError("此實驗尚未開放正式分析。")
                if not run.observations:
                    raise ValueError("請先載入示範或上傳資料，再執行分析。")
                if note:
                    metadata = replace(metadata, operation_events=metadata.operation_events + [
                        {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "note": note}
                    ])
                try:
                    summary = plugin.analyze(run.observations, metadata)
                except Exception:
                    current_app.logger.exception("實驗分析失敗：%s", exp_id)
                    flash("分析過程發生錯誤，原草稿未變更，請檢查資料數值與格式。", "error")
                    return _render(plugin, run, draft_id=draft_id, data=data, tab=3)
                if (summary.run_id != metadata.run_id or summary.exp_id != exp_id
                        or summary.method_version != metadata.method_version
                        or summary.status not in {"ok", "needs_info", "error"}):
                    raise ValueError("分析結果與目前版本不一致，請重新執行分析。")
                run = StoredRun(metadata, run.observations, summary, run.source_file)
                data.update(_serialize(run))
                _write_draft(draft_id, data)
                if summary.status == "error":
                    flash("分析失敗，請至「05 品質與差異」檢查問題與缺少的欄位。", "error")
                elif summary.status == "needs_info":
                    flash("分析資料不足，請至「05 品質與差異」查看缺少的欄位（可回 02 直接補填）。", "warning")
                else:
                    flash("分析完成！可檢視下方圖表，並至「05 品質與差異」確認細節。", "success")
                return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=4))
            if changed or note:
                raise ValueError("條件或紀錄有修改，請先重新執行分析再儲存。")
            if run.summary is None:
                raise ValueError("請先完成分析，再儲存正式版本。")
            if run.summary.status == "error":
                raise ValueError("分析失敗，請修正問題並重新分析後再儲存。")
            if not plugin.is_implemented:
                raise ValueError("此實驗尚未開放正式分析，無法儲存。")
            saved = save_run(metadata, run.observations, run.summary, source_file=run.source_file,
                             idempotency_key="workspace:" + draft_id + ":" + data["revision"])
        except ValueError as exc:
            flash(str(exc), "error")
            return _render(plugin, run, draft_id=draft_id, data=data, tab=3 if action != "save" else 7)
    flash("已儲存正式版本，原始資料保留未覆寫；可至「07 儲存與重做」匯出報告或建立重做。", "success")
    return redirect(url_for("workspace.run_view", exp_id=exp_id, run_id=saved.run_id))


@bp_workspace.post("/experiment/<exp_id>/run/<run_id>/redo")
def redo_run(exp_id, run_id):
    _check_csrf()
    plugin = _plugin(exp_id)
    parent = get_run(run_id)
    if parent is None or parent.metadata.exp_id != exp_id:
        abort(404)
    try:
        draft = create_redo_draft(run_id, request.form.get("reason", ""))
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("workspace.run_view", exp_id=exp_id, run_id=run_id))
    draft_id = draft.metadata.run_id.removeprefix("DRAFT-")
    _write_draft(draft_id, _serialize(draft))
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=3))


@bp_workspace.get("/experiment/<exp_id>/run/<run_id>/export/<kind>")
def export_run(exp_id, run_id, kind):
    plugin = _plugin(exp_id)
    run = get_run(run_id)
    if run is None or run.metadata.exp_id != exp_id:
        abort(404)
    parent = get_parent_run(run_id)
    try:
        if kind == "csv":
            content, mime, extension = export_csv(run), "text/csv", "csv"
        elif kind == "results-csv":
            content, mime, extension = export_results_csv(run), "text/csv", "csv"
        elif kind == "xlsx":
            content, mime, extension = export_xlsx(run, parent), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
        elif kind == "html":
            content, mime, extension = export_html(run, parent, experiment_title=plugin.title).encode("utf-8"), "text/html", "html"
        else:
            abort(404)
    except ValueError as exc:
        current_app.logger.warning("匯出失敗：%s", exc)
        flash(f"無法匯出報告：{exc}", "error")
        return redirect(url_for("workspace.run_view", exp_id=exp_id, run_id=run_id))
    safe_exp = re.sub(r"[^A-Za-z0-9_-]", "_", exp_id)[:80] or "experiment"
    safe_run = re.sub(r"[^A-Za-z0-9_-]", "_", run_id)[:80] or "run"
    created = run.metadata.created_at[:10]
    date = created if re.fullmatch(r"\d{4}-\d{2}-\d{2}", created) else "undated"
    label = {"csv": "observations", "results-csv": "results", "xlsx": "report", "html": "report"}[kind]
    return send_file(io.BytesIO(content), mimetype=mime, as_attachment=True,
                     download_name=f"biolab-{safe_exp}-{safe_run}-{label}-{date}.{extension}")
