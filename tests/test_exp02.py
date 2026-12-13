from __future__ import annotations

import json
import math
import csv
import io
from copy import deepcopy
from dataclasses import replace

import pytest
from bs4 import BeautifulSoup
from openpyxl import Workbook, load_workbook

from core.ingest.parser import import_observations
from core.redo.versioning import compare_redo_runs
from experiments.exp02_enzyme_kinetics import Exp02EnzymeKineticsPlugin
from scripts.seed_db import seed_database
from web.app import create_app
from web.db import get_run


@pytest.fixture
def data():
    plugin = Exp02EnzymeKineticsPlugin()
    meta, rows = plugin.load_demo_dataset()
    return plugin, meta, rows


def codes(summary):
    return {flag.code for flag in summary.quality_flags}


def rate_data(data):
    plugin, meta, rows = data
    meta = replace(meta, conditions={**meta.conditions, "input_mode": "已知初速"})
    rows = [replace(row, time_min=None, value=2 * row.extra["substrate_conc"] /
                    (1 + row.extra["substrate_conc"]), unit="訊號/min")
            for row in rows if row.time_min == 0]
    return plugin, meta, rows


def test_time_series_model_and_plot_mapping(data):
    plugin, meta, rows = data
    original = deepcopy((meta, rows))
    summary = plugin.analyze(rows, meta)
    assert (meta, rows) == original
    assert summary.status == "ok"
    assert summary.metrics["vmax"] == pytest.approx(2, rel=1e-5)
    assert summary.metrics["km"] == pytest.approx(1, rel=1e-5)
    assert summary.metrics["rate_unit"] == "訊號/min"
    assert summary.metrics["valid_rate_count"] == 6
    assert len(summary.plotly_payload["figures"]) == 2
    assert summary.metrics["analysis_provenance"]["module"] == plugin.exp_id
    json.dumps(summary.to_dict(), allow_nan=False)
    for trace in summary.plotly_payload["traces"]:
        for x, y, custom in zip(trace["x"], trace["y"], trace["customdata"]):
            row = rows[custom["row_indices"][0]]
            assert (x, y) == (row.time_min, row.value)
    for figure in summary.plotly_payload["figures"]:
        for trace in figure["traces"]:
            if trace["mode"] == "lines":
                assert "customdata" not in trace
                continue
            for x, item in zip(trace["x"], trace["customdata"]):
                assert len(item["row_indices"]) == 3
                assert all(rows[index].extra["substrate_conc"] == x for index in item["row_indices"])
    rate_trace = next(trace for trace in summary.plotly_payload["figures"][0]["traces"]
                      if trace["name"] == "初速觀測")
    assert rate_trace["y"] == [item["rate"] for item in summary.result_table]


def test_known_rates_no_fabricated_time_plot_and_reordered_mapping(data):
    plugin, meta, rows = rate_data(data)
    rows.reverse()
    summary = plugin.analyze(rows, meta)
    assert summary.status == "ok"
    assert summary.metrics["vmax"] == pytest.approx(2, rel=1e-5)
    assert summary.metrics["km"] == pytest.approx(1, rel=1e-5)
    assert "時間" not in summary.plotly_payload["layout"]["title"]
    trace = next(trace for trace in summary.plotly_payload["traces"] if trace["name"] == "初速觀測")
    for x, y, point in zip(trace["x"], trace["y"], trace["customdata"]):
        row = rows[point["row_indices"][0]]
        assert x == row.extra["substrate_conc"] and y == row.value
    assert all(item["rate_source"] == "使用者提供" for item in summary.result_table)


def test_technical_repeats_are_not_biological_n(data):
    plugin, meta, rows = rate_data(data)
    rows.append(replace(rows[0], technical_repeat_id="T2", value=rows[0].value + 0.1))
    summary = plugin.analyze(rows, meta)
    assert summary.metrics["biological_n"] == 6
    repeated = next(item for item in summary.metrics["repeatability"] if item["technical_n"] == 2)
    assert repeated["technical_sd"] == pytest.approx(0.1 / math.sqrt(2))
    assert summary.metrics["valid_rate_count"] == 7


