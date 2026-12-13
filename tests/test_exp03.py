from __future__ import annotations

import csv
import io
import json
import math
from copy import deepcopy
from dataclasses import replace

import pytest
from bs4 import BeautifulSoup
from openpyxl import load_workbook

from core.ingest.parser import import_observations
from core.redo.versioning import compare_redo_runs
from experiments.exp03_ph_temp import Exp03PhTempPlugin
from scripts.seed_db import seed_database
from web.app import create_app
from web.db import get_run


@pytest.fixture
def data():
    plugin = Exp03PhTempPlugin()
    metadata, rows = plugin.load_demo_dataset()
    return plugin, metadata, rows


def codes(summary):
    return {flag.code for flag in summary.quality_flags}


def test_ph_statistics_relative_values_and_traceability(data):
    plugin, metadata, rows = data
    before = deepcopy((metadata, rows))
    summary = plugin.analyze(rows, metadata)
    assert (metadata, rows) == before
    assert summary.status == "ok"
    assert summary.metrics["highest_conditions"] == [7.0]
    assert "7.0" in summary.three_sentences.what_calculated
    assert [row["mean"] for row in summary.result_table] == [40, 80, 60]
    assert [row["biological_n"] for row in summary.result_table] == [2, 2, 2]
    assert [row["technical_count"] for row in summary.result_table] == [4, 4, 4]
    assert all(row["sd"] == pytest.approx(math.sqrt(8)) for row in summary.result_table)
    assert [row["relative_mean"] for row in summary.result_table] == pytest.approx([50, 100, 75])
    assert all(row["relative_sd"] == pytest.approx(math.sqrt(8) / 80 * 100) for row in summary.result_table)
    assert summary.metrics["analysis_provenance"]["module"] == plugin.exp_id
    json.dumps(summary.to_dict(), allow_nan=False)

    chart = summary.plotly_payload
    assert chart["layout"]["xaxis"]["title"] == "pH"
    assert "點圖例隱藏" in chart["layout"]["legend"]["title"]["text"]
    raw = chart["traces"][0]
    assert len(raw["x"]) == len(rows)
    for x, y, custom in zip(raw["x"], raw["y"], raw["customdata"]):
        source = rows[custom["row_indices"][0]]
        assert x == source.extra["condition_val"] and y == source.value
    for result, trace in zip(summary.result_table, chart["traces"][1:4]):
        assert trace["y"] == [result["mean"]]
        assert trace["error_y"]["array"] == [result["sd"]]
        assert len(trace["customdata"][0]["row_indices"]) == result["technical_count"]
        assert all(rows[index].extra["condition_val"] == result["condition_val"]
                   for index in trace["customdata"][0]["row_indices"])
    buttons = chart["layout"]["updatemenus"][0]["buttons"]
    assert buttons[0]["args"][0]["visible"] == [True] * 4 + [False] * 4
    assert buttons[1]["args"][0]["visible"] == [False] * 4 + [True] * 4
    assert buttons[1]["args"][1]["yaxis.title.text"] == "相對活性（%）"
    for result, trace in zip(summary.result_table, chart["traces"][5:]):
        assert trace["y"] == [result["relative_mean"]]
        assert trace["error_y"]["array"] == [result["relative_sd"]]


@pytest.mark.parametrize("mode", ["反應當下溫度", "預先保溫後剩餘活性"])
def test_temperature_modes_are_explicit(data, mode):
    plugin, metadata, rows = data
    metadata = replace(metadata, method_version="溫度活性測試",
                       conditions={**metadata.conditions, "condition_unit": "°C", "assay_mode": mode})
    summary = plugin.analyze(rows, metadata)
    assert summary.status == "ok"
    assert all(result["condition_kind"] == "溫度" and result["assay_mode"] == mode for result in summary.result_table)
    assert mode in summary.plotly_payload["layout"]["title"]
    assert mode in summary.three_sentences.based_on_what
    assert summary.plotly_payload["layout"]["xaxis"]["title"] == "溫度（°C）"


