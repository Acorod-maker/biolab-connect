"""分析快照的展示資訊。

卡帶可在 metrics.analysis_provenance 提供版本資料，在 metrics.display_spec
提供 version=1 與 metrics/results 欄位設定。欄位設定可含 label、symbol、
unit、precision（小數位）、order、group（summary/detail）、description、
kind（range）、unit_from、true_label、false_label 及巢狀 fields。
設定只接受純資料，並隨快照保存；不從匯入觀測或目前卡帶狀態推定。
"""

from __future__ import annotations

import math
from typing import Any

from contracts.schemas import AnalysisSummary, RunMetadata

PROVENANCE_KEY = "analysis_provenance"
DISPLAY_SPEC_KEY = "display_spec"
RESERVED_METRICS = {PROVENANCE_KEY, DISPLAY_SPEC_KEY}
LEGACY_BRADFORD_NOTICE = (
    "Bradford 卡帶目前為前置計算預覽，完整曲線及品質驗證仍待實驗任務完成；"
    "結果不可視為正式科學結論。此快照的分析版本資訊不明，請保守解讀。"
)


def saved_source_label(meta: RunMetadata, has_source_file: bool) -> str:
    if not meta.is_synthetic_demo:
        return "使用者資料"
    if meta.run_id.startswith("DEMO"):
        return "教學示範"
    if has_source_file:
        return "合成資料衍生" if meta.parent_run_id else "使用者匯入合成資料"
    return "示範衍生"


def analysis_presentation(exp_id: str, summary: AnalysisSummary | None) -> dict[str, Any]:
    if summary is None:
        return {"notice": "尚無此版本的分析快照；不會自動重新分析或覆寫歷史版本。", "provenance": None}

    provenance = summary.metrics.get(PROVENANCE_KEY)
    if not (
        isinstance(provenance, dict)
        and type(provenance.get("schema_version")) is int
        and provenance["schema_version"] == 1
        and provenance.get("module") == summary.exp_id == exp_id
        and isinstance(provenance.get("analysis_version"), str)
        and provenance["analysis_version"].strip()
        and provenance.get("method_version") == summary.method_version
        and provenance.get("method_support") in ("supported", "unsupported")
        and "is_preview" in provenance
        and (type(provenance["is_preview"]) is bool or provenance["is_preview"] is None)
        and provenance.get("scope") in ("educational", "not_applicable")
        and (provenance["method_support"] != "supported" or type(provenance["is_preview"]) is bool)
        and isinstance(provenance.get("limitations"), str)
        and provenance["limitations"].strip()
    ):
        if exp_id == "exp01_bradford":
            notice = LEGACY_BRADFORD_NOTICE
            if summary.method_version in ("BCA", "BCA (規格預留)"):
                notice += " 此 BCA 歷史快照的模型及支援狀態未經確認，不可視為已驗證的 BCA 結果。"
        else:
            notice = "此分析快照缺少可靠版本資訊；請核對品質旗標與限制，勿推定方法已驗證。"
        return {"notice": notice, "provenance": None}

    notice = provenance["limitations"]
    if provenance["method_support"] == "unsupported":
        notice = "目前選擇的方法尚未支援。 " + notice
    elif provenance["is_preview"] is True:
        notice = "此分析結果為預覽，不能視為正式科學結論。 " + notice
    return {"notice": notice, "provenance": provenance}