@pytest.mark.parametrize("field", ["substrate_unit", "enzyme_amount", "enzyme_amount_unit",
                                   "temperature_c", "ph", "input_mode"])
def test_missing_conditions_are_not_defaulted(data, field):
    plugin, meta, rows = data
    meta = replace(meta, conditions={k: v for k, v in meta.conditions.items() if k != field})
    summary = plugin.analyze(rows, meta)
    assert summary.status == "needs_info"
    assert field in summary.missing_fields


def test_missing_interval_preserves_raw_time_data(data):
    plugin, meta, rows = data
    meta = replace(meta, conditions={k: v for k, v in meta.conditions.items() if k != "interval_end_min"})
    summary = plugin.analyze(rows, meta)
    assert summary.status == "needs_info"
    assert "INTERVAL_MISSING" in codes(summary)
    assert summary.plotly_payload["traces"]
    assert all(item["rate"] is None for item in summary.result_table)


@pytest.mark.parametrize("value", [None, "bad", float("nan"), float("inf"), True, -1])
def test_bad_substrate_is_flagged(data, value):
    plugin, meta, rows = rate_data(data)
    rows[0] = replace(rows[0], extra={"substrate_conc": value})
    summary = plugin.analyze(rows, meta)
    assert {"MISSING_SUBSTRATE", "INVALID_SUBSTRATE"} & codes(summary)
    assert summary.metrics["vmax"] is None
    json.dumps(summary.to_dict(), allow_nan=False)


def test_missing_substrate_retains_provided_rate_and_time_regression(data):
    plugin, meta, rows = rate_data(data)
    rows[0] = replace(rows[0], extra={})
    summary = plugin.analyze(rows, meta)
    assert summary.result_table[0]["rate"] == rows[0].value
    assert summary.result_table[0]["substrate_conc"] is None
    assert summary.metrics["vmax"] is None
    assert len(summary.plotly_payload["traces"][0]["x"]) == len(rows) - 1

    plugin, meta, rows = data
    rows[:3] = [replace(row, extra={}) for row in rows[:3]]
    summary = plugin.analyze(rows, meta)
    assert summary.result_table[0]["rate"] == pytest.approx(2 * 0.2 / 1.2)
    assert summary.result_table[0]["substrate_conc"] is None
    assert summary.plotly_payload["traces"]
    assert summary.metrics["vmax"] is None


def test_mixed_mode_unit_mismatch_and_invalid_numbers_are_explicit(data):
    plugin, meta, rows = rate_data(data)
    rows[0] = replace(rows[0], time_min=0.0, unit="other", value=float("nan"))
    summary = plugin.analyze(rows, meta)
    assert summary.status == "error"
    assert {"MIXED_INPUT_MODE", "INCONSISTENT_UNIT", "INVALID_VALUE"} <= codes(summary)
    assert summary.metrics["vmax"] is None
    json.dumps(summary.to_dict(), allow_nan=False)


def test_insufficient_levels_and_unsaturated_are_warned(data):
    plugin, meta, rows = rate_data(data)
    insufficient = plugin.analyze(rows[:3], meta)
    assert "INSUFFICIENT_LEVELS" in codes(insufficient)
    assert insufficient.metrics["vmax"] is None
    assert insufficient.plotly_payload["traces"]
    xs = [0.01, 0.02, 0.05, 0.1, 0.2, 0.3]
    rows = [replace(row, extra={"substrate_conc": x}, value=2*x/(1+x))
            for x, row in zip(xs, rows)]
    unsaturated = plugin.analyze(rows, meta)
    assert "SATURATION_UNCERTAIN" in codes(unsaturated)
    assert unsaturated.status == "needs_info"


def test_no_convergence_retains_observations(data, monkeypatch):
    from experiments.exp02_enzyme_kinetics import analysis
    plugin, meta, rows = rate_data(data)

    def fail(*args, **kwargs):
        raise RuntimeError("no convergence")

    monkeypatch.setattr(analysis, "curve_fit", fail)
    summary = plugin.analyze(rows, meta)
    assert "MODEL_FAILED" in codes(summary)
    assert summary.metrics["vmax"] is None and summary.metrics["km"] is None
    assert len(summary.result_table) == len(rows)
    assert len(summary.plotly_payload["traces"]) == 1