def test_no_mode_never_assumes_temperature_context(data):
    plugin, metadata, rows = data
    metadata = replace(metadata, method_version="溫度活性測試",
                       conditions={**metadata.conditions, "condition_unit": "°C", "assay_mode": ""})
    summary = plugin.analyze(rows, metadata)
    assert "MODE_MISSING" in codes(summary)
    assert summary.status == "needs_info" and not summary.result_table
    assert summary.metrics["assay_mode"] == "未確認"
    assert len(summary.metrics["raw_observations"]) == len(rows)


def test_single_biological_sample_has_no_fake_sd(data):
    plugin, metadata, rows = data
    rows = [row for row in rows if row.extra["condition_val"] != 6 or row.biological_repeat_id == "B1"]
    summary = plugin.analyze(rows, metadata)
    result = summary.result_table[0]
    assert result["biological_n"] == 1 and result["technical_count"] == 2 and result["sd"] is None
    assert result["relative_sd"] is None
    assert "BIOLOGICAL_REPEATS_INSUFFICIENT" in codes(summary)
    assert "error_y" not in summary.plotly_payload["traces"][1]


@pytest.mark.parametrize("reference_id", ["", "NOT-FOUND"])
def test_missing_reference_keeps_observations_but_no_switch(data, reference_id):
    plugin, metadata, rows = data
    metadata = replace(metadata, conditions={**metadata.conditions, "reference_id": reference_id})
    summary = plugin.analyze(rows, metadata)
    assert "REFERENCE_MISSING" in codes(summary)
    assert all(result["relative_mean"] is None for result in summary.result_table)
    assert "updatemenus" not in summary.plotly_payload["layout"]
    assert len(summary.plotly_payload["traces"][0]["y"]) == len(rows)


def test_reference_must_have_two_biological_repeats_and_positive_mean(data):
    plugin, metadata, rows = data
    one_bio = [row for row in rows if row.sample_id != "REF" or row.biological_repeat_id == "B1"]
    summary = plugin.analyze(one_bio, metadata)
    assert "REFERENCE_INSUFFICIENT" in codes(summary)
    assert all(result["relative_mean"] is None for result in summary.result_table)
    zero_ref = [replace(row, value=0) if row.sample_id == "REF" else row for row in rows]
    summary = plugin.analyze(zero_ref, metadata)
    assert "REFERENCE_INVALID" in codes(summary)
    assert "updatemenus" not in summary.plotly_payload["layout"]


def test_reference_spanning_multiple_conditions_is_rejected(data):
    plugin, metadata, rows = data
    rows[0] = replace(rows[0], sample_id="REF")
    summary = plugin.analyze(rows, metadata)
    assert "REFERENCE_AMBIGUOUS" in codes(summary)
    assert all(result["relative_mean"] is None for result in summary.result_table)


def test_provided_relative_values_are_not_normalized_twice(data):
    plugin, metadata, rows = data
    metadata = replace(metadata, conditions={**metadata.conditions, "measurement_type": "已提供的相對活性"})
    rows = [replace(row, unit="%") for row in rows]
    summary = plugin.analyze(rows, metadata)
    assert [result["relative_mean"] for result in summary.result_table] == [40, 80, 60]
    assert "輸入已為相對活性" in summary.metrics["reference_source"]
    assert "updatemenus" not in summary.plotly_payload["layout"]
    missing = replace(metadata, conditions={**metadata.conditions, "reference_id": ""})
    summary = plugin.analyze(rows, missing)
    assert "REFERENCE_MISSING" in codes(summary)
    assert summary.result_table[0]["relative_mean"] == 40


@pytest.mark.parametrize("measurement", ["原始量測訊號", "終點訊號"])
def test_signal_is_not_claimed_to_be_relative_activity(data, measurement):
    plugin, metadata, rows = data
    metadata = replace(metadata, conditions={**metadata.conditions, "measurement_type": measurement})
    summary = plugin.analyze(rows, metadata)
    assert all(row["relative_mean"] is None for row in summary.result_table)
    assert "不計算相對活性" in summary.metrics["reference_source"]
    assert "updatemenus" not in summary.plotly_payload["layout"]


