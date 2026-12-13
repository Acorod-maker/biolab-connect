"""分析已記錄的時間訊號或初速；不移除偏離觀測。"""

from __future__ import annotations

import math
import warnings
from collections import defaultdict
from copy import deepcopy
from html import escape
from statistics import fmean, stdev
from typing import Any, Literal

import numpy as np
from scipy.optimize import OptimizeWarning, curve_fit
from scipy.stats import linregress, t

from contracts.schemas import AnalysisSummary, ObservationRow, QualityFlag, RunMetadata, ThreeSentences

from .display import DISPLAY_SPEC

EXP_ID = "exp02_enzyme_kinetics"
LIMITATION = ("Michaelis–Menten 僅為所提供資料範圍內的教學模型；擬合與飽和檢查"
              "不能證明方法已驗證、參數可靠或適用於其他條件。偏離檢查僅供核對，所有點均保留。")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list, tuple)):
        return None
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _model(x, vmax, km):
    return vmax * (x / (km + x))


def _time_deviations(times: list[float], values: list[float], slope: float, intercept: float) -> set[int] | None:
    """假設殘差獨立的探索性外部學生化殘差檢查；不篩除資料。"""
    count = len(times)
    if count < 5:
        return None
    try:
        scale = max(abs(value) for value in values)
        if scale == 0:
            return set()
        span = max(times) - min(times)
        if not math.isfinite(span) or span <= 0:
            return None
        x = [(value - min(times)) / span for value in times]
        mean = fmean(x)
        sxx = math.fsum((value - mean) ** 2 for value in x)
        residuals = [value / scale - ((slope / scale) * time + intercept / scale)
                     for value, time in zip(values, times)]
        if not sxx or not all(math.isfinite(value) for value in residuals):
            return None
        sse = math.fsum(value * value for value in residuals)
        tolerance = 64 * np.finfo(float).eps
        if max(abs(value) for value in residuals) <= tolerance:
            return set()
        critical = float(t.isf(0.05 / (2 * count), count - 3))
        found = set()
        for index, (value, residual) in enumerate(zip(x, residuals)):
            leverage = 1 / count + (value - mean) ** 2 / sxx
            if 1 - leverage <= 1e-12:
                return None
            deleted = max(0.0, sse - residual * residual / (1 - leverage))
            if deleted <= sse * 1e-12:
                if abs(residual) > tolerance:
                    found.add(index)
            elif abs(residual) / math.sqrt(deleted / (count - 3) * (1 - leverage)) > critical:
                found.add(index)
        return found
    except (ValueError, OverflowError, ZeroDivisionError, FloatingPointError):
        return None