def test_unstable_covariance_and_single_biological_repeat_warn(data, monkeypatch):
    import numpy as np
    from experiments.exp02_enzyme_kinetics import analysis

    plugin, meta, rows = rate_data(data)
    monkeypatch.setattr(analysis, "curve_fit",
                        lambda *args, **kwargs: (np.array([2.0, 1.0]), np.diag([9.0, 4.0])))
    rows = [replace(row, biological_repeat_id="same-bio") for row in rows]
    summary = plugin.analyze(rows, meta)
    assert {"PARAMETERS_UNSTABLE", "BIOLOGICAL_REPEATS_INSUFFICIENT"} <= codes(summary)
    assert summary.metrics["biological_n"] == 1
    assert summary.status == "needs_info"


def test_numerical_overflow_is_not_reported_as_valid_regression(data):
    plugin, meta, rows = data
    rows[0] = replace(rows[0], value=1e308)
    summary = plugin.analyze(rows, meta)
    assert "REGRESSION_FAILED" in codes(summary)
    assert summary.result_table[0]["rate"] is None
    json.dumps(summary.to_dict(), allow_nan=False)


def test_time_deviation_is_retained_flagged_and_not_used_for_model(data):
    plugin, meta, rows = data
    meta = replace(meta, conditions={**meta.conditions, "interval_end_min": 4.0})
    base = rows[0]
    points = [replace(base, time_min=float(time), value=0.1 + time + (5 if time == 2 else 0))
              for time in range(5)]
    rows = points + rows[3:]
    snapshot = deepcopy(rows)
    summary = plugin.analyze(rows, meta)
    assert rows == snapshot
    assert "OUTLIER_RETAINED" in codes(summary)
    assert summary.metrics["vmax"] is None
    trace = next(trace for trace in summary.plotly_payload["traces"] if "可能偏離點" in trace["name"])
    assert trace["customdata"] == [{"row_indices": [2]}]
    assert trace["marker"]["line"]["color"] == "#c62828"
    assert summary.result_table[0]["point_count"] == 5


def test_insufficient_interval_and_duplicate_technical_ids(data):
    plugin, meta, rows = data
    rows = [row for row in rows if row.sample_id != "SYN-1" or row.time_min != 2]
    summary = plugin.analyze(rows, meta)
    assert "INSUFFICIENT_INTERVAL" in codes(summary)
    assert summary.result_table[0]["rate"] is None
    assert summary.plotly_payload["traces"]
    plugin, meta, rows = rate_data(data)
    rows.append(rows[0])
    summary = plugin.analyze(rows, meta)
    assert "DUPLICATE_RATE_ID" in codes(summary)
    assert summary.metrics["vmax"] is None


def test_time_units_within_one_series_are_not_regressed(data):
    plugin, meta, rows = data
    rows[0] = replace(rows[0], unit="other")
    summary = plugin.analyze(rows, meta)
    assert "INCONSISTENT_UNIT" in codes(summary)
    assert summary.result_table[0]["rate"] is None
    assert summary.metrics["vmax"] is None


def test_duplicate_technical_id_across_samples_is_not_averaged(data):
    plugin, meta, rows = rate_data(data)
    rows.append(replace(rows[0], sample_id="different-sample"))
    summary = plugin.analyze(rows, meta)
    assert "DUPLICATE_REPEAT_ID" in codes(summary)
    assert summary.metrics["vmax"] is None
    assert next(item for item in summary.metrics["repeatability"] if item["technical_n"] == 2)["technical_sd"] is None


def test_csv_import_extra_numeric_strings_and_interval(data):
    plugin, meta, rows = data
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["run_id", "group_id", "sample_id", "sample_role", "biological_repeat_id",
                     "technical_repeat_id", "substrate_conc", "time_min", "value", "unit"])
    for row in rows:
        writer.writerow([row.run_id, row.group_id, row.sample_id, row.sample_role, row.biological_repeat_id,
                         row.technical_repeat_id, row.extra["substrate_conc"], row.time_min, row.value, row.unit])
    imported = import_observations(io.BytesIO(output.getvalue().encode()), filename="synthetic.csv",
                                   template_columns=plugin.get_template_columns())
    assert imported.ok and isinstance(imported.rows[0].extra["substrate_conc"], str)
    result = plugin.analyze(list(reversed(imported.rows)), meta)
    assert result.metrics["km"] == pytest.approx(1, rel=1e-5)
    assert len(result.result_table) == 6
    reversed_rows = list(reversed(imported.rows))
    for trace in result.plotly_payload["traces"]:
        for value, custom in zip(trace["y"], trace["customdata"]):
            assert value == reversed_rows[custom["row_indices"][0]].value


