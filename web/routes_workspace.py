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
from core.ingest.parser import MAX_FILE_BYTES, import_observations
from core.redo.presentation import analysis_presentation, display_context, saved_source_label
from core.redo.reports import export_csv, export_html, export_results_csv, export_xlsx
from core.redo.versioning import compare_redo_runs, observation_fingerprint
from experiments.registry import get_experiment, list_all_experiments
from web.db import SourceFile, StoredRun, create_redo_draft, get_db_path, get_parent_run, get_run, list_runs_for_experiment, save_run

bp_workspace = Blueprint("workspace", __name__)
_draft_lock = threading.RLock()
_draft_pattern = re.compile(r"[0-9a-f]{32}\Z")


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
    assistant = None
    if run.summary:
        assistant = build_assistant_response(run.summary, plugin.get_diagnostic_rules()).to_dict()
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
    return render_template(
        "workspace.html", plugin=plugin, all_plugins=list_all_experiments(), meta=run.metadata,
        rows=run.observations, rows_data=[row.to_dict() for row in run.observations],
        summary=run.summary.to_dict() if run.summary else None,
        analysis_display=analysis_presentation(plugin.exp_id, run.summary),
        saved_source=saved_source_label(run.metadata, run.source_file is not None),
        display=display_context(run.summary),
        assistant=assistant, ai_safe=bool(data and data.get("ai_safe")),
        draft_id=draft_id, revision=data.get("revision") if data else None,
        csrf_token=_csrf(), history=history,
        issues=issues or (data.get("issues", []) if data else []), selected_tab=tab, comparison=comparison,
        is_saved=draft_id is None and not initial, initial=initial, source_file=run.source_file,
    )


def _form_metadata(plugin, run):
    meta = run.metadata
    method = request.form.get("method_version", "").strip()
    course = request.form.get("course_name", "").strip()
    if not method or method not in plugin.method_versions:
        raise ValueError("請選擇實驗方法版本。")
    if not course:
        raise ValueError("請填寫課程名稱。")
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
    tab = request.args.get("tab", 7, type=int)
    return _render(plugin, run, tab=tab if 1 <= tab <= 7 else 7)


@bp_workspace.post("/experiment/<exp_id>/demo")
def start_demo(exp_id):
    _check_csrf()
    draft_id = _demo(_plugin(exp_id))
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))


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
    columns = ["sample_id", "sample_role", "biological_repeat_id", "technical_repeat_id", "value", "unit"]
    for spec in plugin.get_template_columns():
        if spec["name"] not in columns:
            columns.append(spec["name"])
    output = io.StringIO(newline="")
    csv.writer(output).writerow(columns)
    return send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv",
                     as_attachment=True, download_name=f"{exp_id}-template.csv")


