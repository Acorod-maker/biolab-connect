"""Bradford 教學線性校正：保留原始觀測，不以偏離檢查篩選資料。"""

from __future__ import annotations

import math
from collections import defaultdict
from copy import deepcopy
from numbers import Real
from statistics import fmean, stdev
from typing import Any, Literal

from scipy.stats import linregress, t

from contracts.schemas import AnalysisSummary, ObservationRow, QualityFlag, RunMetadata, ThreeSentences

from .display import DISPLAY_SPEC


def _number(value: Any) -> bool:
    if not isinstance(value, Real) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _result_number(value: float) -> float:
    return float(f"{value:.12g}")


def _outliers(xs: list[float], residuals: list[float], signal_scale: float) -> set[int] | None:
    """Bonferroni 校正的雙尾外部學生化殘差；樣本不足時不作判定。"""
    n = len(xs)
    if n < 4:
        return None
    mean_x = fmean(xs)
    sxx = math.fsum((x - mean_x) ** 2 for x in xs)
    sse = math.fsum(value * value for value in residuals)
    if not math.isfinite(sxx) or not math.isfinite(sse) or not sxx:
        return None
    leverages = [1 / n + (x - mean_x) ** 2 / sxx for x in xs]
    if any(1 - leverage <= 1e-12 for leverage in leverages):
        return None
    scale = max((abs(value) for value in residuals), default=0.0)
    tolerance = 64 * math.ulp(signal_scale)
    if scale <= tolerance:
        return set()
    critical = float(t.isf(0.05 / (2 * n), n - 3))
    found = set()
    for i, (leverage, residual) in enumerate(zip(leverages, residuals)):
        deleted_sse = max(0.0, sse - residual * residual / (1 - leverage))
        if deleted_sse <= sse * 1e-12:
            if abs(residual) > tolerance:
                found.add(i)
        else:
            score = abs(residual) / math.sqrt(deleted_sse / (n - 3) * (1 - leverage))
            if score > critical:
                found.add(i)
    return found


def _plots(
    standards: list[tuple[int, ObservationRow]],
    unknowns: list[tuple[int, ObservationRow]],
    blank_mean: float,
    slope: float,
    intercept: float,
    residuals: list[float],
    outliers: set[int],
    sample_values: dict[int, float],
    unit: str,
) -> dict[str, Any]:
    traces: list[dict[str, Any]] = []
    residual_traces: list[dict[str, Any]] = []
    for marked in (False, True):
        selected = [(position, index, row) for position, (index, row) in enumerate(standards)
                    if (position in outliers) == marked]
        if not selected:
            continue
        label = "偏離點（保留）" if marked else "標準觀測"
        marker = {"size": 11, "symbol": "circle-open" if marked else "circle",
                  "color": "#c62828" if marked else "#176b77",
                  "line": {"color": "#c62828" if marked else "#176b77", "width": 3 if marked else 1}}
        common = {
            "x": [float(row.known_conc) for _, _, row in selected],
            "mode": "markers", "name": label, "marker": marker,
            "text": [row.sample_id for _, _, row in selected],
            "customdata": [{"row_indices": [index]} for _, index, _ in selected],
        }
        traces.append({**common, "y": [float(row.value) for _, _, row in selected],
                       "hovertemplate": "%{text}<br>濃度：%{x}<br>原始訊號：%{y}<extra></extra>"})
        residual_traces.append({**common, "y": [residuals[position] for position, _, _ in selected],
                                "hovertemplate": "%{text}<br>濃度：%{x}<br>殘差：%{y}<extra></extra>"})
    xs = [float(row.known_conc) for _, row in standards]
    endpoints = [min(xs), max(xs)]
    traces.insert(0, {"x": endpoints, "y": [slope * x + intercept + blank_mean for x in endpoints],
                      "mode": "lines", "name": "全部標準點線性擬合", "hoverinfo": "skip"})
    eligible = [(index, row) for index, row in unknowns if index in sample_values]
    if eligible:
        traces.append({
            "x": [sample_values[index] for index, _ in eligible],
            "y": [float(row.value) for _, row in eligible],
            "mode": "markers", "name": "未知樣本", "marker": {"size": 11, "symbol": "diamond"},
            "text": [row.sample_id for _, row in eligible],
            "customdata": [{"row_indices": [index]} for index, _ in eligible],
            "hovertemplate": "%{text}<br>估計濃度：%{x}<br>原始訊號：%{y}<extra></extra>",
        })
    label = unit if unit else "單位未確認"
    axis = {"title": f"標準或樣本濃度（{label}）"}
    return {
        "traces": traces,
        "layout": {
            "title": "Bradford 標準曲線（全部標準點）",
            "xaxis": {**axis, "automargin": True},
            "yaxis": {"title": f"原始量測訊號（{standards[0][1].unit}）", "automargin": True},
            "margin": {"l": 82, "r": 24, "t": 50, "b": 56},
        },
        "figures": [{
            "title": "殘差圖",
            "traces": residual_traces,
            "layout": {
                "title": "標準點殘差（觀測值－擬合值）",
                "xaxis": {**axis, "automargin": True},
                "yaxis": {"title": f"殘差（{standards[0][1].unit}）", "automargin": True},
                "margin": {"l": 92, "r": 24, "t": 50, "b": 56},
                "shapes": [{"type": "line", "x0": endpoints[0], "x1": endpoints[1],
                            "y0": 0, "y1": 0, "line": {"dash": "dash", "color": "#555"}}],
            },
        }],
    }