def test_synthetic_workspace_save_and_reports(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    seed_database(db)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db))
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()
    base = "/experiment/exp02_enzyme_kinetics"
    page = BeautifulSoup(client.get(base).data, "html.parser")
    assert "第一版已開放" in page.get_text()
    token = page.select_one("input[name=csrf_token]")["value"]
    response = client.post(base + "/demo", data={"csrf_token": token})
    assert response.status_code == 302
    page = BeautifulSoup(client.get(response.location).data, "html.parser")
    payload = json.loads(page.select_one("#workspace-data").string)["payload"]
    assert payload["figures"][0]["title"] == "初速－受質濃度"
    form = page.select_one("#analysis-form")
    fields = {e["name"]: e.get("value", "") for e in form.select("input[type=hidden][name]")}
    for element in page.select('[form="analysis-form"][name]'):
        selected = element.select_one("option[selected]") if element.name == "select" else None
        fields[element["name"]] = selected.get("value", "") if selected else element.get("value", "")
    saved = client.post(form["action"].rsplit("/", 1)[0] + "/save", data=fields)
    assert saved.status_code == 302
    run = get_run(saved.location.rsplit("/", 1)[-1])
    assert run.summary.metrics["km"] == pytest.approx(1, rel=1e-5)
    raw_export = client.get(saved.location + "/export/csv")
    restored = import_observations(io.BytesIO(raw_export.data), filename="observations.csv",
                                   template_columns=Exp02EnzymeKineticsPlugin().get_template_columns(),
                                   restore_report_csv=True)
    assert restored.ok, restored.issues
    assert [row.to_dict() for row in restored.rows] == [row.to_dict() for row in run.observations]

    def reject_reanalysis(*args, **kwargs):
        raise AssertionError("saved snapshots must not be reanalyzed")

    monkeypatch.setattr(Exp02EnzymeKineticsPlugin, "analyze", reject_reanalysis)
    assert client.get(saved.location).status_code == 200
    assert client.get(saved.location.replace("exp02_enzyme_kinetics", "exp03_ph_temp")).status_code == 404
    for kind in ("csv", "results-csv", "xlsx", "html"):
        exported = client.get(saved.location + "/export/" + kind)
        assert exported.status_code == 200 and "attachment" in exported.headers["Content-Disposition"]
        if kind == "xlsx":
            book = load_workbook(io.BytesIO(exported.data))
            assert len(book.sheetnames) == 7
            book.close()
        if kind == "html":
            assert len(BeautifulSoup(exported.data, "html.parser").select(".plot")) == 3
    assert get_run(run.metadata.run_id) == run


def test_diagnostics_and_template(data):
    plugin, _, _ = data
    rules = plugin.get_diagnostic_rules()
    assert 6 <= len(rules) <= 10
    assert all(rule["prompt"].count("？") == 1 for rule in rules)
    assert {"substrate_conc", "time_min"} <= {item["name"] for item in plugin.get_template_columns()}