def test_mixed_units_and_meanings_are_not_combined(data):
    plugin, metadata, rows = data
    rows[0] = replace(rows[0], unit="other", extra={**rows[0].extra, "measurement_type": "終點訊號",
                                                    "condition_type": "溫度"})
    summary = plugin.analyze(rows, metadata)
    assert summary.status == "error"
    assert {"UNIT_MISMATCH", "ROW_METADATA_MISMATCH"} <= codes(summary)
    assert not summary.result_table and len(summary.metrics["raw_observations"]) == len(rows)
    assert not summary.plotly_payload["traces"]


def test_temperature_units_and_precomputed_relative_units_are_checked(data):
    plugin, metadata, rows = data
    metadata = replace(metadata, method_version="溫度活性測試")
    assert "CONDITION_UNIT_MISMATCH" in codes(plugin.analyze(rows, metadata))
    metadata = replace(metadata, conditions={**metadata.conditions, "condition_unit": "°C",
                                              "measurement_type": "已提供的相對活性"})
    assert "RELATIVE_UNIT_INVALID" in codes(plugin.analyze(rows, metadata))


def test_confounded_factors_warn_and_suppress_relative_calculation(data):
    plugin, metadata, rows = data
    rows = [replace(row, extra={**row.extra, "buffer_system": "A" if row.extra["condition_val"] == 6 else "B"})
            for row in rows]
    summary = plugin.analyze(rows, metadata)
    assert {"CONFOUNDED_CONDITIONS", "REFERENCE_CONFOUNDED"} <= codes(summary)
    assert all(result["relative_mean"] is None for result in summary.result_table)
    assert "其他條件有差異" in summary.result_table[0]["quality"]
    assert "因果" in summary.three_sentences.what_cannot_claim
    rows[0] = replace(rows[0], extra={**rows[0].extra, "buffer_system": "C"})
    summary = plugin.analyze(rows, metadata)
    assert "WITHIN_CONDITION_CONFLICT" in codes(summary) and not summary.result_table


def test_tied_highest_conditions_all_retained(data):
    plugin, metadata, rows = data
    rows = [replace(row, value=row.value + 20) if row.extra["condition_val"] == 8 else row for row in rows]
    summary = plugin.analyze(rows, metadata)
    assert summary.metrics["highest_conditions"] == [7, 8]
    assert "7.0, 8.0" in summary.three_sentences.what_calculated


def test_missing_and_invalid_values_are_explicit_and_json_safe(data):
    plugin, metadata, rows = data
    rows[0] = replace(rows[0], extra={}, value=float("nan"))
    summary = plugin.analyze(rows, metadata)
    assert {"CONDITION_MISSING", "INVALID_VALUE"} <= codes(summary)
    assert summary.status == "error"
    assert len(summary.metrics["raw_observations"]) == len(rows)
    json.dumps(summary.to_dict(), allow_nan=False)


@pytest.mark.parametrize("field", ["buffer_system", "assay_time"])
def test_missing_context_does_not_authorize_normalization(data, field):
    plugin, metadata, rows = data
    metadata = replace(metadata, conditions={k: v for k, v in metadata.conditions.items() if k != field})
    summary = plugin.analyze(rows, metadata)
    assert "REFERENCE_CONTEXT_INSUFFICIENT" in codes(summary)
    assert all(result["relative_mean"] is None for result in summary.result_table)
    assert "updatemenus" not in summary.plotly_payload["layout"]


