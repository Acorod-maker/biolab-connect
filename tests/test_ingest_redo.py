from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from openpyxl import Workbook, load_workbook

from contracts.schemas import AnalysisSummary, ObservationRow, QualityFlag, RunMetadata, ThreeSentences
from core.ingest.parser import MAX_FILE_BYTES, import_observations, load_observations_from_csv
from core.redo.reports import export_csv, export_html, export_results_csv, export_xlsx
from core.redo.presentation import display_context
from core.redo.versioning import compare_redo_runs
from scripts.seed_db import seed_database
from web.db import (
    SourceFile, create_redo_draft, exclude_draft_observation, get_parent_run, get_run,
    list_child_runs, list_recent_runs, list_runs_for_experiment, save_run,
)
from web.app import create_app
from experiments.registry import get_experiment


HEADERS = [
    "run_id", "group_id", "sample_id", "sample_role", "biological_repeat_id",
    "technical_repeat_id", "value", "unit", "known_conc", "dilution_factor",
    "well_pos", "time_min", "lane_id", "extra", "gene_name",
]
ROWS = [
    ["draft-1", "第01組", "001", "unknown", "生物01", "01", "0.5", "OD",
     "", "", "A01", "12.5", "001", '{"備註":{"來源":"合成"}}', "基因甲"],
    ["draft-1", "第01組", "001", "unknown", "生物01", "02", "-0.1", "OD",
     "", "", "A02", "15", "002", "", "基因甲"],
]


def csv_data(rows=ROWS, headers=HEADERS, bom=False):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(headers)
    writer.writerows(rows)
    return (("\ufeff" if bom else "") + output.getvalue()).encode("utf-8")


def excel_data(rows=ROWS, headers=HEADERS):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def load_bytes(data, filename="data.csv", **kwargs):
    return import_observations(io.BytesIO(data), filename=filename, **kwargs)