@pytest.mark.parametrize("case", ["known", "insufficient", "clear", "flagged", "partial"])
def test_deviation_check_status_distinguishes_evidence(data, case):
    plugin, meta, rows = rate_data(data) if case == "known" else data
    if case in {"clear", "flagged", "partial"}:
        meta = replace(meta, conditions={**meta.conditions, "interval_end_min": 4.0})
        base = rows[0]
        points = [replace(base, time_min=float(t),
                          value=0.1 + t + (5 if case == "flagged" and t == 2 else 0))
                  for t in range(5)]
        rows = points if case != "partial" else points + rows[3:]
    summary = plugin.analyze(rows, meta)
    expected = {"known": "未執行自動偏離檢查", "insufficient": "資料不足",
                "clear": "已執行，未發現偏離旗標", "flagged": "已執行，有待核對旗標",
                "partial": "已執行，未發現偏離旗標"}[case]
    assert expected in summary.metrics["deviation_check"]
    if case == "partial":
        assert "資料不足" in summary.metrics["deviation_check"]
    if case == "flagged":
        assert "OUTLIER_RETAINED" in codes(summary)
    flag = next(f for f in summary.quality_flags if f.code == "DEVIATION_CHECK_STATUS")
    assert flag.severity == "info" and expected in flag.message
    assert expected in summary.three_sentences.based_on_what
    json.dumps(summary.to_dict(), allow_nan=False)


@pytest.mark.parametrize("mode", ["known", "time"])
def test_manual_review_retains_data_and_does_not_change_fitting(data, mode):
    plugin, meta, rows = rate_data(data) if mode == "known" else data
    baseline = plugin.analyze(rows, meta)
    rows[0] = replace(rows[0], extra={**rows[0].extra, "outlier_retained": "true"})
    before = deepcopy(rows)
    summary = plugin.analyze(rows, meta)
    assert rows == before
    assert baseline.status == summary.status == "ok"
    assert summary.metrics["vmax"] == pytest.approx(baseline.metrics["vmax"])
    assert summary.metrics["km"] == pytest.approx(baseline.metrics["km"])
    assert summary.metrics["manual_review_count"] == 1
    assert any(flag.code == "OUTLIER_RETAINED" and "人工" in flag.message
               for flag in summary.quality_flags)
    assert "非自動判定" in summary.result_table[0]["quality"]
    assert "來源人工標記 1 筆" in summary.three_sentences.based_on_what
    traces = summary.plotly_payload["traces"]
    if mode == "time":
        raw = traces[0]
        assert raw["customdata"][0] == {"row_indices": [0]}
        assert raw["marker"]["line"]["color"][0] == "#c62828"
        assert "非自動判定" in raw["text"][0]
        traces = summary.plotly_payload["figures"][0]["traces"]
    rate = next(trace for trace in traces if trace["name"] == "初速觀測")
    assert rate["marker"]["line"]["color"][0] == "#c62828"
    assert 0 in rate["customdata"][0]["row_indices"]
    assert "非自動判定" in rate["text"][0]
    json.dumps(summary.to_dict(), allow_nan=False)


@pytest.mark.parametrize("problem,expected", [("missing", "needs_info"), ("invalid", "error"),
                                               ("unreliable", "needs_info")])
def test_manual_review_does_not_hide_other_problems(data, problem, expected):
    plugin, meta, rows = rate_data(data)
    rows[0] = replace(rows[0], extra={**rows[0].extra, "outlier_retained": True})
    if problem == "missing":
        meta = replace(meta, conditions={k: v for k, v in meta.conditions.items() if k != "substrate_unit"})
    elif problem == "invalid":
        rows[1] = replace(rows[1], unit="other")
    else:
        rows = [replace(row, extra={**row.extra, "substrate_conc": x}, value=2*x/(1+x))
                for x, row in zip([0.01, 0.02, 0.05, 0.1, 0.2, 0.3], rows)]
    summary = plugin.analyze(rows, meta)
    assert summary.status == expected
    assert any(flag.code == "OUTLIER_RETAINED" and flag.severity == "warning"
               for flag in summary.quality_flags)


def test_manual_and_automatic_deviations_remain_distinct(data):
    plugin, meta, rows = data
    meta = replace(meta, conditions={**meta.conditions, "interval_end_min": 4.0})
    base = rows[0]
    points = [replace(base, time_min=float(t), value=0.1+t+(5 if t == 2 else 0),
                      extra={**base.extra, "outlier_retained": t == 0}) for t in range(5)]
    summary = plugin.analyze(points + rows[3:], meta)
    flagged = [flag for flag in summary.quality_flags if flag.code == "OUTLIER_RETAINED"]
    assert summary.status == "needs_info"
    assert any("人工" in flag.message for flag in flagged)
    assert any("殘差檢查" in flag.message for flag in flagged)
    assert "已執行，有待核對旗標" in summary.metrics["deviation_check"]
    assert summary.metrics["vmax"] is None