def analyze_kinetics(rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
    flags: list[QualityFlag] = []
    missing: list[str] = []
    status: Literal["ok", "needs_info", "error"] = "ok"
    conditions = metadata.conditions
    mode = conditions.get("input_mode")
    supported = metadata.method_version == "Michaelis-Menten"
    metrics: dict[str, Any] = {
        "model": "Michaelis–Menten 非線性教學模型",
        "input_mode": mode if isinstance(mode, str) else None,
        "substrate_unit": conditions.get("substrate_unit") if isinstance(conditions.get("substrate_unit"), str) else None,
        "rate_unit": None, "vmax": None, "km": None, "model_status": "未執行",
        "valid_rate_count": 0, "reliability": "尚無可支持的模型參數。",
        "regressions": [], "repeatability": [], "biological_n": 0,
        "deviation_check": "", "manual_review_count": 0,
        "analysis_provenance": {
            "schema_version": 1, "module": EXP_ID, "analysis_version": "1.2.0",
            "method_version": metadata.method_version, "method_support": "supported" if supported else "unsupported",
            "is_preview": False if supported else None, "scope": "educational" if supported else "not_applicable",
            "limitations": LIMITATION if supported else "所選方法尚未支援，不執行 Michaelis–Menten 分析。",
        },
        "display_spec": deepcopy(DISPLAY_SPEC),
    }
    results: list[dict[str, Any]] = []
    payload: dict[str, Any] = {"traces": [], "layout": {}, "figures": []}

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

    if metadata.exp_id != EXP_ID or not supported:
        issue("METHOD_OR_EXPERIMENT_INVALID", "實驗或方法版本不受支援。", blocker=True)
    if mode not in ("時間序列", "已知初速"):
        issue("INPUT_MODE_MISSING", "請選擇時間序列或已知初速模式。", field="input_mode")
    for key, label in (("substrate_unit", "受質濃度單位"), ("enzyme_amount_unit", "酵素用量單位")):
        if not isinstance(conditions.get(key), str) or not conditions[key].strip():
            issue("MISSING_CONDITION", f"尚未確認{label}。", field=key)
    for key, label in (("enzyme_amount", "酵素用量"), ("temperature_c", "反應溫度"), ("ph", "pH")):
        value = conditions.get(key)
        if value is None or value == "":
            issue("MISSING_CONDITION", f"尚未記錄{label}。", field=key)
        elif _number(value) is None or (key == "enzyme_amount" and _number(value) <= 0):
            issue("INVALID_CONDITION", f"{label}不是有效數值。", field=key, blocker=True)
    if not rows:
        issue("NO_OBSERVATIONS", "未提供觀測資料。", field="observations")
    if not metadata.group_id or any(row.group_id != metadata.group_id or row.run_id != metadata.run_id for row in rows):
        issue("RUN_MISMATCH", "觀測資料的版本或組別與紀錄不符。", blocker=True)

    start = end = None
    if mode == "時間序列":
        start, end = _number(conditions.get("interval_start_min")), _number(conditions.get("interval_end_min"))
        if start is None or end is None:
            issue("INTERVAL_MISSING", "請記錄有效的初速分析區間（分鐘）。", field="analysis_interval")
        elif start < 0 or end <= start:
            issue("INTERVAL_INVALID", "分析區間須為非負且終點大於起點。", field="analysis_interval", blocker=True)
            start = end = None
        metrics["interval"] = [start, end]

    units = {row.unit.strip() for row in rows if isinstance(row.unit, str) and row.unit.strip()}
    if len(units) > 1:
        issue("INCONSISTENT_UNIT", "觀測單位不一致，不能合併分析。", field="unit", blocker=True)
    if len(units) == 1:
        unit = next(iter(units))
        metrics["rate_unit"] = f"{unit}/min" if mode == "時間序列" else unit if mode == "已知初速" else None

    groups: dict[tuple[str, str, str], list[tuple[int, ObservationRow, float | None]]] = defaultdict(list)
    raw_groups: dict[tuple[str, str, str, str], list[tuple[int, ObservationRow]]] = defaultdict(list)
    manual_indices: set[int] = set()
    auto_deviations_found = False
    for index, row in enumerate(rows):
        sample = row.sample_id
        annotation = row.extra.get("outlier_retained")
        marked = annotation is True or (isinstance(annotation, str) and annotation.strip().lower() in {"true", "1", "yes", "是"})
        if marked:
            manual_indices.add(index)
            flags.append(QualityFlag("OUTLIER_RETAINED", "warning",
                                     "來源人工標記的觀測已保留；此註記不是自動統計判定，請核對。",
                                     sample))
        elif annotation is not None and annotation is not False and not (
            isinstance(annotation, str) and annotation.strip().lower() in {"", "false", "0", "no", "否"}
        ):
            issue("INVALID_OUTLIER_ANNOTATION", "無法辨識來源待核對註記，請核對。", sample_id=sample)
        if not sample or not row.biological_repeat_id or not row.technical_repeat_id:
            issue("MISSING_ID", "樣本或重複識別碼缺失。", field="repeat_id", sample_id=sample, blocker=True)
        if row.sample_role not in ("standard", "unknown"):
            issue("UNSUPPORTED_ROLE", "此模組僅分析 standard 或 unknown 觀測。", sample_id=sample, blocker=True)
        if not isinstance(row.unit, str) or not row.unit.strip():
            issue("MISSING_UNIT", "觀測缺少單位。", field="unit", sample_id=sample, blocker=True)
        if _number(row.value) is None:
            issue("INVALID_VALUE", "觀測值不是有效有限數值。", field="value", sample_id=sample, blocker=True)
        concentration = _number(row.extra.get("substrate_conc"))
        if concentration is None:
            issue("MISSING_SUBSTRATE", "缺少有效受質濃度。", field="substrate_conc", sample_id=sample)
        elif concentration < 0:
            issue("INVALID_SUBSTRATE", "受質濃度不得為負值。", field="substrate_conc", sample_id=sample, blocker=True)
            concentration = None
        supplied_unit = row.extra.get("substrate_unit")
        if supplied_unit not in (None, "") and supplied_unit != conditions.get("substrate_unit"):
            issue("SUBSTRATE_UNIT_MISMATCH", "觀測中的受質單位與實驗條件不一致。", field="substrate_unit",
                  sample_id=sample, blocker=True)
        key = (sample, row.biological_repeat_id, row.technical_repeat_id)
        groups[key].append((index, row, concentration))
        if mode == "時間序列":
            if _number(row.time_min) is None or _number(row.time_min) < 0:
                issue("INVALID_TIME", "時間序列缺少有效非負分鐘數。", field="time_min", sample_id=sample)
            elif _number(row.value) is not None:
                raw_groups[(*key, row.unit if isinstance(row.unit, str) else "")].append((index, row))
        elif mode == "已知初速" and row.time_min is not None:
            issue("MIXED_INPUT_MODE", "已知初速模式不可包含時間序列觀測。", field="input_mode",
                  sample_id=sample, blocker=True)

    if mode == "時間序列":
        for key, points in raw_groups.items():
            points.sort(key=lambda pair: _number(pair[1].time_min))
            payload["traces"].append({
                "type": "scatter", "mode": "markers+lines", "name": " / ".join(key),
                "x": [float(row.time_min) for _, row in points],
                "y": [float(row.value) for _, row in points],
                "customdata": [{"row_indices": [index]} for index, _ in points],
                "text": ["來源人工標記待核對（非自動判定）" if index in manual_indices else "未由來源人工標記"
                         for index, _ in points],
                "hovertemplate": "時間：%{x}<br>訊號：%{y}<br>%{text}<extra>%{fullData.name}</extra>",
                "marker": {"size": 9, "line": {"width": 2,
                           "color": ["#c62828" if index in manual_indices else "#177d86" for index, _ in points]}},
            })
        payload["layout"] = {"title": "原始訊號－時間", "xaxis": {"title": "時間（min）"},
                             "yaxis": {"title": next(iter(units)) if len(units) == 1 else "訊號（單位待核對）"}}
        if start is not None and end is not None:
            payload["layout"]["shapes"] = [{"type": "rect", "xref": "x", "yref": "paper",
                                              "x0": start, "x1": end, "y0": 0, "y1": 1,
                                              "fillcolor": "rgba(0,128,128,0.12)", "line": {"width": 0}}]

    for (sample, bio, tech), points in groups.items():
        concentrations = {conc for _, _, conc in points if conc is not None}
        group_units = {row.unit.strip() for _, row, _ in points if isinstance(row.unit, str) and row.unit.strip()}
        group_rate_unit = (f"{next(iter(group_units))}/min" if mode == "時間序列" else next(iter(group_units))
                           if mode == "已知初速" else None) if len(group_units) == 1 else None
        complete_concentration = len(concentrations) == 1 and all(conc is not None for _, _, conc in points)
        result = {"sample_id": sample, "biological_repeat_id": bio, "technical_repeat_id": tech,
                  "substrate_conc": next(iter(concentrations)) if complete_concentration else None,
                  "rate_source": "區間線性迴歸" if mode == "時間序列" else "使用者提供" if mode == "已知初速" else "未確認",
                  "rate": None, "rate_unit": group_rate_unit, "point_count": None,
                  "r_squared": None, "quality": "待核對",
                  "deviation_check": ("未執行自動偏離檢查" if mode != "時間序列"
                                      else "資料不足或迴歸條件不符，無法判斷"),
                  "_manual": False}
        results.append(result)
        if (len(group_units) != 1 or any(not row.unit or row.sample_role not in ("unknown", "standard")
                                         for _, row, _ in points)):
            continue
        if len(concentrations) != 1 or any(conc is None for _, _, conc in points):
            issue("SUBSTRATE_INCONSISTENT", "同一測量組的受質濃度缺失或不一致。",
                  field="substrate_conc", sample_id=sample)
        if len(concentrations) > 1:
            continue
        if mode == "已知初速":
            if len(points) != 1:
                issue("DUPLICATE_RATE_ID", "同一技術重測有多筆初速，請核對識別碼。",
                      field="technical_repeat_id", sample_id=sample)
                continue
            index, row, _ = points[0]
            if row.time_min is None and _number(row.value) is not None:
                result.update(rate=_number(row.value), point_count=1, quality="已提供")
                result["_indices"] = [index]
                result["_manual"] = index in manual_indices
        elif mode == "時間序列" and start is not None and end is not None:
            if any(_number(row.time_min) is None or _number(row.time_min) < 0 or _number(row.value) is None
                   for _, row, _ in points):
                continue
            selected = [(index, row) for index, row, _ in points if start <= _number(row.time_min) <= end]
            times = [float(row.time_min) for _, row in selected]
            if len(selected) < 3 or len(set(times)) != len(times):
                issue("INSUFFICIENT_INTERVAL", "分析區間至少需要三個不重複的時間點。",
                      field="time_min", sample_id=sample)
                continue
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", RuntimeWarning)
                    fit = linregress(times, [float(row.value) for _, row in selected])
                slope, intercept, r_squared = float(fit.slope), float(fit.intercept), float(fit.rvalue ** 2)
                if not all(math.isfinite(x) for x in (slope, intercept, r_squared)):
                    raise ValueError("nonfinite regression")
            except (ValueError, OverflowError, FloatingPointError, RuntimeWarning):
                issue("REGRESSION_FAILED", "區間迴歸無法取得有效結果。", sample_id=sample)
                continue
            indices = [index for index, _ in selected]
            result.update(rate=slope, point_count=len(selected), r_squared=r_squared, quality="已計算")
            result["_indices"] = indices
            result["_manual"] = any(index in manual_indices for index in indices)
            deviations = _time_deviations(times, [float(row.value) for _, row in selected], slope, intercept)
            result["deviation_check"] = (
                "資料不足，無法判斷" if len(selected) < 5 else
                "數值條件不允許，無法判斷" if deviations is None else
                "已執行，有待核對旗標" if deviations else "已執行，未發現偏離旗標"
            )
            metrics["regressions"].append({"sample_id": sample, "biological_repeat_id": bio,
                                           "technical_repeat_id": tech, "point_count": len(selected),
                                           "intercept": intercept, "r_squared": r_squared, "row_indices": indices,
                                           "deviation_check": result["deviation_check"]})
            if deviations:
                auto_deviations_found = True
                marked = [selected[position] for position in sorted(deviations)]
                payload["traces"].append({
                    "type": "scatter", "mode": "markers", "name": f"{sample} 可能偏離點（保留）",
                    "x": [float(row.time_min) for _, row in marked], "y": [float(row.value) for _, row in marked],
                    "marker": {"symbol": "circle-open", "size": 14, "color": "#c62828",
                               "line": {"color": "#c62828", "width": 3}},
                    "customdata": [{"row_indices": [index]} for index, _ in marked],
                })
                result["quality"] = "偏離點待核對"
                issue("OUTLIER_RETAINED", "區間殘差檢查發現可能偏離點；點位已保留。"
                      "此探索性檢查假設殘差獨立，請核對資料及假設。", sample_id=sample)
        if result["rate"] is not None and not complete_concentration:
            result["quality"] = "受質濃度待核對"
        if result["_manual"]:
            result["quality"] += "；來源人工標記待核對（非自動判定）"

    metrics["manual_review_count"] = len(manual_indices)
    checks: dict[str, int] = {}
    for item in results:
        check = item["deviation_check"]
        checks[check] = checks.get(check, 0) + 1
    metrics["deviation_check"] = ("；".join(f"{key}：{count} 組" for key, count in checks.items())
                                  if checks else "資料不足，無法判斷")
    flags.append(QualityFlag(
        "DEVIATION_CHECK_STATUS", "info",
        f"自動偏離檢查：{metrics['deviation_check']}。時間序列檢查假設殘差獨立；"
        "未發現旗標不代表沒有偏離，人工註記不屬於自動判定。",
    ))

    valid = [item for item in results if item["rate"] is not None]
    metrics["valid_rate_count"] = len(valid)
    metrics["biological_n"] = len({item["biological_repeat_id"] for item in valid if item["biological_repeat_id"]})
    if valid and metrics["biological_n"] < 2:
        issue("BIOLOGICAL_REPEATS_INSUFFICIENT", "獨立生物重複識別不足，無法評估生物重複性。")
    plottable = [item for item in valid if item["substrate_conc"] is not None]
    repeats: dict[tuple[float, str], list[dict[str, Any]]] = defaultdict(list)
    for item in plottable:
        repeats[(item["substrate_conc"], item["biological_repeat_id"])].append(item)
    for (concentration, bio), items in repeats.items():
        if len({item["technical_repeat_id"] for item in items}) != len(items):
            issue("DUPLICATE_REPEAT_ID", "同一生物重複與受質濃度的技術重測識別碼重複，無法合併擬合。",
                  field="technical_repeat_id")
        try:
            sd = (float(stdev(item["rate"] for item in items))
                  if len(items) >= 2 and len({item["technical_repeat_id"] for item in items}) == len(items) else None)
            if sd is not None and not math.isfinite(sd):
                raise ValueError("nonfinite SD")
        except (ValueError, OverflowError):
            sd = None
            issue("REPEAT_STAT_INVALID", "技術重測標準差無法計算。")
        metrics["repeatability"].append({"sample_id": ", ".join(sorted({item["sample_id"] for item in items})),
                                         "biological_repeat_id": bio, "substrate_conc": concentration,
                                         "technical_n": len(items), "technical_sd": sd})

    rate_traces = []
    if plottable:
        rate_traces.append({"type": "scatter", "mode": "markers", "name": "初速觀測",
                            "x": [item["substrate_conc"] for item in plottable],
                            "y": [item["rate"] for item in plottable],
                            "customdata": [{"row_indices": item["_indices"]} for item in plottable],
                            "text": [escape(item["sample_id"]) +
                                     ("：來源人工標記待核對（非自動判定）" if item["_manual"] else "")
                                     for item in plottable],
                            "hovertemplate": "受質濃度：%{x}<br>初速：%{y}<br>%{text}<extra></extra>",
                            "marker": {"size": 10, "line": {"width": 2,
                                       "color": ["#c62828" if item["_manual"] else "#177d86"
                                                 for item in plottable]}}})
    rate_figure = {"title": "初速－受質濃度", "traces": rate_traces,
                   "layout": {"title": "初速－受質濃度",
                              "xaxis": {"title": f"受質濃度（{metrics['substrate_unit'] or '單位未確認'}）"},
                              "yaxis": {"title": f"初速（{metrics['rate_unit'] or '單位未確認'}）"}}}
    fit_allowed = (status != "error" and supported and mode in ("時間序列", "已知初速")
                   and len(plottable) == len(valid) == len(results) and bool(valid)
                   and not any(flag.code == "DUPLICATE_REPEAT_ID" for flag in flags)
                   and not auto_deviations_found
                   and isinstance(metrics["substrate_unit"], str) and bool(metrics["substrate_unit"].strip()))
    if valid and any(item["rate"] < 0 for item in valid):
        issue("NEGATIVE_RATE", "存在負速率；未假設訊號方向或進行正速率模型擬合。")
        fit_allowed = False
    if fit_allowed and len({key[0] for key in repeats}) < 4:
        issue("INSUFFICIENT_LEVELS", "至少需要四個不同受質濃度才能進行教學模型檢查。",
              field="substrate_conc")
        fit_allowed = False
    if fit_allowed:
        try:
            xs = np.asarray([key[0] for key in repeats], dtype=float)
            ys = np.asarray([fmean(item["rate"] for item in items) for items in repeats.values()], dtype=float)
            if not np.all(np.isfinite(ys)) or np.max(ys) <= 0 or np.max(xs) <= 0:
                raise ValueError("invalid fitting values")
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", OptimizeWarning)
                params, covariance = curve_fit(_model, xs, ys, p0=[float(max(ys)), float(np.median(xs[xs > 0]))],
                                               bounds=(0, np.inf), maxfev=20000)
            if any(issubclass(warning.category, RuntimeWarning) for warning in caught):
                raise ValueError("numerical overflow")
            vmax, km = (float(value) for value in params)
            if not all(math.isfinite(value) and value > 0 for value in (vmax, km)):
                raise ValueError("invalid parameters")
            metrics.update(vmax=vmax, km=km, model_status="已擬合（教學估計）")
            notes = []
            if float(max(xs)) / km < 3:
                notes.append("最高受質濃度相對估計 Km 偏低，飽和趨勢支持不足")
                issue("SATURATION_UNCERTAIN", "最高受質濃度小於估計 Km 的三倍；飽和支持不足，參數可能不穩定。")
            if (caught or not np.all(np.isfinite(covariance)) or np.any(np.diag(covariance) < 0) or
                    any(math.sqrt(max(0.0, float(covariance[i, i]))) > params[i] for i in range(2))):
                notes.append("參數共變異或標準誤顯示估計不穩定")
                issue("PARAMETERS_UNSTABLE", "參數共變異無法可靠估計或標準誤大於估計值。")
            metrics["reliability"] = "；".join(notes) if notes else "未發現上述數值警訊；不代表已證實飽和或參數可靠。"
            curve_x = np.linspace(float(min(xs)), float(max(xs)), 100)
            curve_y = _model(curve_x, vmax, km)
            if not np.all(np.isfinite(curve_y)):
                raise ValueError("nonfinite curve")
            rate_traces.insert(0, {"type": "scatter", "mode": "lines", "name": "教學模型預測",
                                   "x": curve_x.tolist(), "y": curve_y.tolist(), "hoverinfo": "skip"})
            residual_y = [item["rate"] - float(_model(item["substrate_conc"], vmax, km)) for item in plottable]
            if not all(math.isfinite(value) for value in residual_y):
                raise ValueError("nonfinite residual")
            residual = {"title": "模型殘差", "traces": [{
                "type": "scatter", "mode": "markers", "name": "觀測初速－模型預測",
                "x": [item["substrate_conc"] for item in plottable], "y": residual_y,
                "customdata": [{"row_indices": item["_indices"]} for item in plottable],
            }], "layout": {"title": "初速殘差", "xaxis": rate_figure["layout"]["xaxis"],
                           "yaxis": {"title": f"殘差（{metrics['rate_unit']}）"}}}
            payload["figures"].append(residual)
        except (RuntimeError, ValueError, OverflowError, FloatingPointError, np.linalg.LinAlgError):
            metrics.update(vmax=None, km=None, model_status="擬合失敗", reliability="無法取得有效有限的模型參數。")
            rate_traces[:] = [trace for trace in rate_traces if trace["mode"] != "lines"]
            issue("MODEL_FAILED", "模型未收斂或無法取得有效有限參數，請核對資料。")
    elif results and not valid:
        issue("NO_VALID_RATES", "目前沒有可用的初速結果。")

    if mode == "時間序列":
        if rate_traces:
            payload["figures"].insert(0, rate_figure)
    elif rate_traces:
        payload["traces"] = rate_traces
        payload["layout"] = rate_figure["layout"]
    for item in results:
        item.pop("_indices", None)
        item.pop("_manual", None)
    calculated = f"共提供 {len(valid)} 筆可用初速。"
    if metrics["vmax"] is not None:
        calculated += " 已提供教學模型參數估計，請核對品質警告。"
    else:
        calculated += " 尚無可支持的模型參數。"
    return AnalysisSummary(
        metadata.run_id, EXP_ID, metadata.method_version, status, missing, flags, metrics, results, payload,
        ThreeSentences(calculated,
                       f"依據 {len(rows)} 筆輸入觀測及「{mode or '未確認'}」模式；技術重測不作獨立生物樣本。"
                       f"自動偏離檢查：{metrics['deviation_check']}；來源人工標記 {len(manual_indices)} 筆。",
                       "不得僅憑擬合或 R² 宣稱參數可靠、方法已驗證或可推論其他條件。"),
    )