def _spec(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text_option(spec: dict[str, Any], key: str, default: str = "") -> str:
    value = spec.get(key)
    return value if isinstance(value, str) else default


def _ordered(keys: list[str], specs: dict[str, Any]) -> list[str]:
    def order(key: str) -> int:
        value = _spec(specs.get(key)).get("order")
        return value if type(value) is int else 1000
    return sorted(keys, key=order)


def _label(key: str, spec: dict[str, Any]) -> str:
    label = _text_option(spec, "label", key)
    symbol = _text_option(spec, "symbol")
    unit = _text_option(spec, "unit")
    return label + (f" ({symbol})" if symbol else "") + (f"（{unit}）" if unit else "")


def _result_options(summary: AnalysisSummary, fields: dict[str, Any], key: str) -> dict[str, Any]:
    options = dict(_spec(fields.get(key)))
    source = options.get("unit_from")
    if isinstance(source, str) and isinstance(summary.metrics.get(source), str):
        options["unit"] = summary.metrics[source]
    return options


def _scalar(value: Any, spec: dict[str, Any]) -> dict[str, Any]:
    raw = None
    if value is None or value == "":
        text = "—"
    elif isinstance(value, bool):
        text = _text_option(spec, "true_label" if value else "false_label", "是" if value else "否")
    elif isinstance(value, (int, float)):
        raw = str(value)
        precision = spec.get("precision", 4)
        if type(precision) is not int or not 0 <= precision <= 12:
            precision = 4
        if isinstance(value, float) and not math.isfinite(value):
            text = "無效數值"
        elif value == 0:
            text = "0"
        elif abs(value) >= 1e7 or abs(value) <= max(1e-4, 0.5 * 10 ** -precision):
            text = f"{value:.{max(precision, 1)}e}"
        else:
            text = f"{value:.{precision}f}".rstrip("0").rstrip(".") if precision else f"{value:.0f}"
    else:
        text = str(value)
    return {"kind": "scalar", "text": text, "raw": raw}


def _node(value: Any, spec: dict[str, Any]) -> dict[str, Any]:
    fields = _spec(spec.get("fields"))
    if spec.get("kind") == "range" and isinstance(value, (list, tuple)) and len(value) == 2:
        left, right = (_node(item, {}) for item in value)
        if left["kind"] == right["kind"] == "scalar":
            return {"kind": "scalar", "text": left["text"] + " – " + right["text"],
                    "raw": f"{value[0]} – {value[1]}"}
    if isinstance(value, dict):
        keys = _ordered(list(value), fields)
        return {"kind": "mapping", "entries": [
            {"label": _label(key, _spec(fields.get(key))), "node": _node(value[key], _spec(fields.get(key)))}
            for key in keys
        ]}
    if isinstance(value, (list, tuple)):
        if value and all(isinstance(item, dict) for item in value):
            keys = _ordered(list(dict.fromkeys(key for item in value for key in item)), fields)
            return {"kind": "table", "columns": [_label(key, _spec(fields.get(key))) for key in keys],
                    "rows": [[_node(item.get(key), _spec(fields.get(key))) for key in keys] for item in value]}
        return {"kind": "list", "items": [_node(item, {}) for item in value]}
    return _scalar(value, spec)


def display_context(summary: AnalysisSummary | None) -> dict[str, Any]:
    """可選 metrics.display_spec v1：metrics/results 以欄位 key 對應純資料展示設定。"""
    if summary is None:
        return {"summary": [], "details": [], "columns": [], "rows": []}
    supplied = _spec(summary.metrics.get(DISPLAY_SPEC_KEY))
    spec = supplied if type(supplied.get("version")) is int and supplied["version"] == 1 else {}
    metric_specs = _spec(spec.get("metrics"))
    result_specs = _spec(spec.get("results"))
    keys = [key for key in summary.metrics if key not in RESERVED_METRICS]
    cards: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []
    for key in _ordered(keys, metric_specs):
        options = dict(_spec(metric_specs.get(key)))
        unit_from = options.get("unit_from")
        if isinstance(unit_from, str) and isinstance(summary.metrics.get(unit_from), str):
            options["unit"] = summary.metrics[unit_from]
        value = summary.metrics[key]
        item = {"label": _label(key, options), "node": _node(value, options),
                "description": _text_option(options, "description")}
        group = options.get("group")
        if group != "detail" and item["node"]["kind"] == "scalar":
            cards.append(item)
        else:
            details.append(item)
    columns = _ordered(list(dict.fromkeys(key for row in summary.result_table for key in row)), result_specs)
    return {
        "summary": cards, "details": details,
        "columns": [_label(key, _result_options(summary, result_specs, key)) for key in columns],
        "rows": [[_node(row.get(key), _result_options(summary, result_specs, key)) for key in columns]
                 for row in summary.result_table],
    }


def result_labels(summary: AnalysisSummary | None, keys: list[str]) -> list[str]:
    if summary is None:
        return keys
    supplied = _spec(summary.metrics.get(DISPLAY_SPEC_KEY))
    spec = supplied if type(supplied.get("version")) is int and supplied["version"] == 1 else {}
    fields = _spec(spec.get("results"))
    return [_label(key, _result_options(summary, fields, key)) for key in keys]


def result_fields(summary: AnalysisSummary) -> tuple[list[str], dict[str, str]]:
    """回傳完整結果欄位聯集及快照所記錄的單位。"""
    supplied = _spec(summary.metrics.get(DISPLAY_SPEC_KEY))
    spec = supplied if type(supplied.get("version")) is int and supplied["version"] == 1 else {}
    fields = _spec(spec.get("results"))
    keys = _ordered(list(dict.fromkeys(key for row in summary.result_table for key in row)), fields)
    units = {}
    for key in keys:
        options = _result_options(summary, fields, key)
        unit = options.get("unit")
        if isinstance(unit, str) and unit:
            units[key] = unit
    return keys, units


def metric_labels(summary: AnalysisSummary) -> dict[str, str]:
    supplied = _spec(summary.metrics.get(DISPLAY_SPEC_KEY))
    spec = supplied if type(supplied.get("version")) is int and supplied["version"] == 1 else {}
    fields = _spec(spec.get("metrics"))
    labels = {}
    for key in _ordered([key for key in summary.metrics if key not in RESERVED_METRICS], fields):
        options = dict(_spec(fields.get(key)))
        source = options.get("unit_from")
        if isinstance(source, str) and isinstance(summary.metrics.get(source), str):
            options["unit"] = summary.metrics[source]
        labels[key] = _label(key, options)
    return labels


def result_precision(summary: AnalysisSummary, key: str) -> int:
    supplied = _spec(summary.metrics.get(DISPLAY_SPEC_KEY))
    fields = _spec(supplied.get("results")) if type(supplied.get("version")) is int and supplied["version"] == 1 else {}
    precision = _spec(fields.get(key)).get("precision", 4)
    return precision if type(precision) is int and 0 <= precision <= 12 else 4