def test_annotated_deviation_is_retained_and_visibly_flagged(data):
    plugin, metadata, rows = data
    rows[0] = replace(rows[0], extra={**rows[0].extra, "outlier_retained": "true"}, value=123)
    before = deepcopy(rows)
    summary = plugin.analyze(rows, metadata)
    assert rows == before
    assert summary.status == "ok"
    assert "OUTLIER_RETAINED" in codes(summary)
    assert any(flag.code == "OUTLIER_RETAINED" and flag.severity == "warning"
               and "並非自動判定" in flag.message for flag in summary.quality_flags)
    assert 123 in summary.result_table[0]["raw_values"]
    trace = summary.plotly_payload["traces"][0]
    assert trace["y"][0] == 123 and trace["customdata"][0] == {"row_indices": [0]}
    assert trace["marker"]["line"]["color"][0] == "#c62828"


@pytest.mark.parametrize("problem,expected", [("missing", "needs_info"), ("invalid", "error"),
                                               ("confounded", "needs_info")])
def test_manual_review_does_not_hide_other_problems(data, problem, expected):
    plugin, metadata, rows = data
    rows[0] = replace(rows[0], extra={**rows[0].extra, "outlier_retained": True})
    if problem == "missing":
        metadata = replace(metadata, conditions={k: v for k, v in metadata.conditions.items() if k != "buffer_system"})
    elif problem == "invalid":
        rows[1] = replace(rows[1], unit="other")
    else:
        rows = [replace(row, extra={**row.extra, "buffer_system": "A" if row.extra["condition_val"] == 6 else "B"})
                for row in rows]
    summary = plugin.analyze(rows, metadata)
    assert summary.status == expected
    assert any(flag.code == "OUTLIER_RETAINED" and flag.severity == "warning"
               for flag in summary.quality_flags)


def test_manual_warning_does_not_block_redo_comparison(data):
    plugin, metadata, rows = data
    old = plugin.analyze(rows, metadata)
    new_meta = replace(metadata, run_id="SYNTHETIC-REDO", parent_run_id=metadata.run_id)
    new_rows = [replace(row, run_id=new_meta.run_id,
                        extra={**row.extra, "outlier_retained": True} if i == 0 else row.extra)
                for i, row in enumerate(rows)]
    new = plugin.analyze(new_rows, new_meta)
    old.metrics["test_mean"] = {"value": old.result_table[0]["mean"], "unit": rows[0].unit}
    new.metrics["test_mean"] = {"value": new.result_table[0]["mean"], "unit": rows[0].unit}
    comparison = compare_redo_runs(metadata, new_meta, rows, new_rows, old, new)
    assert old.status == new.status == "ok"
    assert comparison["metrics"]["test_mean"]["reason"] is None
    assert comparison["metrics"]["test_mean"]["difference"] == 0
    assert comparison["quality"]["added_flags"]


def test_duplicate_technical_repeat_never_inflates_n(data):
    plugin, metadata, rows = data
    rows.append(replace(rows[0], sample_id="different"))
    summary = plugin.analyze(rows, metadata)
    assert "DUPLICATE_REPEAT_ID" in codes(summary)
    assert not summary.result_table


def test_shuffled_csv_import_and_plot_indices(data):
    plugin, metadata, rows = data
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["run_id", "group_id", "sample_id", "sample_role", "biological_repeat_id",
                     "technical_repeat_id", "condition_val", "value", "unit"])
    for row in reversed(rows):
        writer.writerow([row.run_id, row.group_id, row.sample_id, row.sample_role, row.biological_repeat_id,
                         row.technical_repeat_id, row.extra["condition_val"], row.value, row.unit])
    imported = import_observations(io.BytesIO(stream.getvalue().encode()), filename="synthetic.csv",
                                   template_columns=plugin.get_template_columns())
    assert imported.ok and isinstance(imported.rows[0].extra["condition_val"], str)
    summary = plugin.analyze(imported.rows, metadata)
    assert [result["mean"] for result in summary.result_table] == [40, 80, 60]
    for trace in summary.plotly_payload["traces"]:
        for condition, custom in zip(trace["x"], trace["customdata"]):
            assert all(float(imported.rows[index].extra["condition_val"]) == condition
                       for index in custom["row_indices"])


