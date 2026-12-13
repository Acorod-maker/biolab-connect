"""已記錄 pH／溫度資料的描述統計，不推定普遍最適條件。"""

from __future__ import annotations

import math
from collections import defaultdict
from copy import deepcopy
from html import escape
from statistics import fmean, stdev
from typing import Any, Literal

from contracts.schemas import AnalysisSummary, ObservationRow, QualityFlag, RunMetadata, ThreeSentences

from .display import DISPLAY_SPEC

EXP_ID = "exp03_ph_temp"
METHODS = {"pH 活性測試": ("pH", "pH"), "溫度活性測試": ("溫度", "°C")}
MEASUREMENT_TYPES = {"原始量測訊號", "已提供的活性數值", "已提供的相對活性", "初速", "終點訊號"}
MODES = {"反應當下溫度", "預先保溫後剩餘活性"}
LIMITATION = ("僅描述已提供條件及觀測；差異可能受其他因素影響，不可推定因果或普遍最適條件。"
              "技術重測先依生物重複平均；固定參考基準換算的相對活性 SD 僅描述組內離散，"
              "未包含參考值不確定性，並非完整合成不確定度。已提供的相對活性之參考基準未經驗證。"
              "未自動刪除或偵測偏離點。")


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, (bool, dict, list, tuple)):
        return None
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _mean(values: list[float]) -> float:
    value = float(fmean(values))
    if not math.isfinite(value):
        raise ValueError("nonfinite mean")
    return value


def _chart(results: list[dict[str, Any]], points: list[dict[str, Any]],
           kind: str, mode: str, measurement_type: str, unit: str,
           reference: float | None) -> dict[str, Any]:
    title = f"{kind}－{measurement_type}（{mode}）"
    raw_title = f"{measurement_type}（{unit}）"
    locations_by_mode: dict[bool, dict[tuple[float, float], list[dict[str, Any]]]] = {}

    def observation_trace(relative: bool) -> dict[str, Any]:
        value_key = "_relative" if relative else "value"
        mean_key = "relative_mean" if relative else "mean"
        locations: dict[tuple[float, float], list[dict[str, Any]]] = defaultdict(list)
        for point in points:
            locations[(point["condition"], point[value_key])].append(point)
        locations_by_mode[relative] = locations
        means = {(result["condition_val"], result[mean_key]): result for result in results}
        trace: dict[str, Any] = {
            "type": "scatter", "mode": "markers",
            "name": "相對活性觀測" if relative else "原始觀測",
            "x": [], "y": [], "text": [], "customdata": [],
            "hovertemplate": "%{text}<extra></extra>",
            "marker": {"size": [], "color": "#177d86", "opacity": 0.85,
                       "line": {"width": 2, "color": []}},
        }
        for (x, y), group in locations.items():
            mean = means.get((x, y))
            indices = mean["_indices"] if mean is not None else [p["index"] for p in group]
            labels = "<br>".join(escape(p["label"]) for p in group)
            overlap = "<br>此處亦為平均值，反查包含該條件所有觀測。" if mean is not None else ""
            marked = "<br>含來源標記的待核對觀測。" if any(p["marked"] for p in group) else ""
            trace["x"].append(x)
            trace["y"].append(y)
            trace["text"].append(f"{escape(kind)}：{x}<br>觀測值：{y}<br>此位置有 {len(group)} 筆觀測"
                                 f"<br>樣本／生物重複／技術重測：<br>{labels}{marked}{overlap}"
                                 "<br>點擊查看相關原始資料。")
            trace["customdata"].append({"row_indices": list(indices)})
            trace["marker"]["size"].append(14 if len(group) > 1 else 9)
            trace["marker"]["line"]["color"].append("#c62828" if any(p["marked"] for p in group) else "#177d86")
        return trace

    def mean_trace(result: dict[str, Any], relative: bool) -> dict[str, Any]:
        value = result["relative_mean"] if relative else result["mean"]
        sd = result["relative_sd"] if relative else result["sd"]
        label = "相對平均" if relative else "平均值"
        sd_label = ("相對活性標準差（固定參考基準），不含參考值不確定性" if relative
                    else "生物重複標準差")
        if measurement_type == "已提供的相對活性":
            sd_label = "已提供相對活性的標準差（參考基準未驗證）"
        text = (f"{escape(kind)}：{result['condition_val']}<br>{label}：{value}"
                f"<br>{sd_label}：{sd if sd is not None else '資料不足'}"
                f"<br>獨立生物重複數：{result['biological_n']}<br>點擊查看該條件所有原始資料。")
        coincident = locations_by_mode[relative].get((result["condition_val"], value), [])
        if coincident:
            labels = "<br>".join(escape(p["label"]) for p in coincident)
            marked = "<br>含來源標記的待核對觀測。" if any(p["marked"] for p in coincident) else ""
            text += f"<br>同位置有 {len(coincident)} 筆觀測：<br>{labels}{marked}"
        trace: dict[str, Any] = {
            "type": "scatter", "mode": "markers",
            "name": f"{label}（{kind} {result['condition_val']}，n={result['biological_n']}）",
            "x": [result["condition_val"]], "y": [value], "text": [text],
            "hovertemplate": "%{text}<extra></extra>",
            "customdata": [{"row_indices": list(result["_indices"])}],
            "marker": {"symbol": "diamond", "size": 15, "color": "#173b50",
                       "line": {"color": "#c62828" if any(p["marked"] for p in coincident) else "#ffffff",
                                "width": 3 if any(p["marked"] for p in coincident) else 2}},
        }
        if sd is not None:
            trace["error_y"] = {"type": "data", "array": [sd], "visible": True,
                                "color": "#173b50", "thickness": 2, "width": 6}
        if relative:
            trace["visible"] = False
        return trace

    traces = [observation_trace(False)] + [mean_trace(result, False) for result in results]
    layout: dict[str, Any] = {
        "title": title,
        "xaxis": {"title": "pH" if kind == "pH" else "溫度（°C）"},
        "yaxis": {"title": raw_title},
        "legend": {"title": {"text": "點位重疊時可點圖例隱藏其他資料"}},
    }
    if reference is not None:
        relative = [observation_trace(True)] + [mean_trace(result, True) for result in results]
        relative[0]["visible"] = False
        raw_count = len(traces)
        traces.extend(relative)
        layout["updatemenus"] = [{"type": "buttons", "buttons": [
            {"label": measurement_type, "method": "update",
             "args": [{"visible": [True] * raw_count + [False] * len(relative)},
                      {"yaxis.title.text": raw_title, "title.text": title}]},
            {"label": "相對活性", "method": "update",
             "args": [{"visible": [False] * raw_count + [True] * len(relative)},
                      {"yaxis.title.text": "相對活性（%）", "title.text": f"{kind}－相對活性（{mode}）"}]},
        ]}]
    return {"traces": traces, "layout": layout}