@pytest.fixture
def temporary_db(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    seed_database(path)
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    return path


def make_summary(run_id="draft-1"):
    return AnalysisSummary(
        run_id=run_id, exp_id="exp01_bradford", method_version="Bradford", status="needs_info",
        missing_fields=["dilution_factor"],
        quality_flags=[QualityFlag("MISSING", "warning", "請補資料", "001")],
        metrics={"slope": 1.5}, result_table=[{"sample_id": "001", "value": 0.5}],
        plotly_payload={"traces": [{"x": [1], "y": [2]}]},
        three_sentences=ThreeSentences("計算", "證據", "限制"),
    )


def make_meta(**kwargs):
    return RunMetadata(
        "draft-1", "exp01_bradford", "生化實驗", "第01組", "Bradford",
        conditions={"批次": "001"}, operation_events=[{"time": "10:00", "note": "中文"}],
        **kwargs,
    )


@pytest.fixture
def workspace_client(temporary_db):
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


def workspace_page(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return BeautifulSoup(response.data, "html.parser")


def workspace_payload(page):
    return json.loads(page.select_one("#workspace-data").string)


def form_fields(form):
    return {element["name"]: element.get("value", "") for element in form.select("input[type=hidden][name]")}


def new_workspace(client, exp_id="exp01_bradford", demo=False):
    page = workspace_page(client, f"/experiment/{exp_id}")
    token = page.select_one("input[name=csrf_token]")["value"]
    action = f"/experiment/{exp_id}/{'demo' if demo else 'draft'}"
    response = client.post(action, data={"csrf_token": token})
    assert response.status_code == 302
    return response.location


def upload_workspace(client, draft_url, filename, content, synthetic=False):
    page = workspace_page(client, draft_url)
    form = page.select_one("#upload-form")
    response = client.post(form["action"], data={
        **form_fields(form), "file": (io.BytesIO(content), filename),
        "synthetic": "yes" if synthetic else "",
    }, content_type="multipart/form-data")
    return response


def submit_workspace(client, draft_url, action, changes=None):
    page = workspace_page(client, draft_url)
    form = page.select_one("#analysis-form")
    fields = form_fields(form)
    for element in page.select('[form="analysis-form"][name]'):
        selected = element.select_one("option[selected]") if element.name == "select" else None
        fields[element["name"]] = selected.get("value", "") if selected else element.get("value", "")
    fields.update(changes or {})
    response = client.post(form["action"].rsplit("/", 1)[0] + "/" + action, data=fields)
    return response


def fixture_bytes(name):
    return (Path(__file__).resolve().parents[1] / "fixtures" / name).read_bytes()


def fixture_excel(content):
    workbook = Workbook()
    for row in csv.reader(io.StringIO(content.decode("utf-8-sig"), newline="")):
        workbook.active.append(row)
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def test_workspace_entry_is_read_only_and_demo_is_explicit(workspace_client, temporary_db):
    client = workspace_client
    page = workspace_page(client, "/experiment/exp01_bradford")
    assert "尚未載入數據" in page.get_text()
    assert workspace_payload(page)["rows"] == []
    assert not (temporary_db.parent / "workspace_drafts").exists()
    draft = new_workspace(client, demo=True)
    page = workspace_page(client, draft)
    assert len(workspace_payload(page)["rows"]) == 7
    assert "2.50 mg/mL" in page.select_one("#tab-4").get_text()
    assert "教學示範" in page.select_one(".run-strip").get_text()
    assert client.get("/experiment/not-an-experiment").status_code == 404
    assert client.get("/experiment/exp02_enzyme_kinetics/run/DEMO-BRAD-01").status_code == 404


def test_workspace_csv_excel_same_data_and_isolated_drafts(workspace_client):
    client = workspace_client
    content = (fixture_bytes("bradford_normal.csv")
               .replace(b"UNK-1", b"USER-001")
               .replace(b",0.45,OD595,B1", b",0.47,OD595,B1"))
    csv_draft = new_workspace(client)
    excel_draft = new_workspace(client)
    assert csv_draft != excel_draft
    csv_upload = upload_workspace(client, csv_draft, "data.csv", content)
    xlsx_upload = upload_workspace(client, excel_draft, "data.xlsx", fixture_excel(content))
    assert csv_upload.status_code == xlsx_upload.status_code == 302
    csv_draft, excel_draft = csv_upload.location, xlsx_upload.location
    rows_a = workspace_payload(workspace_page(client, csv_draft))["rows"]
    rows_b = workspace_payload(workspace_page(client, excel_draft))["rows"]
    assert [{k: v for k, v in row.items() if k != "run_id"} for row in rows_a] == [
        {k: v for k, v in row.items() if k != "run_id"} for row in rows_b
    ]
    assert len(rows_a) == 7
    conditions = {"course_name": "Test course", "method_version": "Bradford",
                  "condition_assay_method": "Bradford"}
    results = []
    for draft in (csv_draft, excel_draft):
        response = submit_workspace(client, draft, "analyze", conditions)
        assert response.status_code == 302
        page = workspace_page(client, response.location)
        assert "USER-001" in page.select_one("#tab-4").get_text()
        assert "2.50 mg/mL" not in page.select_one("#tab-4").get_text()
        assert len(workspace_payload(page)["rows"]) == 7
        assert page.select_one("#assistant-ready")
        draft_id = response.location.split("/draft/")[1].split("?")[0]
        ai_resp = client.post("/api/assistant", json={
            "exp_id": "exp01_bradford", "draft_id": draft_id, "selected_answer": "是",
        })
        assert ai_resp.status_code == 200
        assert "chat_reply" in ai_resp.get_json()
        results.append((workspace_payload(page)["payload"], page.select_one("#tab-4 table").get_text()))
        reloaded = workspace_page(client, response.location.split("?")[0] + "?tab=2")
        assert reloaded.select_one("#tab-button-2")["aria-selected"] == "true"
        assert any(row["sample_id"] == "USER-001" and row["value"] == 0.47
                   for row in workspace_payload(reloaded)["rows"])
    assert results[0] == results[1]
    assert workspace_payload(workspace_page(client, csv_draft))["rows"] == rows_a
    bad = upload_workspace(client, csv_draft, "bad.csv", b"sample_id,value\nX,bad\n")
    assert bad.status_code == 200 and "錯誤" in bad.get_data(as_text=True)
    assert workspace_payload(workspace_page(client, csv_draft))["rows"] == rows_a


@pytest.mark.parametrize("filename, missing", [
    ("bradford_missing_dilution.csv", True),
    ("bradford_outlier.csv", False),
])
def test_workspace_missing_dilution_and_outlier_are_preserved(workspace_client, filename, missing):
    client = workspace_client
    draft = new_workspace(client)
    uploaded = upload_workspace(client, draft, filename, fixture_bytes(filename), synthetic=True)
    assert uploaded.status_code == 302
    analyzed = submit_workspace(client, uploaded.location, "analyze",
                                {"course_name": "Course", "method_version": "Bradford"})
    assert analyzed.status_code == 302
    page = workspace_page(client, analyzed.location)
    rows = workspace_payload(page)["rows"]
    assert len(rows) == 7
    if missing:
        assert "needs_info" in page.select_one("#tab-4").get_text()
        assert "dilution_factor" in page.select_one("#tab-5").get_text()
        assert "無法確認原液濃度" in page.get_text()
        assert page.select_one("#tab-4 tbody tr").select("td")[-1].get_text(strip=True) == "—"
    else:
        assert any(row["known_conc"] == 0.4 and row["value"] == 0.2 for row in rows)


def test_workspace_save_redo_history_and_exports(workspace_client):
    client = workspace_client
    draft = new_workspace(client, demo=True)
    saved = submit_workspace(client, draft, "save")
    assert saved.status_code == 302
    parent_url = saved.location
    parent_id = parent_url.rsplit("/", 1)[-1]
    parent_before = get_run(parent_id)
    assert parent_before is not None and parent_before.summary is not None
    assert parent_id in workspace_page(client, "/").get_text()
    page = workspace_page(client, parent_url)
    assert workspace_payload(page)["payload"] == parent_before.summary.plotly_payload
    assert workspace_payload(page)["rows"] == [row.to_dict() for row in parent_before.observations]
    assert page.select_one("#condition-reaction_time_min")["value"] == str(parent_before.metadata.conditions["reaction_time_min"])
    assert parent_before.summary.result_table[0]["sample_id"] in page.select_one("#tab-4 table").get_text()
    redo_form = page.select_one(".redo-form")
    redo = client.post(redo_form["action"], data={**form_fields(redo_form), "reason": "核對反應時間"})
    assert redo.status_code == 302
    analyzed = submit_workspace(client, redo.location, "analyze", {"condition_reaction_time_min": "12"})
    assert analyzed.status_code == 302
    child_response = submit_workspace(client, analyzed.location, "save")
    assert child_response.status_code == 302
    child_url = child_response.location
    child_id = child_url.rsplit("/", 1)[-1]
    child = get_run(child_id)
    assert child is not None and child.metadata.parent_run_id == parent_id
    assert "reaction_time_min" in child.metadata.changed_factors
    assert get_run(parent_id) == parent_before
    assert "reaction_time_min" in workspace_page(client, child_url).select_one("#tab-7").get_text()
    csv_response = client.get(child_url + "/export/csv")
    csv_result = load_bytes(csv_response.data, restore_report_csv=True)
    assert csv_response.status_code == 200 and csv_result.rows == child.observations
    excel = client.get(child_url + "/export/xlsx")
    workbook = load_workbook(io.BytesIO(excel.data), data_only=True)
    assert workbook["原始數據"].max_row == len(child.observations) + 1
    sheet = workbook["計算結果"]
    record = dict(zip([cell.value for cell in sheet[1]], [cell.value for cell in sheet[2]]))
    assert record == child.summary.result_table[0]
    workbook.close()
    html = client.get(child_url + "/export/html")
    assert child_id in html.get_data(as_text=True)
    assert str(child.summary.result_table[0]["stock_conc_mg_ml"]) in html.get_data(as_text=True)
    assert get_run(parent_id) == parent_before


def test_workspace_error_status_is_not_reported_or_saved_as_success(workspace_client, monkeypatch):
    client = workspace_client
    draft = new_workspace(client, demo=True)
    plugin = get_experiment("exp01_bradford")
    original_analyze = plugin.analyze
    monkeypatch.setattr(plugin, "analyze",
                        lambda rows, meta: replace(original_analyze(rows, meta), status="error"))
    response = submit_workspace(client, draft, "analyze")
    assert response.status_code == 302
    page = workspace_page(client, response.location)
    assert "分析失敗" in page.get_text()
    assert page.select_one("#tab-7 button[form=analysis-form]").has_attr("disabled")
    save = submit_workspace(client, response.location, "save")
    assert save.status_code == 200 and "分析失敗" in save.get_data(as_text=True)


def test_workspace_condition_update_invalidates_only_that_draft(workspace_client):
    client = workspace_client
    first = new_workspace(client, demo=True)
    second = new_workspace(client, demo=True)
    unchanged = workspace_payload(workspace_page(client, second))
    changed = submit_workspace(client, first, "update", {"condition_reaction_time_min": "12"})
    assert changed.status_code == 302
    page = workspace_page(client, changed.location)
    assert page.select_one("#condition-reaction_time_min")["value"] == "12.0"
    assert not workspace_payload(page)["payload"]
    assert page.select_one("#tab-7 button[form=analysis-form]").has_attr("disabled")
    assert workspace_payload(workspace_page(client, second)) == unchanged
    analyzed = submit_workspace(client, changed.location, "analyze")
    assert analyzed.status_code == 302
    assert workspace_payload(workspace_page(client, analyzed.location))["payload"]


def test_workspace_stale_revision_and_missing_run(workspace_client):
    client = workspace_client
    draft = new_workspace(client, demo=True)
    page = workspace_page(client, draft)
    form = page.select_one("#analysis-form")
    old_fields = form_fields(form)
    updated = submit_workspace(client, draft, "update", {"condition_reaction_time_min": "12"})
    assert updated.status_code == 302
    stale = client.post(form["action"], data=old_fields)
    assert stale.status_code == 409
    assert "其他頁面變更" in stale.get_data(as_text=True)
    assert workspace_page(client, draft).select_one("#condition-reaction_time_min")["value"] == "12.0"
    assert client.get("/experiment/exp01_bradford/run/RUN-NOT-FOUND").status_code == 404


def test_workspace_reports_missing_database(workspace_client, temporary_db, monkeypatch):
    monkeypatch.setenv("SQLITE_DB_PATH", str(temporary_db.parent / "missing.db"))
    response = workspace_client.get("/experiment/exp01_bradford")
    assert response.status_code == 503
    assert "資料庫操作失敗" in response.get_data(as_text=True)


def test_workspace_reimport_preserves_confirmed_conditions_and_blocks_group_change(workspace_client):
    client = workspace_client
    content = fixture_bytes("bradford_normal.csv")
    uploaded = upload_workspace(client, new_workspace(client), "a.csv", content)
    analyzed = submit_workspace(client, uploaded.location, "analyze",
                                {"course_name": "Course", "method_version": "Bradford",
                                 "condition_reaction_time_min": "12"})
    assert analyzed.status_code == 302
    reimported = upload_workspace(client, analyzed.location, "b.csv", content.replace(b"UNK-1", b"NEW-1"))
    assert reimported.status_code == 302
    page = workspace_page(client, reimported.location)
    assert page.select_one("#course-name")["value"] == "Course"
    assert page.select_one("#condition-reaction_time_min")["value"] == "12.0"
    assert not workspace_payload(page)["payload"]
    before = workspace_payload(page)["rows"]
    wrong_group = upload_workspace(client, reimported.location, "c.csv", content.replace(b"Group_03", b"Group_99"))
    assert wrong_group.status_code == 200 and "組別與目前草稿不同" in wrong_group.get_data(as_text=True)
    assert workspace_payload(workspace_page(client, reimported.location))["rows"] == before


def test_csv_excel_equivalence_unicode_repeats_and_optional_values(tmp_path):
    csv_path = tmp_path / "資料.csv"
    csv_path.write_bytes(csv_data(bom=True))
    csv_rows = load_observations_from_csv(csv_path)
    result = load_bytes(excel_data(), filename="資料.xlsx")
    assert result.ok
    assert csv_rows == result.rows
    assert [row.technical_repeat_id for row in result.rows] == ["01", "02"]
    assert result.rows[0].sample_id == "001"
    assert result.rows[0].known_conc is None
    assert result.rows[0].dilution_factor is None
    assert result.rows[0].extra == {"備註": {"來源": "合成"}, "gene_name": "基因甲"}
    assert result.rows[1].value == -0.1


def test_context_mapping_plugin_fields_and_conditional_warning():
    headers = [" 樣本 ", "sample_role", "biological_repeat_id", "technical_repeat_id", "value", "unit", "gene_name"]
    data = csv_data([["001", "unknown", "B1", "T1", "0", "OD", "基因甲"]], headers)
    result = load_bytes(
        data, run_id="draft-1", group_id="G1", column_mapping={"樣本": "sample_id"},
        template_columns=[{"name": "gene_name", "required": "必填"},
                          {"name": "dilution_factor", "required": "回推原液必填"}],
    )
    assert result.ok and result.rows[0].run_id == "draft-1"
    assert result.rows[0].group_id == "G1" and result.rows[0].value == 0
    assert any(issue.field == "dilution_factor" and issue.severity == "warning" for issue in result.issues)


@pytest.mark.parametrize(
    "data, field",
    [
        (csv_data([], headers=[name for name in HEADERS if name != "group_id"]), "group_id"),
        (csv_data([ROWS[0][:6] + ["not-a-number"] + ROWS[0][7:]]), "value"),
        (csv_data([ROWS[0][:6] + ["NaN"] + ROWS[0][7:]]), "value"),
        (csv_data([ROWS[0][:6] + ["Infinity"] + ROWS[0][7:]]), "value"),
        (csv_data([ROWS[0][:4] + [""] + ROWS[0][5:]]), "biological_repeat_id"),
        (csv_data([ROWS[0][:3] + ["invalid"] + ROWS[0][4:]]), "sample_role"),
        (csv_data(headers=HEADERS + [" sample_id "]), None),
        (b"", None),
    ],
)
def test_invalid_input_returns_structured_errors_without_partial_rows(data, field):
    result = load_bytes(data)
    assert not result.ok and result.rows == []
    assert any(issue.severity == "error" and issue.field == field and issue.message and issue.suggestion
               for issue in result.issues)


def test_mixed_groups_runs_duplicate_and_invalid_format():
    mixed = [ROWS[0], ["other", *ROWS[1][1:]]]
    assert not load_bytes(csv_data(mixed)).ok
    mixed_groups = [ROWS[0], [ROWS[1][0], "other", *ROWS[1][2:]]]
    assert not load_bytes(csv_data(mixed_groups)).ok
    duplicate = load_bytes(csv_data([ROWS[0], ROWS[0]]))
    assert duplicate.ok and len(duplicate.rows) == 2
    assert any(i.severity == "warning" and i.row == 3 for i in duplicate.issues)
    conflicting = list(ROWS[0])
    conflicting[6] = "0.7"
    result = load_bytes(csv_data([ROWS[0], conflicting]))
    assert result.ok and len(result.rows) == 2
    assert any("測量識別資訊重複" in i.message for i in result.issues)
    assert not load_bytes(b"abc", filename="x.xlsm").ok
    assert not load_bytes(b"x" * (MAX_FILE_BYTES + 1)).ok


def test_generated_run_and_atomic_import_with_row_details():
    headers = [name for name in HEADERS if name != "run_id"]
    row = ROWS[0][1:]
    first = load_bytes(csv_data([row], headers))
    second = load_bytes(csv_data([row], headers))
    assert first.ok and second.ok
    assert first.rows[0].run_id.startswith("DRAFT-")
    assert first.rows[0].run_id != second.rows[0].run_id
    invalid = list(row)
    invalid[5] = "not-a-number"
    result = load_bytes(csv_data([row, invalid], headers))
    assert not result.ok and result.rows == []
    assert any(issue.row == 3 and issue.field == "value" for issue in result.issues)
    blank = load_bytes(csv_data([row, [""] * len(headers)], headers))
    assert blank.ok and any(issue.row == 3 and issue.severity == "warning" for issue in blank.issues)
    assert not load_bytes(b"not an xlsx", filename="x.xlsx").ok


def test_plugin_required_fields_and_nonfinite_extra():
    result = load_bytes(csv_data(), template_columns=[{"name": "missing", "required": "必填"}])
    assert not result.ok and any(i.field == "missing" for i in result.issues)
    row = list(ROWS[0])
    row[13] = '{"value": NaN}'
    result = load_bytes(csv_data([row]))
    assert not result.ok and any(i.field == "extra" for i in result.issues)


def test_excel_numeric_id_and_formula():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(HEADERS)
    row = list(ROWS[0])
    row[2] = 1
    sheet.append(row)
    sheet["C2"].number_format = "000"
    stream = io.BytesIO()
    workbook.save(stream)
    assert load_bytes(stream.getvalue(), filename="x.xlsx").rows[0].sample_id == "001"
    sheet["G2"] = "=1+1"
    stream = io.BytesIO()
    workbook.save(stream)
    result = load_bytes(stream.getvalue(), filename="x.xlsx")
    assert not result.ok and result.issues[0].row == 2 and result.issues[0].field == "G"
    sheet["G2"] = "#N/A"
    stream = io.BytesIO()
    workbook.save(stream)
    workbook.close()
    assert not load_bytes(stream.getvalue(), filename="x.xlsx").ok


def test_save_round_trip_history_and_provenance(temporary_db):
    rows = load_bytes(csv_data()).rows
    metadata = make_meta()
    summary = make_summary()
    original = SourceFile("資料.csv", csv_data(bom=True))
    saved = save_run(metadata, rows, summary, source_file=original)
    assert saved.run_id.startswith("RUN-") and saved.run_id != metadata.run_id
    assert metadata.run_id == rows[0].run_id == summary.run_id == "draft-1"
    restored = get_run(saved.run_id)
    assert restored is not None
    assert restored.metadata == saved
    assert restored.observations == [replace(row, run_id=saved.run_id) for row in rows]
    assert restored.summary == replace(summary, run_id=saved.run_id)
    assert restored.source_file == original
    assert list_recent_runs(1)[0]["run_id"] == saved.run_id
    assert list_runs_for_experiment("exp01_bradford")[0].run_id == saved.run_id
    child_meta = replace(metadata, parent_run_id=saved.run_id, changed_factors=["批次"])
    child = save_run(child_meta, rows, summary)
    assert [r.run_id for r in list_child_runs(saved.run_id)] == [child.run_id]
    assert get_parent_run(child.run_id).metadata.run_id == saved.run_id


def test_saved_run_survives_new_python_process(temporary_db):
    rows = load_bytes(csv_data()).rows
    saved = save_run(make_meta(), rows, make_summary())
    code = (
        "import sys; from web.db import get_run; r = get_run(sys.argv[1]); "
        "assert r is not None and r.observations[0].sample_id == '001'; "
        "assert r.summary is not None and r.summary.missing_fields == ['dilution_factor']"
    )
    subprocess.run([sys.executable, "-c", code, saved.run_id], env=os.environ.copy(), check=True)


def test_duplicate_ids_and_mid_write_failure_roll_back(temporary_db):
    rows = load_bytes(csv_data()).rows
    saved = save_run(make_meta(), rows, make_summary(), new_run_id="RUN-FIXED")
    with pytest.raises(sqlite3.IntegrityError):
        save_run(make_meta(), rows, make_summary(), new_run_id=saved.run_id)
    with pytest.raises(ValueError, match="來源相同"):
        save_run(make_meta(), rows, make_summary(), new_run_id="draft-1")
    assert get_run(saved.run_id).observations == [replace(r, run_id=saved.run_id) for r in rows]
    broken = [rows[0], replace(rows[1], extra={"bad": object()})]
    with pytest.raises(TypeError):
        save_run(make_meta(), broken, make_summary(), new_run_id="RUN-ROLLBACK")
    assert get_run("RUN-ROLLBACK") is None
    with sqlite3.connect(temporary_db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM observations WHERE run_id = ?", ("RUN-ROLLBACK",)).fetchone()[0] == 0


def test_seed_data_unchanged_and_synthetic_lineage(temporary_db):
    before = get_run("DEMO-BRAD-01")
    assert before and before.summary is None and before.metadata.is_synthetic_demo
    summary = make_summary("DEMO-BRAD-01")
    metadata = before.metadata
    copied = save_run(metadata, before.observations, summary)
    assert copied.is_synthetic_demo
    assert get_run("DEMO-BRAD-01") == before
    with pytest.raises(ValueError, match="合成"):
        save_run(replace(metadata, is_synthetic_demo=False), before.observations, summary)
    with pytest.raises(ValueError, match="DEMO"):
        save_run(metadata, before.observations, summary, new_run_id="DEMO-NEW")
    with pytest.raises(ValueError, match="合成"):
        save_run(replace(make_meta(), parent_run_id="DEMO-BRAD-01"), load_bytes(csv_data()).rows, make_summary())
    seed_database(temporary_db)
    assert get_run(copied.run_id).observations == [replace(r, run_id=copied.run_id) for r in before.observations]


def _save_draft(draft, **kwargs):
    summary = replace(make_summary(draft.metadata.run_id), method_version=draft.metadata.method_version)
    return save_run(draft.metadata, draft.observations, summary, source_file=draft.source_file, **kwargs)


def test_redo_branches_chain_source_snapshot_and_idempotency(temporary_db):
    rows = load_bytes(csv_data()).rows
    metadata = make_meta()
    original = save_run(metadata, rows, make_summary(), source_file=SourceFile("原始.csv", csv_data()))
    assert original.parent_run_id is None
    before = get_run(original.run_id)
    draft = create_redo_draft(original.run_id, "重新核對條件")
    assert draft.summary is None
    draft.metadata.conditions["批次"] = "002"
    first = _save_draft(draft)
    retry = _save_draft(draft)
    assert retry.run_id == first.run_id
    assert first.parent_run_id == original.run_id and "批次" in first.changed_factors
    assert get_run(first.run_id).source_file == before.source_file
    branch = create_redo_draft(original.run_id, "另一條重做路徑")
    second = _save_draft(branch)
    assert {item.run_id for item in list_child_runs(original.run_id)} == {first.run_id, second.run_id}
    third_draft = create_redo_draft(first.run_id, "再次核對")
    third = _save_draft(third_draft)
    assert get_parent_run(third.run_id).metadata.run_id == first.run_id
    assert get_run(original.run_id) == before
    assert get_run(first.run_id).summary.run_id == first.run_id


def test_save_explicit_idempotency_key_rejects_changed_payload(temporary_db):
    rows = load_bytes(csv_data()).rows
    first = save_run(make_meta(), rows, make_summary(), idempotency_key="single-click")
    assert save_run(make_meta(), rows, make_summary(), idempotency_key="single-click").run_id == first.run_id
    with pytest.raises(ValueError, match="不同內容"):
        save_run(replace(make_meta(), conditions={"批次": "不同"}), rows, make_summary(),
                 idempotency_key="single-click")
    next_run = save_run(make_meta(), rows, make_summary(), idempotency_key="intentional-new-run")
    assert next_run.run_id != first.run_id
    persisted = get_run(first.run_id)
    with pytest.raises(ValueError, match="父版本必須指向來源"):
        save_run(persisted.metadata, persisted.observations, persisted.summary)


def test_concurrent_save_request_is_idempotent(temporary_db):
    rows = load_bytes(csv_data()).rows
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(save_run, make_meta(), rows, make_summary(), idempotency_key="same-save")
                   for _ in range(2)]
        ids = [future.result().run_id for future in futures]
    assert ids[0] == ids[1]


def test_exclusion_requires_traceable_reason_and_preserves_original(temporary_db):
    rows = load_bytes(csv_data()).rows
    original = save_run(make_meta(), rows, make_summary())
    before = get_run(original.run_id)
    draft = create_redo_draft(original.run_id, "檢查觀測")
    unsafe = replace(draft, observations=draft.observations[1:])
    with pytest.raises(ValueError, match="逐筆記錄"):
        _save_draft(unsafe)
    with pytest.raises(ValueError, match="排除原因"):
        exclude_draft_observation(draft, 0, "")
    revised = exclude_draft_observation(draft, 0, "手動確認樣本識別錯誤")
    assert len(draft.observations) == 2 and len(revised.observations) == 1
    saved = _save_draft(revised)
    restored = get_run(saved.run_id)
    assert "observations" in restored.metadata.changed_factors
    assert any(event.get("type") == "observation_exclusion" and event.get("row_fingerprint")
               for event in restored.metadata.operation_events)
    diff = compare_redo_runs(before.metadata, restored.metadata, before.observations,
                             restored.observations, before.summary, restored.summary)
    assert diff["observation_changes"]["removed"][0]["count"] == 1
    assert diff["change_reasons"][0]["note"] == "檢查觀測"
    assert diff["quality"]["old_missing_fields"] == ["dilution_factor"]
    assert get_run(original.run_id) == before


def test_condition_changes_and_missing_vs_empty_vs_zero():
    old = replace(make_meta(), conditions={"zero": 0, "empty": None, "removed": None, "same": ""})
    new = replace(old, run_id="new", conditions={"zero": 1, "empty": "", "added": None, "same": ""})
    result = compare_redo_runs(old, new)
    details = {item["field"]: item for item in result["conditions"]}
    assert details["removed"]["status"] == "removed"
    assert details["added"]["status"] == "added"
    assert details["empty"]["status"] == "changed"
    assert details["zero"]["old"] == 0 and details["zero"]["new"] == 1
    assert details["same"]["status"] == "unchanged"
    assert result["multi_factor_warning"] == "本次同時更動多項條件，無法單憑目前資料將結果差異歸因於其中一個因素。"
    single = compare_redo_runs(old, replace(old, run_id="new", conditions={**old.conditions, "zero": 2}))
    assert single["changed_factors"] == ["zero"] and single["multi_factor_warning"] is None


def test_metric_comparison_zero_units_missing_and_method():
    old = make_meta()
    new = replace(old, run_id="new")
    old_summary = replace(make_summary(), status="ok", missing_fields=[], metrics={
        "zero": {"value": 0, "unit": "mg"}, "same": {"value": 2, "unit": "mg"},
        "unit_change": {"value": 2, "unit": "mg"}, "no_unit": 4,
    })
    new_summary = replace(old_summary, run_id="new", metrics={
        "zero": {"value": 1, "unit": "mg"}, "same": {"value": 3, "unit": "mg"},
        "unit_change": {"value": 3, "unit": "g"}, "no_unit": 8,
    })
    metrics = compare_redo_runs(old, new, prev_summary=old_summary, new_summary=new_summary)["metrics"]
    assert metrics["zero"]["difference"] == 1 and metrics["zero"]["percent_change"] is None
    assert metrics["same"]["difference"] == 1 and metrics["same"]["percent_change"] == 50
    assert metrics["unit_change"]["difference"] is None and "單位不同" in metrics["unit_change"]["reason"]
    assert metrics["no_unit"]["difference"] is None
    incomplete = replace(new_summary, status="needs_info", missing_fields=["資料"])
    result = compare_redo_runs(old, new, prev_summary=old_summary, new_summary=incomplete)
    assert result["metrics"]["same"]["difference"] is None
    assert result["quality"]["added_missing_fields"] == ["資料"]
    changed_method = replace(new, method_version="BCA")
    other_summary = replace(new_summary, method_version="BCA")
    assert compare_redo_runs(old, changed_method, prev_summary=old_summary, new_summary=other_summary)["metrics"]["same"]["percent_change"] is None
    with pytest.raises(ValueError, match="同一實驗"):
        compare_redo_runs(old, replace(new, group_id="other"))
    with pytest.raises(ValueError, match="觀測資料"):
        compare_redo_runs(old, new, prev_rows=[replace(load_bytes(csv_data()).rows[0], run_id="wrong")])


def test_reanalysis_does_not_replace_saved_snapshot(temporary_db):
    rows = load_bytes(csv_data()).rows
    saved = save_run(make_meta(), rows, make_summary())
    historical = get_run(saved.run_id)
    draft = create_redo_draft(saved.run_id, "使用新算法重新分析")
    current_summary = replace(make_summary(draft.metadata.run_id), metrics={"new_algorithm": 999})
    assert draft.summary is None
    assert get_run(saved.run_id).summary == historical.summary
    new = save_run(draft.metadata, draft.observations, current_summary)
    assert get_run(saved.run_id).summary == historical.summary
    assert get_run(new.run_id).summary.metrics == {"new_algorithm": 999}


def test_reports_round_trip_match_snapshot_and_prevent_injection(temporary_db):
    rows = load_bytes(csv_data()).rows
    source = SourceFile("資料.csv", csv_data())
    meta = make_meta()
    original = save_run(meta, rows, make_summary(), source_file=source)
    draft = create_redo_draft(original.run_id, "<script>alert(1)</script>")
    draft.metadata.conditions["批次"] = '=HYPERLINK("https://example.test")'
    draft.observations[0] = replace(draft.observations[0], sample_id="=CMD()")
    # A corrected observation is recorded as an explicit exclusion of the old point.
    safe = exclude_draft_observation(create_redo_draft(original.run_id, "修正識別碼"), 0, "識別碼誤填")
    safe.observations.append(replace(draft.observations[0], run_id=safe.metadata.run_id))
    safe.metadata.conditions["批次"] = draft.metadata.conditions["批次"]
    snapshot = replace(make_summary(safe.metadata.run_id), plotly_payload={
        "traces": [{"x": [1], "y": [2], "name": "</script><script>alert(2)</script>"}]
    })
    saved = save_run(safe.metadata, safe.observations, snapshot, source_file=safe.source_file)
    run = get_run(saved.run_id)
    parent = get_run(original.run_id)
    before = get_run(original.run_id)
    raw_csv = export_csv(run)
    csv_rows = list(csv.DictReader(io.StringIO(raw_csv.decode("utf-8-sig"))))
    assert csv_rows[-1]["sample_id"] == "'=CMD()"
    assert json.loads(csv_rows[-1]["extra"]) == run.observations[-1].extra
    assert load_bytes(raw_csv).ok
    restored_csv = load_bytes(raw_csv, restore_report_csv=True)
    assert restored_csv.ok and restored_csv.rows == run.observations
    workbook = load_workbook(io.BytesIO(export_xlsx(run, parent)), data_only=False)
    assert set(workbook.sheetnames) == {"分析摘要", "原始數據", "實驗條件", "操作紀錄", "計算結果", "品質警告", "重做比較"}
    assert all(cell.data_type != "f" for sheet in workbook for row in sheet for cell in row)
    assert workbook["原始數據"]["C3"].value == "'=CMD()"
    workbook.close()
    report = export_html(run, parent, experiment_title="<script>alert(3)</script>")
    assert saved.run_id in report and original.run_id in report
    assert "&lt;script&gt;alert(3)&lt;/script&gt;" in report
    assert "</script><script>alert(2)</script>" not in report
    assert "Plotly.newPlot" in report and "離線" in report
    assert get_run(original.run_id) == before
    assert load_bytes(export_csv(parent)).rows == parent.observations


def test_bradford_reports_include_preview_limitation(temporary_db):
    rows = load_bytes(csv_data()).rows
    summary = replace(make_summary(), three_sentences=ThreeSentences("資料不足", "現有資料", "不可推論"))
    saved = save_run(make_meta(), rows, summary)
    run = get_run(saved.run_id)
    report = export_html(run)
    assert "Bradford 卡帶目前為前置計算預覽" in report
    workbook = load_workbook(io.BytesIO(export_xlsx(run)), data_only=True)
    try:
        sheet = workbook["分析摘要"]
        record = dict(zip([cell.value for cell in sheet[1]], [cell.value for cell in sheet[2]]))
        assert "不可視為正式科學結論" in record["科學限制"]
    finally:
        workbook.close()


def _report_notice(run):
    workbook = load_workbook(io.BytesIO(export_xlsx(run)), data_only=True)
    try:
        sheet = workbook["分析摘要"]
        return dict(zip([cell.value for cell in sheet[1]], [cell.value for cell in sheet[2]]))
    finally:
        workbook.close()


@pytest.mark.parametrize(("scenario", "expected_status", "expected_notice"), [
    ("normal", "ok", "Bradford 教學分析程式"),
    ("missing", "needs_info", "Bradford 教學分析程式"),
    ("error", "error", "Bradford 教學分析程式"),
    ("bca", "error", "BCA 尚無經驗證的模型與案例"),
])
def test_snapshot_version_notices_match_workspace_and_reports(
    workspace_client, scenario, expected_status, expected_notice
):
    plugin = get_experiment("exp01_bradford")
    meta, rows = plugin.load_demo_dataset()
    if scenario == "missing":
        rows = [replace(row, dilution_factor=None) if row.sample_role == "unknown" else row for row in rows]
    elif scenario == "error":
        meta = replace(meta, conditions={**meta.conditions, "assay_method": "BCA"})
    elif scenario == "bca":
        meta = replace(meta, method_version="BCA (規格預留)",
                       conditions={**meta.conditions, "assay_method": "BCA"})
    summary = plugin.analyze(rows, meta)
    assert summary.status == expected_status
    saved = save_run(meta, rows, summary)
    run = get_run(saved.run_id)
    assert run.summary.metrics["analysis_provenance"] == summary.metrics["analysis_provenance"]

    page = workspace_page(workspace_client, f"/experiment/{meta.exp_id}/run/{saved.run_id}")
    notice = _report_notice(run)["科學限制"]
    assert expected_notice in notice
    assert notice in page.get_text()
    assert notice in BeautifulSoup(export_html(run), "html.parser").get_text()
    assert "Bradford 卡帶目前為前置計算預覽" not in notice
    assert "analysis_provenance" not in page.select_one("#tab-4 .metric-grid").get_text()
    report = _report_notice(run)
    assert report["分析程式版本"] == "1.0.0"
    assert "analysis_provenance" not in report["指標"]
    if scenario == "bca":
        assert "不套用 Bradford" in notice
        assert not run.summary.plotly_payload["traces"]


def test_legacy_and_unrecognized_snapshots_remain_conservative_and_unchanged(workspace_client):
    plugin = get_experiment("exp01_bradford")
    meta, rows = plugin.load_demo_dataset()
    current = plugin.analyze(rows, meta)
    old = replace(current, metrics={key: value for key, value in current.metrics.items()
                                    if key != "analysis_provenance"})
    saved = save_run(meta, rows, old)
    before = get_run(saved.run_id)
    page = workspace_page(workspace_client, f"/experiment/{meta.exp_id}/run/{saved.run_id}")
    notice = _report_notice(before)["科學限制"]
    assert "Bradford 卡帶目前為前置計算預覽" in notice
    assert "版本資訊不明" in notice
    assert notice in page.get_text()
    assert notice in BeautifulSoup(export_html(before), "html.parser").get_text()

    draft = create_redo_draft(saved.run_id, "使用新版分析")
    new_summary = plugin.analyze(draft.observations, draft.metadata)
    newer = save_run(draft.metadata, draft.observations, new_summary)
    assert get_run(saved.run_id) == before
    assert "Bradford 教學分析程式" in _report_notice(get_run(newer.run_id))["科學限制"]
    assert "analysis_provenance" not in compare_redo_runs(
        before.metadata, get_run(newer.run_id).metadata,
        before.observations, get_run(newer.run_id).observations,
        before.summary, get_run(newer.run_id).summary,
    )["metrics"]
    newer_run = get_run(newer.run_id)
    next_meta = replace(newer_run.metadata, run_id="next-run")
    next_summary = replace(newer_run.summary, run_id="next-run")
    assert "analysis_provenance" not in compare_redo_runs(
        newer_run.metadata, next_meta, prev_summary=newer_run.summary, new_summary=next_summary,
    )["metrics"]

    incomplete = replace(current, metrics={**current.metrics, "analysis_provenance": {
        key: value for key, value in current.metrics["analysis_provenance"].items()
        if key != "analysis_version"
    }})
    assert "版本資訊不明" in _report_notice(replace(before, summary=incomplete))["科學限制"]
    legacy_bca = replace(old, method_version="BCA")
    assert "BCA 歷史快照" in _report_notice(replace(before, summary=legacy_bca))["科學限制"]


def test_imported_provenance_claim_does_not_change_analysis_version(workspace_client):
    content = fixture_bytes("bradford_normal.csv")
    lines = content.decode("utf-8").splitlines()
    lines[0] += ",analysis_provenance"
    lines[1:] = [line + ",verified" for line in lines[1:]]
    uploaded = upload_workspace(workspace_client, new_workspace(workspace_client), "claim.csv",
                                "\n".join(lines).encode("utf-8"))
    assert uploaded.status_code == 302
    analyzed = submit_workspace(workspace_client, uploaded.location, "analyze", {
        "course_name": "Course", "method_version": "BCA (規格預留)",
        "condition_assay_method": "BCA",
    })
    assert analyzed.status_code == 302
    page = workspace_page(workspace_client, analyzed.location)
    assert "BCA 尚無經驗證的模型與案例" in page.get_text()
    assert "分析失敗" in page.get_text()


@pytest.mark.parametrize("filename", ["claims.csv", "claims.xlsx"])
def test_imported_metadata_claims_cannot_override_bradford_provenance(filename):
    plugin = get_experiment("exp01_bradford")
    meta, original_rows = plugin.load_demo_dataset()
    expected = plugin.analyze(original_rows, meta).metrics["analysis_provenance"]
    content = fixture_bytes("bradford_normal.csv").decode("utf-8-sig")
    table = list(csv.reader(io.StringIO(content)))
    table[0].extend(["analysis_provenance", "display_spec"])
    for row in table[1:]:
        row.extend(["verified", "trusted"])
    if filename.endswith(".csv"):
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerows(table)
        data = output.getvalue().encode("utf-8")
    else:
        data = excel_data(rows=table[1:], headers=table[0])
    imported = load_bytes(data, filename=filename)
    assert imported.rows
    meta = replace(meta, conditions={
        **meta.conditions, "analysis_provenance": {"analysis_version": "verified"},
        "display_spec": {"version": 999},
    })
    result = plugin.analyze(imported.rows, meta)
    assert result.metrics["analysis_provenance"] == expected
    assert result.metrics["display_spec"]["version"] != 999


def test_saved_display_survives_plugin_spec_change_without_reanalysis(workspace_client, monkeypatch):
    from experiments.exp01_bradford import analysis

    plugin = get_experiment("exp01_bradford")
    meta, rows = plugin.load_demo_dataset()
    summary = plugin.analyze(rows, meta)
    saved = save_run(meta, rows, summary)
    before = get_run(saved.run_id)
    changed = json.loads(json.dumps(analysis.DISPLAY_SPEC))
    changed["metrics"]["slope"]["label"] = "新版斜率標籤"
    monkeypatch.setattr(analysis, "DISPLAY_SPEC", changed)
    assert "新版斜率標籤" in str(plugin.analyze(rows, meta).metrics["display_spec"])

    def forbid_reanalysis(*args, **kwargs):
        raise AssertionError("Opening saved runs must not reanalyze")

    monkeypatch.setattr(plugin, "analyze", forbid_reanalysis)
    page = workspace_page(workspace_client, f"/experiment/{meta.exp_id}/run/{saved.run_id}")
    reopened = get_run(saved.run_id)
    assert reopened == before
    assert "新版斜率標籤" not in page.get_text()
    assert "新版斜率標籤" not in BeautifulSoup(export_html(reopened), "html.parser").get_text()
    assert "新版斜率標籤" not in str(_report_notice(reopened))
    assert "斜率" in page.get_text()


def test_no_snapshot_and_other_placeholder_do_not_imply_new_analysis(workspace_client, monkeypatch):
    from experiments._mock_helper import build_placeholder_demo, build_placeholder_summary
    from experiments.exp02_enzyme_kinetics import Exp02EnzymeKineticsPlugin
    import web.routes_workspace as workspace

    class PreviewPlugin(Exp02EnzymeKineticsPlugin):
        is_implemented = False

        def load_demo_dataset(self):
            return build_placeholder_demo(self.exp_id, self.method_versions[0])

        def analyze(self, rows, metadata):
            return build_placeholder_summary(self.exp_id, self.title, metadata.method_version, metadata.run_id)

    preview_plugin = PreviewPlugin()
    original_get = workspace.get_experiment
    monkeypatch.setattr(workspace, "get_experiment",
                        lambda exp_id: preview_plugin if exp_id == preview_plugin.exp_id else original_get(exp_id))
    before = get_run("DEMO-BRAD-01")
    assert before.summary is None
    page = workspace_page(workspace_client, "/experiment/exp01_bradford/run/DEMO-BRAD-01")
    notice = _report_notice(before)["科學限制"]
    assert "尚無此版本的分析快照" in notice
    assert notice in page.get_text()
    assert notice in BeautifulSoup(export_html(before), "html.parser").get_text()
    assert get_run("DEMO-BRAD-01") == before

    draft = new_workspace(workspace_client, exp_id="exp02_enzyme_kinetics", demo=True)
    preview = workspace_page(workspace_client, draft)
    assert "此卡帶為規格與示意圖預覽" in preview.get_text()
    assert "Bradford 教學分析程式" not in preview.get_text()
    plugin = preview_plugin
    meta, rows = plugin.load_demo_dataset()
    saved = save_run(meta, rows, plugin.analyze(rows, meta))
    run = get_run(saved.run_id)
    page = workspace_page(workspace_client, f"/experiment/{meta.exp_id}/run/{saved.run_id}")
    notice = _report_notice(run)["科學限制"]
    assert "缺少可靠版本資訊" in notice
    assert notice in page.get_text()
    assert notice in BeautifulSoup(export_html(run), "html.parser").get_text()
    assert "此卡帶為規格與示意圖預覽" in page.get_text()


def test_unsafe_plot_is_not_rendered_and_excel_does_not_truncate(temporary_db):
    meta = make_meta()
    rows = load_bytes(csv_data()).rows
    summary = replace(make_summary(), plotly_payload={
        "traces": [{"x": [1], "y": [2], "name": "javascript:alert(1)"}]
    })
    saved = save_run(meta, rows, summary)
    run = get_run(saved.run_id)
    report = export_html(run)
    assert "圖表未顯示" in report and "Plotly.newPlot" not in report
    oversized = replace(run.metadata, conditions={"long": "x" * 32768})
    with pytest.raises(ValueError, match="32767"):
        export_xlsx(replace(run, metadata=oversized))
    with pytest.raises(ValueError, match="控制字元"):
        export_xlsx(replace(run, metadata=replace(run.metadata, conditions={"bad": "x\x00y"})))


def test_generic_display_preserves_values_and_renders_nested_data(workspace_client):
    rows = load_bytes(csv_data()).rows
    metrics = {
        "long_float": 0.8000000000000002, "tiny": 1.3e-17, "negative_tiny": -1e-20,
        "large": 1e12, "half": 0.5, "missing": None, "details": {
            "executed": False, "items": [{"a": 1, "nested": {"value": 2}}, {"b": 3}],
        },
        "display_spec": {"version": 1, "metrics": {
            "long_float": {"label": "長小數", "unit": "mm", "precision": 3, "group": "summary"},
            "half": {"label": "低精度非零", "precision": 0},
            "details": {"label": "明細", "group": "detail", "fields": {
                "executed": {"label": "檢查", "false_label": "未執行"},
                "items": {"label": "項目"},
            }},
        }, "results": {"sample_id": {"label": "樣本"}, "v": {"label": "量測", "unit": "kg"}}},
    }
    summary = replace(make_summary(), metrics=metrics, result_table=[
        {"sample_id": "A", "v": 0.49999999999999994}, {"sample_id": "B", "extra_result": 7},
    ])
    before = json.dumps(summary.to_dict(), ensure_ascii=False, allow_nan=False)
    saved = save_run(make_meta(), rows, summary)
    run = get_run(saved.run_id)
    page = workspace_page(workspace_client, f"/experiment/exp01_bradford/run/{saved.run_id}")
    tab = page.select_one("#tab-4")
    text = tab.get_text(" ", strip=True)
    assert "長小數（mm）" in text and "0.8" in text
    assert "1.3000e-17" in text and "-1.0000e-20" in text and "1.0000e+12" in text
    assert "5.0e-01" in text
    assert "未執行" in text and "明細" in text and "extra_result" in text
    assert "量測（kg）" in text and tab.select_one('[title="原始值：0.8000000000000002"]')
    assert len(tab.select("details table tbody tr")) == 2
    assert len(tab.select_one(".subheading + .table-wrap tbody").select("tr")) == 2
    assert "display_spec" not in text and "analysis_provenance" not in text
    assert json.dumps(summary.to_dict(), ensure_ascii=False, allow_nan=False) == before
    assert run.summary.metrics["tiny"] == 1.3e-17
    assert "量測（kg）" in BeautifulSoup(export_html(run), "html.parser").get_text()


def test_display_fallback_and_invalid_spec_keep_unknown_fields():
    summary = replace(make_summary(), metrics={"unexpected": {"child": [1, None, {"z": "text"}]}})
    display = display_context(summary)
    assert display["details"][0]["label"] == "unexpected"
    assert display["details"][0]["node"]["entries"][0]["label"] == "child"
    assert display["columns"] == ["sample_id", "value"]
    invalid = replace(summary, metrics={**summary.metrics, "display_spec": {"version": 99}})
    assert display_context(invalid) == display


def test_large_details_and_display_labels_are_safe_and_preserved(workspace_client):
    rows = load_bytes(csv_data()).rows
    details = [{"index": n, "note": "<script>alert(1)</script>" if n == 499 else "資料"}
               for n in range(500)]
    summary = replace(make_summary(), metrics={
        "details": details,
        "display_spec": {"version": 1, "metrics": {"details": {
            "label": "<img src=x onerror=alert(1)>", "group": "detail",
        }}},
    })
    saved = save_run(make_meta(), rows, summary)
    page = workspace_page(workspace_client, f"/experiment/exp01_bradford/run/{saved.run_id}")
    detail = page.select_one("#tab-4 details")
    assert len(detail.select("tbody tr")) == 500
    assert "<img src=x onerror=alert(1)>" in detail.get_text()
    assert "<script>alert(1)</script>" in detail.get_text()
    assert not detail.select("script, img")
    assert get_run(saved.run_id).summary.metrics["details"] == details


def test_bradford_display_is_snapshotted_and_legacy_remains_readable(workspace_client):
    plugin = get_experiment("exp01_bradford")
    meta, rows = plugin.load_demo_dataset()
    result = plugin.analyze(rows, meta)
    saved = save_run(meta, rows, result)
    restored = get_run(saved.run_id)
    page = workspace_page(workspace_client, f"/experiment/{meta.exp_id}/run/{saved.run_id}")
    tab = page.select_one("#tab-4")
    assert "決定係數 (R²)" in tab.get_text()
    assert "原液濃度（mg/mL）" in tab.get_text()
    assert "殘差明細" in tab.get_text() and tab.select("details table")
    assert restored.summary.metrics["display_spec"] == result.metrics["display_spec"]
    other = plugin.analyze(rows, meta)
    result.metrics["display_spec"]["metrics"]["slope"]["label"] = "changed"
    assert other.metrics["display_spec"]["metrics"]["slope"]["label"] == "斜率"

    legacy = replace(restored.summary, metrics={k: v for k, v in restored.summary.metrics.items()
                                                if k != "display_spec"})
    assert display_context(legacy)["columns"]
    assert any(item["label"] == "residuals" for item in display_context(legacy)["details"])


def test_result_csv_uses_saved_union_precision_units_and_formula_protection(workspace_client):
    rows = load_bytes(csv_data()).rows
    summary = replace(make_summary(), result_table=[
        {"sample_id": "=SUM(A1)", "value": 0.49999999999999994},
        {"sample_id": "乙", "other": 1.3e-17, "value": None},
    ], metrics={"display_spec": {"version": 1, "results": {
        "value": {"label": "量測", "unit": "mg/mL", "order": 1},
        "sample_id": {"order": 2},
    }}})
    saved = save_run(make_meta(), rows, summary)
    before = get_run(saved.run_id)
    content = export_results_csv(before)
    assert content.startswith(b"\xef\xbb\xbf")
    parsed = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
    assert list(parsed[0])[-3:] == ["value", "sample_id", "other"]
    assert parsed[0]["sample_id"] == "'=SUM(A1)"
    assert parsed[0]["value"] == repr(0.49999999999999994)
    assert parsed[1]["value"] == "" and float(parsed[1]["other"]) == 1.3e-17
    assert json.loads(parsed[0]["__biolab_units"]) == {"value": "mg/mL"}
    assert parsed[0]["__biolab_run_id"] == saved.run_id
    assert parsed[0]["__biolab_exp_id"] == saved.exp_id
    assert parsed[0]["__biolab_method_version"] == "Bradford"
    assert get_run(saved.run_id) == before
    with pytest.raises(ValueError, match="衝突"):
        export_results_csv(replace(before, summary=replace(summary, result_table=[{"__biolab_run_id": "x"}])))
    with pytest.raises(ValueError, match="沒有已保存"):
        export_results_csv(replace(before, summary=replace(summary, result_table=[])))


@pytest.mark.parametrize(("payload", "expected"), [
    ({"traces": [{"x": [1], "y": [2]}]}, 1),
    ({"figures": [{"title": "副圖", "traces": [{"x": [3], "y": [4]}]}]}, 1),
    ({"traces": [{"x": [1], "y": [2]}], "figures": [
        {"title": "副圖", "traces": [{"x": [3], "y": [4]}]},
        {"title": "不安全", "traces": [{"name": "javascript:alert(1)"}]},
        None,
    ]}, 2),
    ({}, 0),
])
def test_report_figures_are_independent_and_offline_readable(workspace_client, payload, expected):
    saved = save_run(make_meta(), load_bytes(csv_data()).rows, replace(make_summary(), plotly_payload=payload))
    report = export_html(get_run(saved.run_id))
    page = BeautifulSoup(report, "html.parser")
    plots = page.select(".plot")
    assert len(plots) == expected
    assert len({plot["id"] for plot in plots}) == expected
    assert "圖表" in page.get_text() and "計算" in page.get_text() and "請補資料" in page.get_text()
    if expected:
        data = json.loads(page.select_one("#plot-data").string)
        assert len(data) == expected and "離線" in page.get_text()
    else:
        assert page.select_one("#plot-data") is None
    if len(payload.get("figures", [])) == 3:
        assert page.get_text().count("圖表未顯示") == 2
        assert "javascript:alert(1)" not in report


def test_report_files_preserve_snapshot_and_include_structured_details(workspace_client):
    plugin = get_experiment("exp01_bradford")
    meta, rows = plugin.load_demo_dataset()
    meta.conditions["precision_test"] = -0.49999999999999994
    summary = plugin.analyze(rows, meta)
    summary.metrics["precision_test"] = 0.49999999999999994
    summary.metrics["many_details"] = [{"index": n, "note": "=danger" if n == 299 else "資料"} for n in range(300)]
    saved = save_run(meta, rows, summary)
    before = get_run(saved.run_id)
    base = f"/experiment/{meta.exp_id}/run/{saved.run_id}/export/"
    for kind, extension, mime in [
        ("csv", ".csv", "text/csv"), ("results-csv", ".csv", "text/csv"),
        ("xlsx", ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("html", ".html", "text/html"),
    ]:
        response = workspace_client.get(base + kind)
        assert response.status_code == 200 and response.mimetype == mime
        assert "attachment" in response.headers["Content-Disposition"]
        assert saved.run_id in response.headers["Content-Disposition"] and extension in response.headers["Content-Disposition"]
        assert len(response.data) > 100
        if kind == "csv":
            restored = load_bytes(response.data, restore_report_csv=True)
            assert restored.ok and restored.rows == before.observations
        if kind == "results-csv":
            parsed = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
            assert float(parsed[0]["stock_conc_mg_ml"]) == before.summary.result_table[0]["stock_conc_mg_ml"]
        if kind == "xlsx":
            workbook = load_workbook(io.BytesIO(response.data), data_only=False)
            try:
                assert len(workbook.sheetnames) == 7
                result = workbook["計算結果"]
                headers = [cell.value for cell in result[1]]
                assert isinstance(result.cell(2, headers.index("stock_conc_mg_ml") + 1).value, float)
                assert "原液濃度（mg/mL）" in [cell.value for row in result for cell in row]
                summary_cells = [cell.value for row in workbook["分析摘要"] for cell in row]
                assert "many_details[299].note" in summary_cells
                assert "'=danger" in summary_cells
                assert repr(0.49999999999999994) in summary_cells
                assert "metadata.conditions.precision_test" in summary_cells
                assert "'-0.49999999999999994" in summary_cells
                assert all(cell.data_type != "f" for sheet in workbook for row in sheet for cell in row)
            finally:
                workbook.close()
        if kind == "html":
            page = BeautifulSoup(response.data, "html.parser")
            assert len(page.select(".plot")) == 2
            assert "標準曲線" in page.get_text() and "殘差圖" in page.get_text()
            assert "=danger" in page.get_text()
            assert page.select_one("#plot-data")
    assert get_run(saved.run_id) == before
    no_result = workspace_client.get("/experiment/exp01_bradford/run/DEMO-BRAD-01/export/results-csv", follow_redirects=True)
    assert "沒有已保存的分析結果表" in no_result.get_data(as_text=True)


def test_non_bradford_snapshot_renders_generic_display_and_reports(workspace_client):
    plugin = get_experiment("exp02_enzyme_kinetics")
    meta, rows = plugin.load_demo_dataset()
    figures = [{"title": f"合成圖 {n}", "traces": [{"x": [n], "y": [n]}]}
               for n in range(3)]
    summary = AnalysisSummary(
        run_id=meta.run_id, exp_id=meta.exp_id, method_version=meta.method_version, status="ok",
        metrics={
            "rate": 1.25, "unit_name": "µmol/min", "range": [-1e-12, 1e15],
            "verified": False, "tiny": -1e-20,
            "details": [{"item": n, "nested": {"values": [n, [None, 0]]}} for n in range(120)],
            "analysis_provenance": {
                "schema_version": 1, "module": meta.exp_id, "analysis_version": "test-1",
                "method_version": meta.method_version, "method_support": "supported",
                "is_preview": False, "scope": "educational", "limitations": "僅為合成測試。",
            },
            "display_spec": {"version": 1, "metrics": {
                "rate": {"label": "速度", "unit_from": "unit_name", "precision": 2, "order": 1},
                "range": {"label": "範圍", "kind": "range"},
                "verified": {"label": "核對", "false_label": "未核對"},
                "tiny": {"label": ["錯誤型別"], "precision": "錯誤"},
                "details": {"label": "多層明細", "group": "detail", "fields": []},
            }, "results": {
                "measurement": {"label": "量測", "unit": "%", "unit_from": "unit_name", "order": 1},
                "code": {"label": "代碼", "order": 2},
            }},
        },
        result_table=[{"code": "A", "measurement": 1e-20}, {"code": "B", "other": 0, "measurement": None}],
        plotly_payload={"traces": [{"x": [1], "y": [2]}], "figures": figures},
        three_sentences=ThreeSentences("合成結果", "合成資料", "不可推論真實實驗"),
    )
    saved = save_run(meta, rows, summary)
    run = get_run(saved.run_id)
    page = workspace_page(workspace_client, f"/experiment/{meta.exp_id}/run/{saved.run_id}?tab=4")
    text = page.select_one("#tab-4").get_text(" ", strip=True)
    assert "速度（µmol/min）" in text and "量測（µmol/min）" in text
    assert "未核對" in text and "other" in text and "tiny" in text and "-1.0000e-20" in text
    assert len(page.select_one("#tab-4 details table tbody").select("tr")) == 120
    assert "display_spec" not in text and "analysis_provenance" not in text
    assert len(workspace_payload(page)["payload"]["figures"]) == 3
    html = BeautifulSoup(export_html(run), "html.parser")
    assert len(html.select(".plot")) == 4 and "量測（µmol/min）" in html.get_text()
    result = list(csv.DictReader(io.StringIO(export_results_csv(run).decode("utf-8-sig"))))
    assert list(result[0])[-3:] == ["measurement", "code", "other"]
    assert json.loads(result[0]["__biolab_units"])["measurement"] == "µmol/min"
    assert result[1]["measurement"] == "" and result[1]["other"] == "0"
    workbook = load_workbook(io.BytesIO(export_xlsx(run)), data_only=True)
    try:
        cells = [cell.value for row in workbook["計算結果"] for cell in row]
        assert "量測（µmol/min）" in cells
        assert _report_notice(run)["資料來源"] in page.select_one(".run-strip").get_text()
        assert _report_notice(run)["資料來源"] in html.get_text()
    finally:
        workbook.close()
    assert get_run(saved.run_id) == run


@pytest.mark.parametrize("status", ["needs_info", "error"])
def test_non_bradford_old_snapshot_with_missing_results_is_explicit(workspace_client, status):
    plugin = get_experiment("exp02_enzyme_kinetics")
    meta, rows = plugin.load_demo_dataset()
    summary = AnalysisSummary(meta.run_id, meta.exp_id, meta.method_version, status,
                              missing_fields=["needed"], metrics={"legacy": -3.0},
                              result_table=[], plotly_payload={})
    saved = save_run(meta, rows, summary)
    page = workspace_page(workspace_client, f"/experiment/{meta.exp_id}/run/{saved.run_id}?tab=4")
    assert "缺少可靠版本資訊" in page.get_text()
    assert "legacy" in page.select_one("#tab-4").get_text()
    assert ("分析失敗" if status == "error" else "分析資料不足") in page.select_one("#tab-4").get_text()
    assert page.select_one("#tab-7 button[disabled]")
    assert "此版本沒有已保存的圖表資料" in export_html(get_run(saved.run_id))


def test_display_metadata_changes_do_not_change_scientific_comparison():
    old_meta = make_meta()
    new_meta = replace(old_meta, run_id="new")
    old = replace(make_summary(), status="ok", missing_fields=[], metrics={
        "measurement": {"value": 2.0, "unit": "s"},
        "display_spec": {"version": 1, "metrics": {"measurement": {"label": "原名稱", "precision": 2}}},
        "analysis_provenance": {"analysis_version": "old"},
    })
    new = replace(old, run_id="new", metrics={
        "measurement": {"value": 2.0, "unit": "s"},
        "display_spec": {"version": 1, "metrics": {"measurement": {"label": "新名稱", "precision": 6, "order": 3}}},
        "analysis_provenance": {"analysis_version": "new"},
    })
    metrics = compare_redo_runs(old_meta, new_meta, prev_summary=old, new_summary=new)["metrics"]
    assert list(metrics) == ["measurement"]
    assert metrics["measurement"]["difference"] == 0 and metrics["measurement"]["percent_change"] == 0


def test_friendly_csv_excel_templates_direct_import_inline_edit_and_ai_history(workspace_client):
    client = workspace_client
    # 1. 含範例列的 CSV 與雙工作表 Excel 範本
    csv_tpl = client.get("/experiment/exp01_bradford/template.csv")
    assert csv_tpl.status_code == 200
    tpl_lines = csv_tpl.data.decode("utf-8-sig").splitlines()
    assert len(tpl_lines) >= 5 and "sample_id" in tpl_lines[0] and "Group_01" in tpl_lines[1]

    xlsx_tpl = client.get("/experiment/exp01_bradford/template.xlsx")
    assert xlsx_tpl.status_code == 200
    wb = load_workbook(io.BytesIO(xlsx_tpl.data), data_only=True)
    assert wb.sheetnames == ["數據填寫表", "填寫說明"]
    assert wb["數據填寫表"].max_row >= 5
    wb.close()

    # 2. 免先建草稿直接上傳中文欄名 + 中文 sample_role，且省略課程名稱也能執行分析
    page = workspace_page(client, "/experiment/exp01_bradford")
    token = page.select_one("input[name=csrf_token]")["value"]
    zh_csv = (
        "組別,樣本編號,樣本類型,生物重複,技術重複,已知濃度,稀釋倍數,吸光值,單位\n"
        "Group_01,BLK-1,空白,B1,T1,0,1,0.05,OD595\n"
        "Group_01,STD-0,標準品,S0,T1,0,1,0.05,OD595\n"
        "Group_01,STD-1,標準品,S1,T1,0.2,1,0.21,OD595\n"
        "Group_01,STD-2,標準品,S2,T1,0.4,1,0.37,OD595\n"
        "Group_01,STD-3,標準品,S3,T1,0.6,1,0.53,OD595\n"
        "Group_01,STD-4,標準品,S4,T1,0.8,1,0.69,OD595\n"
        "Group_01,UNK-1,未知樣本,U1,T1,,,0.45,OD595\n"
    ).encode("utf-8-sig")
    direct = client.post(
        "/experiment/exp01_bradford/import",
        data={"csrf_token": token, "file": (io.BytesIO(zh_csv), "zh.csv")},
        content_type="multipart/form-data",
    )
    assert direct.status_code == 302
    analyzed = submit_workspace(client, direct.location, "analyze", {
        "course_name": "", "method_version": "Bradford", "condition_concentration_unit": "mg/mL",
    })
    assert analyzed.status_code == 302
    after = workspace_page(client, analyzed.location)
    assert "needs_info" in after.select_one("#tab-4").get_text()
    assert "dilution_factor" in after.select_one("#tab-5").get_text()

    # 3. 線上直接補填第 7 列稀釋倍數 = 5，自動重算成 2.50 mg/mL
    edit_form = after.select_one("#edit-rows-form")
    edited = client.post(
        edit_form["action"],
        data={**form_fields(edit_form), "edits_json": json.dumps([{"index": 6, "field": "dilution_factor", "value": "5"}])},
    )
    assert edited.status_code == 302
    recalc = workspace_page(client, edited.location)
    assert "2.50 mg/mL" in recalc.select_one("#tab-4").get_text()

    # 4. 新增純文字紀錄不會清空既有分析圖表
    recorded = submit_workspace(client, edited.location, "record", {"event_note": "確認混合均勻"})
    assert recorded.status_code == 302
    kept = workspace_page(client, recorded.location)
    assert "2.50 mg/mL" in kept.select_one("#tab-4").get_text()

    # 5. 右側 AI 助手使用實際草稿並同步記錄到頁籤 6
    draft_id = edited.location.split("/draft/")[1].split("?")[0]
    ai = client.post("/api/assistant", json={"exp_id": "exp01_bradford", "draft_id": draft_id, "user_message": "這組數據有什麼要注意？"})
    assert ai.status_code == 200
    reloaded_tab6 = workspace_page(client, f"/experiment/exp01_bradford/draft/{draft_id}?tab=6")
    assert "這組數據有什麼要注意？" in reloaded_tab6.select_one("#tab-6").get_text()


def test_manual_row_by_row_entry_without_csv_and_delete_row(workspace_client):
    client = workspace_client
    page = workspace_page(client, "/experiment/exp05_pcr_gel")
    token = page.select_one("input[name=csrf_token]")["value"]

    # 1. 免 CSV 直接逐筆輸入第一筆（自動建立草稿）
    r1 = client.post("/experiment/exp05_pcr_gel/add-row", data={
        "csrf_token": token,
        "group_id": "Group_09",
        "lane_id": "L1",
        "sample_id": "LAD-1000",
        "sample_role": "marker",
        "known_conc": "1000",
        "value": "20",
        "unit": "mm",
        "biological_repeat_id": "M0",
        "technical_repeat_id": "T1",
    })
    assert r1.status_code == 302
    draft_url = r1.location

    # 2. 繼續逐筆新增第二筆 Ladder、未知樣本、一筆誤打列
    for row_data in [
        {"lane_id": "L1", "sample_id": "LAD-500", "sample_role": "marker", "known_conc": "500", "value": "28", "unit": "mm", "biological_repeat_id": "M0", "technical_repeat_id": "T1"},
        {"lane_id": "L2", "sample_id": "Sample-A", "sample_role": "unknown", "known_conc": "", "value": "28", "unit": "mm", "biological_repeat_id": "B1", "technical_repeat_id": "T1"},
        {"lane_id": "L3", "sample_id": "TYPO-ROW", "sample_role": "unknown", "known_conc": "", "value": "99", "unit": "mm", "biological_repeat_id": "B2", "technical_repeat_id": "T1"},
    ]:
        cur_page = workspace_page(client, draft_url)
        add_form = cur_page.select_one("#manual-add-form")
        resp = client.post(add_form["action"], data={**form_fields(add_form), **row_data})
        assert resp.status_code == 302

    # 3. 刪除第 4 列誤打資料
    before_del = workspace_page(client, draft_url)
    assert len(workspace_payload(before_del)["rows"]) == 4
    del_form = before_del.select_one("#delete-row-form")
    deleted = client.post(del_form["action"], data={**form_fields(del_form), "row_index": "3"})
    assert deleted.status_code == 302
    after_del = workspace_page(client, draft_url)
    assert len(workspace_payload(after_del)["rows"]) == 3

    # 4. 直接執行分析算出約 500 bp
    analyzed = submit_workspace(client, draft_url, "analyze", {"method_version": "Endpoint PCR + Agarose Gel"})
    assert analyzed.status_code == 302
    result_page = workspace_page(client, analyzed.location)
    assert "Sample-A" in result_page.select_one("#tab-4").get_text()
    assert "500" in result_page.select_one("#tab-4").get_text()