def test_workspace_demo_snapshot_and_html(tmp_path, monkeypatch):
    database = tmp_path / "test.db"
    seed_database(database)
    monkeypatch.setenv("SQLITE_DB_PATH", str(database))
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()
    url = "/experiment/exp03_ph_temp"
    page = BeautifulSoup(client.get(url).data, "html.parser")
    assert "第一版已開放" in page.get_text()
    csrf = page.select_one("input[name=csrf_token]")["value"]
    started = client.post(url + "/demo", data={"csrf_token": csrf})
    assert started.status_code == 302
    page = BeautifulSoup(client.get(started.location).data, "html.parser")
    form = page.select_one("#analysis-form")
    fields = {e["name"]: e.get("value", "") for e in form.select("input[type=hidden][name]")}
    for element in page.select('[form="analysis-form"][name]'):
        selected = element.select_one("option[selected]") if element.name == "select" else None
        fields[element["name"]] = selected.get("value", "") if selected else element.get("value", "")
    saved = client.post(form["action"].rsplit("/", 1)[0] + "/save", data=fields)
    assert saved.status_code == 302
    run = get_run(saved.location.rsplit("/", 1)[-1])
    assert run.summary.result_table[0]["relative_mean"] == 50
    assert "並非完整合成不確定度" in run.summary.metrics["relative_sd_explanation"]
    assert "固定參考基準" in run.summary.metrics["display_spec"]["results"]["relative_sd"]["label"]
    raw_export = client.get(saved.location + "/export/csv")
    restored = import_observations(io.BytesIO(raw_export.data), filename="observations.csv",
                                   template_columns=Exp03PhTempPlugin().get_template_columns(),
                                   restore_report_csv=True)
    assert restored.ok, restored.issues
    assert [row.to_dict() for row in restored.rows] == [row.to_dict() for row in run.observations]

    def reject_reanalysis(*args, **kwargs):
        raise AssertionError("saved snapshots must not be reanalyzed")

    monkeypatch.setattr(Exp03PhTempPlugin, "analyze", reject_reanalysis)
    assert client.get(saved.location.replace("exp03_ph_temp", "exp02_enzyme_kinetics")).status_code == 404
    page = BeautifulSoup(client.get(saved.location).data, "html.parser")
    payload = json.loads(page.select_one("#workspace-data").string)["payload"]
    assert payload["layout"]["updatemenus"]
    for kind in ("csv", "results-csv"):
        assert client.get(saved.location + "/export/" + kind).status_code == 200
    workbook = load_workbook(io.BytesIO(client.get(saved.location + "/export/xlsx").data))
    summary_cells = [cell.value for row in workbook["分析摘要"] for cell in row if isinstance(cell.value, str)]
    assert any("並非完整合成不確定度" in value for value in summary_cells)
    header = next(cell for cell in workbook["計算結果"][1] if cell.value == "relative_sd")
    assert "固定參考基準" in header.comment.text
    workbook.close()
    html = client.get(saved.location + "/export/html")
    assert html.status_code == 200 and "相對活性" in html.get_data(as_text=True)
    assert "相對活性標準差（固定參考基準）" in html.get_data(as_text=True)
    assert "並非完整合成不確定度" in html.get_data(as_text=True)
    assert get_run(run.metadata.run_id) == run


def test_diagnostics_are_yes_no_questions(data):
    plugin, _, _ = data
    rules = plugin.get_diagnostic_rules()
    assert 6 <= len(rules) <= 10
    assert all(item["prompt"].count("？") == 1 for item in rules)