def analyze_activity(rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
    flags: list[QualityFlag] = []
    missing: list[str] = []
    status: Literal["ok", "needs_info", "error"] = "ok"
    conditions = metadata.conditions
    definition = METHODS.get(metadata.method_version)
    kind, expected_unit = definition if definition else ("未確認", "")
    mode = conditions.get("assay_mode")
    measurement = conditions.get("measurement_type")
    reference_id = conditions.get("reference_id")
    valid_reference_id = reference_id.strip() if isinstance(reference_id, str) else ""
    unit_set = {row.unit.strip() for row in rows if isinstance(row.unit, str) and row.unit.strip()}
    unit = next(iter(unit_set)) if len(unit_set) == 1 else ""
    metrics: dict[str, Any] = {
        "condition_kind": kind,
        "condition_unit": conditions.get("condition_unit") if isinstance(conditions.get("condition_unit"), str) else None,
        "assay_mode": mode if isinstance(mode, str) and mode else "未確認",
        "measurement_type": measurement if isinstance(measurement, str) and measurement else "未確認",
        "measurement_unit": unit or None,
        "reference_source": "尚未確認",
        "highest_conditions": [],
        "raw_observations": [],
        "display_spec": deepcopy(DISPLAY_SPEC),
        "analysis_provenance": {
            "schema_version": 1, "module": EXP_ID, "analysis_version": "1.2.0",
            "method_version": metadata.method_version, "method_support": "supported" if definition else "unsupported",
            "is_preview": False if definition else None, "scope": "educational" if definition else "not_applicable",
            "limitations": LIMITATION if definition else "此方法未支援，不進行條件分析。",
        },
    }

    def issue(code: str, message: str, *, field: str | None = None,
              sample_id: str | None = None, blocker: bool = False) -> None:
        nonlocal status
        flags.append(QualityFlag(code, "blocker" if blocker else "warning", message, sample_id))
        if field and field not in missing:
            missing.append(field)
        if blocker:
            status = "error"
        elif status == "ok":
            status = "needs_info"

    if not definition or metadata.exp_id != EXP_ID:
        issue("METHOD_OR_EXPERIMENT_INVALID", "實驗或方法版本不受支援。", blocker=True)
    if mode not in MODES:
        issue("MODE_MISSING", "尚未確認反應當下溫度或預先保溫後剩餘活性模式。", field="assay_mode")
    if measurement not in MEASUREMENT_TYPES:
        issue("MEASUREMENT_TYPE_MISSING", "尚未確認量測資料類型。", field="measurement_type")
    condition_unit = conditions.get("condition_unit")
    if not condition_unit:
        issue("CONDITION_UNIT_MISSING", "尚未確認條件單位。", field="condition_unit")
    elif definition and condition_unit != expected_unit:
        issue("CONDITION_UNIT_MISMATCH", "條件單位與方法不一致；不可混合 pH 與溫度。", field="condition_unit", blocker=True)
    if not isinstance(conditions.get("buffer_system"), str) or not conditions["buffer_system"].strip():
        issue("BUFFER_MISSING", "尚未記錄緩衝液種類。", field="buffer_system")
    assay_time = _number(conditions.get("assay_time"))
    if assay_time is None:
        issue("ASSAY_TIME_MISSING", "尚未記錄有效的量測時間。", field="assay_time")
    elif assay_time < 0:
        issue("ASSAY_TIME_INVALID", "量測時間不得為負值。", field="assay_time", blocker=True)
    if not rows:
        issue("NO_OBSERVATIONS", "未提供觀測資料。", field="observations")
    if not metadata.group_id or any(row.group_id != metadata.group_id or row.run_id != metadata.run_id for row in rows):
        issue("RUN_MISMATCH", "觀測資料的版本或組別與紀錄不符。", blocker=True)
    if len(unit_set) > 1:
        issue("UNIT_MISMATCH", "量測單位不一致，不能合併統計。", field="unit", blocker=True)
    if measurement == "已提供的相對活性" and unit and unit != "%":
        issue("RELATIVE_UNIT_INVALID", "已提供的相對活性需使用百分比單位 %。", field="unit", blocker=True)

    points: list[dict[str, Any]] = []
    factors: dict[str, dict[float, set[str]]] = defaultdict(lambda: defaultdict(set))
    seen: set[tuple[float, str, str]] = set()
    for index, row in enumerate(rows):
        condition = _number(row.extra.get("condition_val"))
        value = _number(row.value)
        metrics["raw_observations"].append({
            "row_index": index, "sample_id": row.sample_id, "biological_repeat_id": row.biological_repeat_id,
            "technical_repeat_id": row.technical_repeat_id, "condition_val": condition, "value": value,
            "unit": row.unit if isinstance(row.unit, str) else None,
        })
        if not row.sample_id or not row.biological_repeat_id or not row.technical_repeat_id:
            issue("MISSING_ID", "樣本或重複識別碼缺失。", field="repeat_id", sample_id=row.sample_id, blocker=True)
        if row.sample_role not in ("unknown", "standard", "reference"):
            issue("UNSUPPORTED_ROLE", "僅支援 unknown、standard 或 reference 觀測。", sample_id=row.sample_id, blocker=True)
        if not isinstance(row.unit, str) or not row.unit.strip():
            issue("UNIT_MISSING", "觀測缺少量測單位。", field="unit", sample_id=row.sample_id, blocker=True)
        if value is None:
            issue("INVALID_VALUE", "觀測值不是有效有限數值。", field="value", sample_id=row.sample_id, blocker=True)
        if condition is None:
            issue("CONDITION_MISSING", "缺少有效的條件數值。", field="condition_val", sample_id=row.sample_id)
        annotation = row.extra.get("outlier_retained")
        marked = annotation is True or (isinstance(annotation, str) and annotation.strip().lower() in {"true", "1", "yes", "是"})
        if marked:
            flags.append(QualityFlag("OUTLIER_RETAINED", "warning",
                                     "來源人工標記待核對的觀測已保留並以紅框提示；並非自動判定，請核對來源。",
                                     row.sample_id))
        elif annotation is not None and annotation is not False and not (
            isinstance(annotation, str) and annotation.strip().lower() in {"", "false", "0", "no", "否"}
        ):
            issue("INVALID_OUTLIER_ANNOTATION", "無法辨識偏離點註記，請核對來源。", sample_id=row.sample_id)
        for field, expected in (("condition_type", kind), ("condition_unit", condition_unit),
                                ("measurement_type", measurement), ("assay_mode", mode),
                                ("method_version", metadata.method_version)):
            supplied = row.extra.get(field)
            if supplied not in (None, "") and supplied != expected:
                issue("ROW_METADATA_MISMATCH", f"觀測中的 {field} 與本次紀錄不一致，不能合併。",
                      field=field, sample_id=row.sample_id, blocker=True)
        if condition is None or value is None:
            continue
        identity = (condition, row.biological_repeat_id, row.technical_repeat_id)
        if identity in seen:
            issue("DUPLICATE_REPEAT_ID", "同一條件及生物重複的技術識別碼重複，無法合併統計。",
                  field="technical_repeat_id", sample_id=row.sample_id, blocker=True)
        seen.add(identity)
        for field in ("buffer_system", "assay_time", "enzyme_amount", "substrate_conc",
                      "temperature_c" if kind == "pH" else "ph"):
            supplied = row.extra.get(field, conditions.get(field))
            if supplied not in (None, ""):
                number = _number(supplied)
                canonical = str(number) if field != "buffer_system" and number is not None else str(supplied).strip()
                factors[field][condition].add(canonical)
        points.append({"index": index, "row": row, "condition": condition, "value": value, "marked": marked,
                       "label": f"{row.sample_id} / {row.biological_repeat_id} / {row.technical_repeat_id}"})

    confounded = False
    for field, by_condition in factors.items():
        if any(len(values) > 1 for values in by_condition.values()):
            issue("WITHIN_CONDITION_CONFLICT", f"同一條件的 {field} 不一致，無法合併平均。",
                  field=field, blocker=True)
        if len(set().union(*by_condition.values())) > 1:
            confounded = True
            issue("CONFOUNDED_CONDITIONS", f"不同條件的 {field} 也有變化，不能歸因於單一因素。", field=field)

    results: list[dict[str, Any]] = []
    groups: dict[float, list[dict[str, Any]]] = defaultdict(list)
    for point in points:
        groups[point["condition"]].append(point)
    can_compare = (status != "error" and definition and mode in MODES and measurement in MEASUREMENT_TYPES
                   and condition_unit == expected_unit and unit)
    if can_compare:
        for condition, group in sorted(groups.items()):
            by_bio: dict[str, list[float]] = defaultdict(list)
            for point in group:
                by_bio[point["row"].biological_repeat_id].append(point["value"])
            try:
                bio_means = [_mean(values) for values in by_bio.values()]
                mean = _mean(bio_means)
                sd = float(stdev(bio_means)) if len(bio_means) >= 2 else None
                if sd is not None and not math.isfinite(sd):
                    raise ValueError("nonfinite SD")
            except (ValueError, OverflowError):
                issue("STATISTICS_INVALID", f"{kind} {condition} 的統計結果無法表示。")
                continue
            quality = []
            if len(bio_means) < 2:
                quality.append("生物重複不足，無法計算 SD")
                issue("BIOLOGICAL_REPEATS_INSUFFICIENT", f"{kind} {condition} 的生物重複不足，SD 未計算。")
            if confounded:
                quality.append("其他條件有差異")
            if any(point["marked"] for point in group):
                quality.append("保留來源註記的偏離點")
            results.append({
                "condition_val": condition, "condition_kind": kind, "assay_mode": mode,
                "measurement_type": measurement, "unit": unit, "raw_values": [point["value"] for point in group],
                "mean": mean, "sd": sd, "biological_n": len(bio_means), "technical_count": len(group),
                "relative_mean": None, "relative_sd": None, "reference_source": "尚未確認",
                "quality": "；".join(quality) if quality else "請依限制判讀",
                "_indices": [point["index"] for point in group],
            })

    reference: float | None = None
    if measurement == "已提供的相對活性":
        metrics["reference_source"] = (f"輸入已為相對活性；紀錄的參考組：{valid_reference_id}（未驗證）"
                                       if valid_reference_id else "輸入已為相對活性；參考組未記錄")
        if not valid_reference_id:
            issue("REFERENCE_MISSING", "已提供相對活性但未記錄參考組來源；不重新正規化。", field="reference_id")
        for result in results:
            result["relative_mean"], result["relative_sd"] = result["mean"], result["sd"]
            result["reference_source"] = metrics["reference_source"]
    elif measurement in {"已提供的活性數值", "初速"}:
        matching = [point for point in points if point["row"].sample_id == valid_reference_id] if valid_reference_id else []
        if not valid_reference_id or not matching:
            issue("REFERENCE_MISSING", "參考組未提供或找不到對應樣本，不能計算相對活性。", field="reference_id")
        elif len({point["condition"] for point in matching}) != 1:
            issue("REFERENCE_AMBIGUOUS", "參考樣本跨越多個條件，無法確認基準。", field="reference_id")
        elif (can_compare and len(results) == len(groups) and not confounded and len(points) == len(rows)
              and isinstance(conditions.get("buffer_system"), str) and conditions["buffer_system"].strip()
              and assay_time is not None and assay_time >= 0):
            ref_bios: dict[str, list[float]] = defaultdict(list)
            for point in matching:
                ref_bios[point["row"].biological_repeat_id].append(point["value"])
            if len(ref_bios) < 2:
                issue("REFERENCE_INSUFFICIENT", "參考組少於兩個生物重複，不計算相對活性。", field="reference_id")
            else:
                try:
                    candidate = _mean([_mean(values) for values in ref_bios.values()])
                    if candidate <= 0:
                        raise ValueError("nonpositive reference")
                    relative_values = [point["value"] / candidate * 100 for point in points]
                    relative_means = [result["mean"] / candidate * 100 for result in results]
                    relative_sds = [result["sd"] / candidate * 100 if result["sd"] is not None else None
                                    for result in results]
                    if not all(math.isfinite(value) for value in relative_values + relative_means +
                               [sd for sd in relative_sds if sd is not None]):
                        raise ValueError("nonfinite relative values")
                    reference = candidate
                    metrics["reference_source"] = f"樣本 {valid_reference_id}；{len(ref_bios)} 個生物重複的平均"
                    for point, value in zip(points, relative_values):
                        point["_relative"] = value
                    for result, mean, sd in zip(results, relative_means, relative_sds):
                        result.update(relative_mean=mean, relative_sd=sd, reference_source=metrics["reference_source"])
                except (ValueError, OverflowError, ZeroDivisionError):
                    issue("REFERENCE_INVALID", "參考平均值無效、非正數或無法計算有限百分比。", field="reference_id")
        elif confounded:
            issue("REFERENCE_CONFOUNDED", "其他條件混雜，未計算跨條件相對活性。", field="reference_id")
        else:
            issue("REFERENCE_CONTEXT_INSUFFICIENT", "量測條件或觀測資料不完整，未計算相對活性。")
    elif measurement in {"原始量測訊號", "終點訊號"}:
        metrics["reference_source"] = "原始訊號未確認為活性，不計算相對活性。"

    if measurement == "已提供的相對活性":
        metrics["relative_sd_explanation"] = (
            "已提供相對活性的生物重複標準差描述組內離散；輸入參考基準未驗證，"
            "未估計參考值不確定性或完整合成不確定度。")
        metrics["display_spec"]["results"]["relative_sd"]["label"] = "已提供相對活性的標準差（參考基準未驗證）"
    else:
        metrics["relative_sd_explanation"] = (
            "生物重複 SD 描述組內離散；相對活性 SD 以固定參考基準等比例換算，"
            "不含參考值不確定性，並非完整合成不確定度。") if reference is not None else "相對活性標準差未計算。"

    payload: dict[str, Any] = {"traces": [], "layout": {}, "figures": []}
    if results and len(results) == len(groups) and len(points) == len(rows) and status != "error":
        payload.update(_chart(results, points, kind, mode, measurement, unit, reference))
    if results:
        maximum = max(result["mean"] for result in results)
        highest = [result["condition_val"] for result in results if result["mean"] == maximum]
        metrics["highest_conditions"] = highest
        observed = f"在已提供資料中，最高平均量測值出現在 {kind} {', '.join(str(x) for x in highest)}。"
    else:
        observed = "目前無可合併判讀的條件平均值。"
    for result in results:
        result.pop("_indices", None)
    return AnalysisSummary(
        metadata.run_id, EXP_ID, metadata.method_version, status, missing, flags, metrics, results, payload,
        ThreeSentences(observed,
                       f"根據 {len(rows)} 筆觀測；技術重測先按生物重複平均，量測模式：{mode if mode in MODES else '未確認'}。",
                       "不能據此宣稱普遍最適 pH、最適溫度、因果關係或已驗證的酵素特性。"),
    )