@bp_workspace.post("/experiment/<exp_id>/draft/<draft_id>/import")
def import_file(exp_id, draft_id):
    _check_csrf()
    plugin = _plugin(exp_id)
    with _draft_lock:
        data = _read_draft(exp_id, draft_id)
        run = _deserialize(data)
        if request.form.get("revision") != data["revision"]:
            abort(409, description="草稿已在其他頁面變更；請重新載入後再試。")
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            flash("請選擇 CSV 或 Excel 檔案。", "error")
            return _render(plugin, run, draft_id=draft_id, data=data, tab=2)
        content = upload.stream.read(MAX_FILE_BYTES + 1)
        group = request.form.get("group_id", "").strip() or None
        result = import_observations(io.BytesIO(content), filename=upload.filename, group_id=group,
                                     template_columns=plugin.get_template_columns(), restore_report_csv=True)
        if not result.ok:
            return _render(plugin, run, draft_id=draft_id, data=data, issues=result.issues, tab=2)
        rows = [replace(row, run_id=run.metadata.run_id) for row in result.rows]
        if run.metadata.parent_run_id and rows[0].group_id != run.metadata.group_id:
            flash("重做資料的組別必須與父版本一致；原草稿未變更。", "error")
            return _render(plugin, run, draft_id=draft_id, data=data, tab=2)
        if run.metadata.parent_run_id:
            parent = get_run(run.metadata.parent_run_id)
            if parent is None:
                abort(409, description="找不到父版本，無法確認資料來源。")
            old = Counter(observation_fingerprint(row) for row in parent.observations)
            new = Counter(observation_fingerprint(row) for row in rows)
            if old - new:
                flash("重做匯入包含移除或修改的原始觀測；目前介面尚不支援逐筆排除紀錄，原草稿未變更。", "error")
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
        updated = _serialize(StoredRun(meta, rows, None, SourceFile(Path(upload.filename).name, content)))
        updated["issues"] = [issue.__dict__ for issue in result.issues]
        _write_draft(draft_id, updated)
    flash("匯入完成；請核對條件後執行分析。", "success")
    return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=2))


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
                    raise ValueError("操作事件尚未新增；請先新增紀錄或執行分析。")
                if changed:
                    run = StoredRun(metadata, run.observations, None, run.source_file)
                    data.update(_serialize(run))
                    _write_draft(draft_id, data)
                    flash("草稿條件已更新；請重新執行分析。", "success")
                else:
                    flash("草稿條件沒有變更。", "info")
                return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=3))
            if action == "record":
                if not note:
                    raise ValueError("請填寫操作事件或異常備註。")
                metadata = replace(metadata, operation_events=metadata.operation_events + [
                    {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "note": note}
                ])
                run = StoredRun(metadata, run.observations, None, run.source_file)
                data.update(_serialize(run))
                _write_draft(draft_id, data)
                flash("已新增紀錄；請重新執行分析。", "success")
                return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=3))
            if action == "analyze":
                if not plugin.is_implemented:
                    raise ValueError("此實驗卡帶尚未完成分析，無法分析匯入資料。")
                if not run.observations:
                    raise ValueError("請先載入或匯入觀測資料，再執行分析。")
                if note:
                    metadata = replace(metadata, operation_events=metadata.operation_events + [
                        {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "note": note}
                    ])
                try:
                    summary = plugin.analyze(run.observations, metadata)
                except Exception:
                    current_app.logger.exception("實驗卡帶分析失敗：%s", exp_id)
                    flash("實驗卡帶分析失敗；原草稿未變更，請核對資料並聯絡卡帶負責人。", "error")
                    return _render(plugin, run, draft_id=draft_id, data=data, tab=3)
                if (summary.run_id != metadata.run_id or summary.exp_id != exp_id
                        or summary.method_version != metadata.method_version
                        or summary.status not in {"ok", "needs_info", "error"}):
                    raise ValueError("卡帶回傳的分析摘要與目前版本不符，請聯絡卡帶負責人。")
                run = StoredRun(metadata, run.observations, summary, run.source_file)
                data.update(_serialize(run))
                _write_draft(draft_id, data)
                if summary.status == "error":
                    flash("卡帶回報分析失敗；請查看品質旗標與缺失資料。", "error")
                elif summary.status == "needs_info":
                    flash("分析尚需補充資料；請查看缺失欄位與品質旗標。", "warning")
                else:
                    flash("已完成卡帶分析；請核對品質及資料限制。", "success")
                return redirect(url_for("workspace.draft_view", exp_id=exp_id, draft_id=draft_id, tab=4))
            if changed or note:
                raise ValueError("條件或待新增紀錄尚未分析；請先儲存紀錄並重新執行分析。")
            if run.summary is None:
                raise ValueError("請先完成分析，再保存正式版本。")
            if run.summary.status == "error":
                raise ValueError("分析失敗，請修正問題並重新分析後再保存。")
            if not plugin.is_implemented:
                raise ValueError("此卡帶尚未完成分析，無法保存正式分析版本。")
            saved = save_run(metadata, run.observations, run.summary, source_file=run.source_file,
                             idempotency_key="workspace:" + draft_id + ":" + data["revision"])
        except ValueError as exc:
            flash(str(exc), "error")
            return _render(plugin, run, draft_id=draft_id, data=data, tab=3 if action != "save" else 7)
    flash("分析版本已保存，原始資料未覆寫。", "success")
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