@pytest.mark.parametrize("extension,include_time", [("csv", False), ("csv", True), ("xlsx", False)])
def test_rate_import_without_time_is_not_warned(data, extension, include_time):
    plugin, meta, rows = rate_data(data)
    columns = ["run_id", "group_id", "sample_id", "sample_role", "biological_repeat_id",
               "technical_repeat_id", "substrate_conc", "value", "unit"]
    if include_time:
        columns.append("time_min")
    records = [[row.run_id, row.group_id, row.sample_id, row.sample_role, row.biological_repeat_id,
                row.technical_repeat_id, row.extra["substrate_conc"], row.value, row.unit]
               + ([""] if include_time else []) for row in rows]
    if extension == "csv":
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(records)
        content = stream.getvalue().encode("utf-8")
    else:
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(columns)
        for record in records:
            sheet.append(record)
        stream = io.BytesIO()
        workbook.save(stream)
        workbook.close()
        content = stream.getvalue()
    imported = import_observations(io.BytesIO(content), filename=f"rates.{extension}",
                                   template_columns=plugin.get_template_columns())
    assert imported.ok and not any(issue.field == "time_min" for issue in imported.issues)
    assert plugin.analyze(imported.rows, meta).metrics["km"] == pytest.approx(1, rel=1e-5)
    time_meta = replace(meta, conditions={**meta.conditions, "input_mode": "時間序列",
                                          "interval_start_min": 0, "interval_end_min": 2})
    time_summary = plugin.analyze(imported.rows, time_meta)
    assert time_summary.status == "needs_info" and "INVALID_TIME" in codes(time_summary)
    assert not any(result["rate"] is not None for result in time_summary.result_table)


def test_manual_warning_does_not_block_redo_comparison(data):
    plugin, meta, rows = rate_data(data)
    old = plugin.analyze(rows, meta)
    new_meta = replace(meta, run_id="SYNTHETIC-REDO", parent_run_id=meta.run_id)
    new_rows = [replace(row, run_id=new_meta.run_id,
                        extra={**row.extra, "outlier_retained": True} if i == 0 else row.extra)
                for i, row in enumerate(rows)]
    new = plugin.analyze(new_rows, new_meta)
    old.metrics["test_vmax"] = {"value": old.metrics["vmax"], "unit": old.metrics["rate_unit"]}
    new.metrics["test_vmax"] = {"value": new.metrics["vmax"], "unit": new.metrics["rate_unit"]}
    comparison = compare_redo_runs(meta, new_meta, rows, new_rows, old, new)
    assert comparison["metrics"]["test_vmax"]["reason"] is None
    assert comparison["metrics"]["test_vmax"]["difference"] == pytest.approx(0)
    assert comparison["quality"]["added_flags"]


def test_time_field_explanations_on_workspace(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    seed_database(db)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db))
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()
    base = "/experiment/exp02_enzyme_kinetics"
    page = BeautifulSoup(client.get(base).data, "html.parser")
    assert "時間序列需提供；已知初速留空" in page.get_text()
    assert "時間序列需提供觀測時間；已知初速留空" in page.get_text()
    assert page.select_one('a[href$="template.csv"]')
    assert "time_min" in client.get(base + "/template.csv").get_data(as_text=True)


def test_manual_marker_outside_interval_does_not_mark_derived_rate(data):
    plugin, meta, rows = data
    rows.append(replace(rows[0], time_min=3.0, value=9.0,
                        extra={**rows[0].extra, "outlier_retained": True}))
    summary = plugin.analyze(rows, meta)
    assert summary.metrics["manual_review_count"] == 1
    assert "人工標記" not in summary.result_table[0]["quality"]
    raw = summary.plotly_payload["traces"][0]
    assert raw["customdata"][-1] == {"row_indices": [len(rows) - 1]}
    assert raw["marker"]["line"]["color"][-1] == "#c62828"
    rate = next(trace for trace in summary.plotly_payload["figures"][0]["traces"]
                if trace["name"] == "初速觀測")
    assert rate["marker"]["line"]["color"][0] != "#c62828"