@pytest.mark.parametrize("count", [2, 3, 4])
def test_coincident_observations_preserve_statistics_and_all_row_indices(data, count):
    plugin, metadata, rows = data
    for index in range(count):
        rows[index] = replace(rows[index], value=40.0,
                              sample_id=f"sample-{index}" if index < 2 else rows[index].sample_id)
    baseline = plugin.analyze(rows, metadata)
    rows[0] = replace(rows[0], extra={**rows[0].extra, "outlier_retained": True})
    before = deepcopy(rows)
    summary = plugin.analyze(rows, metadata)
    assert rows == before
    for actual, expected in zip(summary.result_table, baseline.result_table):
        for field in ("raw_values", "mean", "sd", "biological_n", "technical_count",
                      "relative_mean", "relative_sd"):
            assert actual[field] == expected[field]
    assert "OUTLIER_RETAINED" in codes(summary)
    traces = summary.plotly_payload["traces"]
    raw, relative = traces[0], traces[4]
    for trace, value in ((raw, 40.0), (relative, 50.0)):
        position = next(i for i, (x, y) in enumerate(zip(trace["x"], trace["y"]))
                        if x == 6.0 and y == value)
        assert set(trace["customdata"][position]["row_indices"]) == set(range(count))
        assert f"{count} 筆觀測" in trace["text"][position]
        assert "sample-0" in trace["text"][position] and "sample-1" in trace["text"][position]
        assert "待核對" in trace["text"][position] and "點擊" in trace["text"][position]
        assert trace["marker"]["line"]["color"][position] == "#c62828"
    if count == 4:
        for mean in (traces[1], traces[5]):
            assert set(mean["customdata"][0]["row_indices"]) == set(range(4))
            assert "同位置有 4 筆觀測" in mean["text"][0] and "待核對" in mean["text"][0]
            assert mean["marker"]["symbol"] == "diamond"
            assert mean["marker"]["line"]["color"] == "#c62828"
    json.dumps(summary.to_dict(), allow_nan=False)


def test_relative_sd_explanation_and_provided_relative_are_distinct(data):
    plugin, metadata, rows = data
    calculated = plugin.analyze(rows, metadata)
    label = calculated.metrics["display_spec"]["results"]["relative_sd"]["label"]
    assert label == "相對活性標準差（固定參考基準）"
    assert "組內離散" in calculated.metrics["relative_sd_explanation"]
    assert "並非完整合成不確定度" in calculated.metrics["relative_sd_explanation"]
    relative_mean = calculated.plotly_payload["traces"][5]
    assert label in relative_mean["text"][0] and "不含參考值不確定性" in relative_mean["text"][0]

    metadata = replace(metadata, conditions={**metadata.conditions, "measurement_type": "已提供的相對活性"})
    provided = plugin.analyze([replace(row, unit="%") for row in rows], metadata)
    assert "參考基準未驗證" in provided.metrics["display_spec"]["results"]["relative_sd"]["label"]
    assert "輸入參考基準未驗證" in provided.metrics["relative_sd_explanation"]
    assert "參考基準未驗證" in provided.plotly_payload["traces"][1]["text"][0]


def test_overlap_hover_escapes_sample_identifiers(data):
    plugin, metadata, rows = data
    rows[0] = replace(rows[0], sample_id="<b>sample</b>")
    text = plugin.analyze(rows, metadata).plotly_payload["traces"][0]["text"][0]
    assert "&lt;b&gt;sample&lt;/b&gt;" in text and "<b>sample</b>" not in text


def test_relative_view_groups_by_its_own_display_coordinates():
    from experiments.exp03_ph_temp.analysis import _chart

    points = [
        {"condition": 6.0, "value": value, "_relative": 0.0, "index": index,
         "label": f"sample-{index}", "marked": False}
        for index, value in enumerate((1e-300, 2e-300))
    ]
    results = [{"condition_val": 6.0, "mean": 1.5e-300, "sd": None,
                "relative_mean": 0.0, "relative_sd": None, "biological_n": 2,
                "_indices": [0, 1]}]
    chart = _chart(results, points, "pH", "反應當下溫度", "已提供的活性數值", "unit", 1e308)
    assert len(chart["traces"][0]["x"]) == 2
    assert chart["traces"][2]["customdata"] == [{"row_indices": [0, 1]}]
    assert "2 筆觀測" in chart["traces"][2]["text"][0]