def analyze_bradford(rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
    flags: list[QualityFlag] = []
    missing: list[str] = []
    status: Literal["ok", "needs_info", "error"] = "ok"

    def issue(code: str, message: str, *, severity: Literal["info", "warning", "blocker"] = "warning",
              field: str | None = None, sample_id: str | None = None,
              blocking: bool = True) -> None:
        nonlocal status
        flags.append(QualityFlag(code, severity, message, sample_id))
        if field and field not in missing:
            missing.append(field)
        if severity == "blocker":
            status = "error"
        elif blocking and status == "ok":
            status = "needs_info"

    indexed = list(enumerate(rows))
    blanks = [(i, row) for i, row in indexed if row.sample_role == "blank"]
    standards = [(i, row) for i, row in indexed if row.sample_role == "standard"]
    unknowns = [(i, row) for i, row in indexed if row.sample_role == "unknown"]
    results = [{"sample_id": row.sample_id, "raw_od": float(row.value) if _number(row.value) else None,
                "net_od": None, "sample_conc_mg_ml": None,
                "dilution_factor": float(row.dilution_factor) if _number(row.dilution_factor) else None,
                "biological_repeat_id": row.biological_repeat_id,
                "technical_repeat_id": row.technical_repeat_id, "well_pos": row.well_pos,
                "stock_conc_mg_ml": None}
               for _, row in unknowns]
    method = metadata.method_version
    method_name = "BCA" if method in {"BCA", "BCA (規格預留)"} else method
    supported = method_name == "Bradford"
    metrics: dict[str, Any] = {
        "standard_count": len(standards),
        "blank_count": len(blanks),
        "display_spec": deepcopy(DISPLAY_SPEC),
        "analysis_provenance": {
            "schema_version": 1,
            "module": "exp01_bradford",
            "analysis_version": "1.0.0",
            "method_version": method,
            "method_support": "supported" if supported else "unsupported",
            "is_preview": False if supported else None,
            "scope": "educational" if supported else "not_applicable",
            "limitations": (
                "Bradford 教學分析程式僅適用於目前資料支持的分析範圍，不代表該方法已完成全面驗證；"
                "本次能否估算請查看分析狀態及品質旗標。"
                if supported else
                "BCA 尚無經驗證的模型與案例，不套用 Bradford 模型。"
                if method_name == "BCA" else "此方法沒有可用的分析模型，請核對方法版本。"
            ),
        },
    }
    payload: dict[str, Any] = {"traces": [], "layout": {}, "figures": []}

    def finish(calculated: str, evidence: str) -> AnalysisSummary:
        sample_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        unidentified = 0
        for result in results:
            if result["sample_id"] and result["biological_repeat_id"]:
                sample_groups[(result["sample_id"], result["biological_repeat_id"])].append(result)
            else:
                unidentified += 1
        sample_count = len(sample_groups)
        sample_available = sum(all(row["sample_conc_mg_ml"] is not None for row in group)
                               for group in sample_groups.values())
        stock_available = sum(all(row["stock_conc_mg_ml"] is not None for row in group)
                              for group in sample_groups.values())
        calculated += (
            f" 共 {sample_count} 個樣本識別組（樣本編號與生物重複 ID，非獨立樣本數），"
            f"{sample_available} 組所有觀測可提供樣本濃度，{stock_available} 組可提供原液濃度，"
            f"{sample_count - stock_available} 組仍待補充或核對；完整資料請查看結果表。"
        )
        if unidentified:
            calculated += f" 另有 {unidentified} 筆未知觀測缺少完整識別，未計入組數。"
        if status != "ok" and stock_available == sample_count and sample_count:
            calculated += " 其他分析條件或品質限制仍需核對。"
        return AnalysisSummary(
            run_id=metadata.run_id, exp_id="exp01_bradford", method_version=metadata.method_version,
            status=status, missing_fields=missing, quality_flags=flags, metrics=metrics,
            result_table=results, plotly_payload=payload,
            three_sentences=ThreeSentences(
                what_calculated=calculated, based_on_what=evidence,
                what_cannot_claim=(
                    "線性模型與偏離檢查僅供教學核對；不能據此宣稱方法已驗證、精確度或統計顯著。"
                    if "model" in metrics else
                    "目前沒有可用模型，不能宣稱濃度結果、方法已驗證、精確度或統計顯著。"
                ),
            ),
        )

    assay = metadata.conditions.get("assay_method")
    if assay and assay != method_name:
        issue("METHOD_MISMATCH", "方法版本與定量方法不一致，請核對紀錄。", severity="blocker",
              field="assay_method")
    if method_name != "Bradford":
        issue("METHOD_UNSUPPORTED", "BCA 尚無經驗證的模型與案例，不套用 Bradford 模型。"
              if method_name == "BCA" else "此方法版本不支援，請核對方法。",
              severity="blocker", field="method_version")
    if metadata.exp_id != "exp01_bradford":
        issue("EXPERIMENT_MISMATCH", "資料不屬於此實驗。", severity="blocker", field="exp_id")
    if not rows:
        issue("NO_OBSERVATIONS", "沒有觀測資料，請先匯入。", field="observations")
    if len({row.run_id for _, row in indexed}) > 1 or len({row.group_id for _, row in indexed}) > 1:
        issue("MIXED_RUNS", "觀測資料混合多個版本或組別，不能建立共同模型。", severity="blocker")
    if not metadata.group_id:
        issue("MISSING_GROUP", "實驗紀錄缺少組別識別碼。", severity="blocker", field="group_id")
    if any(row.group_id != metadata.group_id for _, row in indexed):
        issue("GROUP_MISMATCH", "觀測資料組別與實驗紀錄不一致。", severity="blocker", field="group_id")
    concentration_units: set[str] = set()
    for _, row in indexed:
        if not row.sample_id:
            issue("MISSING_SAMPLE_ID", "觀測資料缺少樣本識別碼。", severity="blocker", field="sample_id")
        if row.sample_role not in {"blank", "standard", "unknown"}:
            issue("UNSUPPORTED_ROLE", f"樣本 {row.sample_id} 的角色不在本模組支援範圍。",
                  severity="blocker", sample_id=row.sample_id)
        if not _number(row.value):
            issue("INVALID_VALUE", f"樣本 {row.sample_id} 的訊號不是有效有限數值。",
                  severity="blocker", field="value", sample_id=row.sample_id)
        if not row.biological_repeat_id:
            issue("MISSING_REPEAT_ID", f"樣本 {row.sample_id} 缺少生物重複識別碼。",
                  field="biological_repeat_id", sample_id=row.sample_id)
        if not row.technical_repeat_id:
            issue("MISSING_REPEAT_ID", f"樣本 {row.sample_id} 缺少技術重複識別碼。",
                  field="technical_repeat_id", sample_id=row.sample_id)
        if not isinstance(row.unit, str) or not row.unit.strip():
            issue("MISSING_UNIT", f"樣本 {row.sample_id} 缺少訊號單位。", field="unit",
                  sample_id=row.sample_id)
        if row.sample_role == "standard" and (not _number(row.known_conc) or row.known_conc < 0):
            issue("INVALID_STANDARD", f"標準樣本 {row.sample_id} 缺少有效非負已知濃度。",
                  field="known_conc", sample_id=row.sample_id)
        if row.sample_role == "unknown":
            if row.dilution_factor is None:
                issue("MISSING_DILUTION", f"樣本 {row.sample_id} 未填稀釋倍數，無法確認原液濃度。",
                      field="dilution_factor", sample_id=row.sample_id)
            elif not _number(row.dilution_factor) or row.dilution_factor <= 0:
                issue("INVALID_DILUTION", f"樣本 {row.sample_id} 的稀釋倍數須為有效正數。",
                      severity="blocker", field="dilution_factor", sample_id=row.sample_id)
        row_method = row.extra.get("assay_method") or row.extra.get("method_version")
        if row_method and row_method not in {method, method_name}:
            issue("MIXED_METHODS", f"樣本 {row.sample_id} 的方法與目前方法不一致。",
                  severity="blocker", field="assay_method", sample_id=row.sample_id)
        row_concentration_unit = row.extra.get("concentration_unit")
        if row_concentration_unit not in (None, ""):
            if not isinstance(row_concentration_unit, str):
                issue("INCONSISTENT_CONCENTRATION_UNIT", "觀測資料含無效濃度單位。",
                      severity="blocker", field="concentration_unit", sample_id=row.sample_id)
            else:
                concentration_units.add(row_concentration_unit.strip())
    units = {row.unit for _, row in indexed if isinstance(row.unit, str) and row.unit}
    if len(units) > 1:
        issue("INCONSISTENT_UNIT", "觀測資料的訊號單位不一致，不能直接建立共同模型。",
              severity="blocker", field="unit")
    if not blanks:
        issue("MISSING_BLANK", "缺少空白觀測，不能假設空白為零。", field="blank")
    if not standards:
        issue("MISSING_STANDARDS", "缺少標準觀測，無法建立校正模型。", field="known_conc")
    if not unknowns:
        issue("MISSING_UNKNOWN", "沒有未知樣本，不能回報樣本濃度。", field="unknown")
    for field, label in (("wavelength_nm", "量測波長"), ("standard_protein", "標準蛋白")):
        if metadata.conditions.get(field) in (None, ""):
            issue("MISSING_CONDITION", f"尚未確認{label}，請核對實驗紀錄。", field=field)
    wavelength = metadata.conditions.get("wavelength_nm")
    if wavelength not in (None, "") and (not _number(wavelength) or wavelength <= 0):
        issue("INVALID_CONDITION", "量測波長須為有效正數。", severity="blocker", field="wavelength_nm")
    reaction_time = metadata.conditions.get("reaction_time_min")
    if reaction_time not in (None, "") and (not _number(reaction_time) or reaction_time < 0):
        issue("INVALID_CONDITION", "反應時間須為有效非負數。", severity="blocker", field="reaction_time_min")
    concentration_unit = metadata.conditions.get("concentration_unit")
    if len(concentration_units) > 1 or (
        concentration_units and concentration_unit
        and (not isinstance(concentration_unit, str) or concentration_units != {concentration_unit})
    ):
        issue("INCONSISTENT_CONCENTRATION_UNIT", "觀測資料的濃度單位與目前條件不一致。",
              severity="blocker", field="concentration_unit")
    if concentration_unit != "mg/mL":
        issue("MISSING_CONCENTRATION_UNIT" if not concentration_unit else "UNSUPPORTED_CONCENTRATION_UNIT",
              "請確認標準濃度單位為 mg/mL；未確認前不推算樣本濃度。", field="concentration_unit")

    groups: dict[tuple[str, str], list[tuple[str, float]]] = defaultdict(list)
    bios: dict[str, set[str]] = defaultdict(set)
    for _, row in unknowns:
        if _number(row.value):
            groups[(row.sample_id, row.biological_repeat_id)].append((row.technical_repeat_id, float(row.value)))
            if row.biological_repeat_id:
                bios[row.sample_id].add(row.biological_repeat_id)
    repeat_info = []
    for (sample, bio_id), measurements in groups.items():
        ids = [tech_id for tech_id, _ in measurements]
        unique_ids = {tech_id for tech_id in ids if tech_id}
        valid_repeats = bool(bio_id) and len(unique_ids) == len(ids)
        if len(unique_ids) < len(ids) and all(ids):
            issue("DUPLICATE_REPEAT_ID", f"樣本 {sample} 的技術重複識別碼重複，請核對。",
                  sample_id=sample)
        values = [value for _, value in measurements]
        try:
            sd = float(stdev(values)) if valid_repeats and len(values) >= 2 else None
        except (OverflowError, ValueError):
            sd = None
            issue("REPEAT_STAT_INVALID", f"樣本 {sample} 的技術重複統計無法計算。", sample_id=sample)
        if sd is not None and not math.isfinite(sd):
            sd = None
            issue("REPEAT_STAT_INVALID", f"樣本 {sample} 的技術重複統計無法計算。", sample_id=sample)
        repeat_info.append({"sample_id": sample, "biological_repeat_id": bio_id,
                            "technical_observations": len(values), "unique_technical_ids": len(unique_ids),
                            "raw_signal_sd": sd,
                            "biological_n": len(bios[sample])})
    metrics["repeatability"] = repeat_info
    if groups and (any(len(values) < 2 for values in groups.values())
                   or any(len(ids) < 2 for ids in bios.values())):
        issue("REPEAT_INFO_INSUFFICIENT", "技術重測或獨立生物重複不足，無法完整評估重複性。",
              blocking=False)

    if status == "error" or not blanks or not standards or any(
        not _number(row.known_conc) or row.known_conc < 0 for _, row in standards
    ) or any(not isinstance(row.unit, str) or not row.unit.strip() for _, row in indexed):
        evidence = ("BCA 尚無經驗證的模型與案例，未套用 Bradford 模型；請核對品質旗標。"
                    if method_name == "BCA" else "請核對上列資料、方法與品質旗標。")
        return finish("尚無可支持的濃度估算。", evidence)

    xs = [float(row.known_conc) for _, row in standards]
    if len(set(xs)) < 3:
        issue("INSUFFICIENT_STANDARDS", "至少需要三個不同標準濃度才能檢查線性模型。",
              field="known_conc")
        return finish("尚無可支持的濃度估算。", "標準濃度層級不足，不能建立可檢查的線性模型。")

    try:
        blank_mean = float(fmean(float(row.value) for _, row in blanks))
        ys = [float(row.value) - blank_mean for _, row in standards]
        if not math.isfinite(blank_mean) or not all(math.isfinite(y) for y in ys):
            raise ValueError("nonfinite signal")
        fit = linregress(xs, ys)
        slope, intercept, rvalue = float(fit.slope), float(fit.intercept), float(fit.rvalue)
        residuals = [y - (slope * x + intercept) for x, y in zip(xs, ys)]
        if not all(math.isfinite(v) for v in [slope, intercept, rvalue, *residuals]):
            raise ValueError("nonfinite fit")
        standard_bios = [row.biological_repeat_id for _, row in standards]
        independent = all(standard_bios) and len(set(standard_bios)) == len(standard_bios)
        marked = _outliers(xs, residuals, max(abs(value) for value in ys)) if independent else None
    except (ValueError, OverflowError, ZeroDivisionError, FloatingPointError):
        issue("MODEL_INVALID", "標準資料無法產生有效有限的線性模型。", severity="blocker")
        return finish("尚無可支持的濃度估算。", "模型計算失敗，請核對標準與空白資料。")

    metrics.update({"blank_mean": blank_mean, "slope": slope, "intercept": intercept,
                    "r_squared": rvalue * rvalue, "standard_range": [min(xs), max(xs)],
                    "concentration_unit": concentration_unit if isinstance(concentration_unit, str) else None,
                    "model": "全部標準觀測之線性最小平方法（教學用途，未證明方法已驗證）",
                    "outlier_check": {"method": "外部學生化殘差，雙尾 Bonferroni 校正 α=0.05",
                                      "performed": marked is not None,
                                      "limitations": "須核對獨立性及誤差假設；僅為待確認提示"},
                    "residuals": [{"row_index": index, "sample_id": row.sample_id, "residual": residual}
                                  for (index, row), residual in zip(standards, residuals)]})
    outlier_check_performed = marked is not None
    if marked is None:
        issue("OUTLIER_CHECK_INSUFFICIENT", "標準資料不足、獨立性未確認或槓桿值不適合殘差偏離檢查。")
        marked = set()
    for position in sorted(marked):
        index, row = standards[position]
        issue("OUTLIER_RETAINED", f"標準樣本 {row.sample_id}（原始列 {index + 1}）偏離線性趨勢；已保留，請核對。",
              sample_id=row.sample_id)
    if slope <= 0:
        issue("MODEL_INVALID", "線性模型斜率不為正，不能據此推算濃度。", severity="blocker")

    allowed = status != "error" and not marked and concentration_unit == "mg/mL"
    sample_values: dict[int, float] = {}
    for (index, row), result in zip(unknowns, results):
        net = float(row.value) - blank_mean
        if not math.isfinite(net):
            issue("INVALID_VALUE", f"樣本 {row.sample_id} 的扣空白結果無法表示。",
                  severity="blocker", sample_id=row.sample_id)
            continue
        result["net_od"] = net
        if not allowed:
            continue
        estimate = (net - intercept) / slope
        if not math.isfinite(estimate):
            issue("MODEL_INVALID", f"樣本 {row.sample_id} 的估算值無法表示。", severity="blocker",
                  sample_id=row.sample_id)
            continue
        tolerance = 64 * max(math.ulp(min(xs)), math.ulp(max(xs)))
        if estimate < min(xs) - tolerance or estimate > max(xs) + tolerance:
            issue("OUT_OF_RANGE", f"樣本 {row.sample_id} 超出標準濃度範圍，不進行外插。",
                  sample_id=row.sample_id)
            continue
        estimate = min(max(estimate, min(xs)), max(xs))
        sample_values[index] = estimate
        result["sample_conc_mg_ml"] = _result_number(estimate)
        if row.dilution_factor is not None:
            stock = estimate * float(row.dilution_factor)
            if not math.isfinite(stock):
                issue("INVALID_VALUE", f"樣本 {row.sample_id} 的原液濃度無法表示。",
                      severity="blocker", sample_id=row.sample_id)
            else:
                result["stock_conc_mg_ml"] = _result_number(stock)

    if status == "error":
        sample_values.clear()
        for result in results:
            result["sample_conc_mg_ml"] = None
            result["stock_conc_mg_ml"] = None
    if not all(math.isfinite(slope * x + intercept + blank_mean) for x in (min(xs), max(xs))):
        issue("MODEL_INVALID", "標準曲線的繪圖數值無法表示。", severity="blocker")
        for result in results:
            result["sample_conc_mg_ml"] = None
            result["stock_conc_mg_ml"] = None
        return finish("模型數值無法完整表示。", "請核對量測單位與數值範圍。")
    payload.update(_plots(standards, unknowns, blank_mean, slope, intercept, residuals,
                          marked, sample_values, concentration_unit if isinstance(concentration_unit, str) else ""))
    stocks = [row for row in results if row["stock_conc_mg_ml"] is not None]
    concentrations = [row for row in results if row["sample_conc_mg_ml"] is not None]
    if stocks and len(results) == 1:
        value = stocks[0]["stock_conc_mg_ml"]
        display = f"{value:.2f}" if value == round(value, 2) else f"{value:.6g}"
        calculated = f"樣本 {stocks[0]['sample_id']} 的原液估算濃度 {display} mg/mL。"
    elif stocks:
        calculated = "已提供部分或全部原液濃度。"
    elif concentrations:
        calculated = "已提供可估算的樣本濃度；缺少有效稀釋紀錄時不推算原液濃度。"
    else:
        calculated = "目前無可支持的樣本或原液濃度估算。"
    evidence = f"依據 {len(blanks)} 筆空白、{len(standards)} 筆標準觀測及全部標準點的線性模型。"
    if marked:
        evidence += " 偵測到偏離點，所有點均保留並暫停濃度推算。"
    elif not outlier_check_performed:
        evidence += " 偏離點檢查未能執行，無法判定是否存在偏離點。"
    else:
        evidence += " 偏離點檢查已執行且未發現旗標，不代表不存在偏離。"
    return finish(calculated, evidence)
