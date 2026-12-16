"""
跨組「四態可比較性檢查」通用引擎 (core/comparability/engine.py)
對應任務卡：TASKS.md -> 2-1

核心精神：「比較前查條件」
輸入兩筆（或多筆）RunMetadata，依據實驗卡帶宣告之 `comparability_keys`
（must_match / required_info / stratify_if_diff），嚴格判定四種狀態：
1. `incomparable`      （不適合比較）：跨實驗、跨方法（如 Bradford vs BCA）或必須一致之關鍵因子不符（如跨凝膠），強制阻擋合併擬合。
2. `insufficient_info` （資訊不足）  ：缺少必須條件欄位（如波長、標準品、凝膠編號），要求補填後再比較。
3. `stratified`        （需分層比較）：同方法但波長、標準品、試劑批次或儀器等分層因子不同，可並列觀察但禁止合併擬合。
4. `comparable`        （可直接比較）：關鍵方法與條件一致，允許並排疊圖與合併比較。

另提供去識別化比較摘要（移除 group_id、run_id、course_name 與操作者識別資訊），
供跨組分享與教學案例討論使用。
"""

from __future__ import annotations

import math
from typing import Any

from contracts.schemas import ComparabilityResult, ComparabilityState, RunMetadata

# 常見實驗條件欄位之中文顯示名稱對照表
FIELD_LABELS: dict[str, str] = {
    "exp_id": "實驗類型",
    "method_version": "方法版本",
    "assay_method": "分析方法",
    "wavelength_nm": "測定波長 (nm)",
    "standard_protein": "標準品種類",
    "reagent_batch": "試劑批次號",
    "reaction_time_min": "反應時間 (min)",
    "concentration_unit": "濃度單位",
    "gel_id": "凝膠編號",
    "gel_percent": "瓊脂糖膠體濃度 (%)",
    "calibration_mode": "校正模式",
    "distance_unit": "遷移距離單位",
    "assay_mode": "實驗模式",
    "temperature_c": "反應溫度 (°C)",
    "ph": "緩衝液 pH",
    "buffer_ph": "緩衝液 pH",
    "substrate_name": "受質種類",
    "enzyme_batch": "酵素批次",
    "normalization_mode": "正規化方式",
    "reference_gene": "參考基因",
    "calibrator_group": "校準對照組",
    "instrument_id": "儀器編號",
}

# 視為「缺漏／未填」的占位字串
_MISSING_TEXT_TOKENS = {
    "",
    "none",
    "null",
    "n/a",
    "na",
    "unknown",
    "未填",
    "未填寫",
    "未確認",
    "未知",
    "-",
}

# 需在去識別化摘要中剔除之敏感／識別用條件鍵名（小寫比對）
_SENSITIVE_CONDITION_KEYS = {
    "student_id",
    "student_name",
    "operator",
    "operator_name",
    "author",
    "member_id",
    "group_name",
    "email",
}

_STATE_PRIORITY: dict[ComparabilityState, int] = {
    "incomparable": 3,
    "insufficient_info": 2,
    "stratified": 1,
    "comparable": 0,
}


def _field_label(field: str) -> str:
    return FIELD_LABELS.get(field, field)


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and not math.isfinite(value):
        return True
    if isinstance(value, str) and value.strip().lower() in _MISSING_TEXT_TOKENS:
        return True
    return False


def _normalize_for_compare(value: Any) -> Any:
    """將條件值標準化以便精準比對（例如 595 == 595.0 == '595'、' BSA ' == 'bsa'）。"""
    if _is_missing(value):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 6)
    if isinstance(value, str):
        text = value.strip()
        try:
            num = float(text)
            if math.isfinite(num):
                return round(num, 6)
        except ValueError:
            pass
        return " ".join(text.lower().split())
    return value


def _get_condition_value(run: RunMetadata, key: str) -> Any:
    """支援從 conditions 或頂層屬性（如 method_version、exp_id）讀取比較鍵值。"""
    conds = run.conditions or {}
    if key in conds:
        return conds[key]
    if key == "method_version":
        return run.method_version
    if key == "exp_id":
        return run.exp_id
    if key == "assay_method" and run.method_version:
        return run.method_version
    return None


def _display_val(value: Any) -> Any:
    return "（未填）" if _is_missing(value) else value


def check_comparability(
    run_a: RunMetadata,
    run_b: RunMetadata,
    comparability_keys: dict[str, list[str]] | None = None,
) -> ComparabilityResult:
    """
    根據兩筆 RunMetadata 的實驗種類、方法版本與關鍵條件，嚴格回傳四態可比較性結果。

    判定優先順序：
    1. incomparable（不適合比較）：跨實驗、跨方法（如 Bradford vs BCA）或 must_match 不符。
    2. insufficient_info（資訊不足）：缺少 method_version、required_info 或 must_match 關鍵欄位。
    3. stratified（需分層比較）：同方法但 stratify_if_diff 條件不同。
    4. comparable（可直接比較）：全部關鍵條件一致，允許疊圖／合併比較。
    """
    keys = comparability_keys or {}
    must_match_keys = list(keys.get("must_match", []))
    required_info_keys = list(keys.get("required_info", []))
    stratify_keys = list(keys.get("stratify_if_diff", []))

    # 1. 檢查不適合比較（強制阻擋合併擬合）
    incomparable_diffs: list[dict[str, Any]] = []

    if _normalize_for_compare(run_a.exp_id) != _normalize_for_compare(run_b.exp_id):
        incomparable_diffs.append(
            {
                "field": "exp_id",
                "label": _field_label("exp_id"),
                "severity": "blocker",
                "run_a": _display_val(run_a.exp_id),
                "run_b": _display_val(run_b.exp_id),
                "reason": "不同實驗項目不可直接比較或合併擬合。",
            }
        )

    method_a = _normalize_for_compare(run_a.method_version)
    method_b = _normalize_for_compare(run_b.method_version)
    if method_a is not None and method_b is not None and method_a != method_b:
        incomparable_diffs.append(
            {
                "field": "method_version",
                "label": _field_label("method_version"),
                "severity": "blocker",
                "run_a": run_a.method_version,
                "run_b": run_b.method_version,
                "reason": f"方法版本不同（{run_a.method_version} vs {run_b.method_version}），強制阻擋合併擬合。",
            }
        )

    for key in must_match_keys:
        raw_a = _get_condition_value(run_a, key)
        raw_b = _get_condition_value(run_b, key)
        norm_a = _normalize_for_compare(raw_a)
        norm_b = _normalize_for_compare(raw_b)
        if norm_a is not None and norm_b is not None and norm_a != norm_b:
            incomparable_diffs.append(
                {
                    "field": key,
                    "label": _field_label(key),
                    "severity": "blocker",
                    "run_a": raw_a,
                    "run_b": raw_b,
                    "reason": f"必須一致之關鍵條件「{_field_label(key)}」不同（{raw_a} vs {raw_b}），強制阻擋合併擬合。",
                }
            )

    if incomparable_diffs:
        summary_parts = [d["reason"] for d in incomparable_diffs]
        return ComparabilityResult(
            state="incomparable",
            state_label="不適合比較",
            allow_merge_fit=False,
            reason_summary=" ".join(summary_parts),
            diff_fields=incomparable_diffs,
        )

    # 2. 檢查資訊不足（缺 method_version、required_info 或 must_match 欄位）
    missing_diffs: list[dict[str, Any]] = []
    seen_missing: set[str] = set()

    if method_a is None or method_b is None:
        seen_missing.add("method_version")
        missing_diffs.append(
            {
                "field": "method_version",
                "label": _field_label("method_version"),
                "severity": "missing",
                "run_a": _display_val(run_a.method_version),
                "run_b": _display_val(run_b.method_version),
                "reason": "缺少方法版本資訊，無法確認是否採用相同分析方法。",
            }
        )

    for req in [*required_info_keys, *must_match_keys]:
        if req in seen_missing:
            continue
        raw_a = _get_condition_value(run_a, req)
        raw_b = _get_condition_value(run_b, req)
        if _is_missing(raw_a) or _is_missing(raw_b):
            seen_missing.add(req)
            missing_diffs.append(
                {
                    "field": req,
                    "label": _field_label(req),
                    "severity": "missing",
                    "run_a": _display_val(raw_a),
                    "run_b": _display_val(raw_b),
                    "reason": f"缺少關鍵條件欄位「{_field_label(req)}」({req})。",
                }
            )

    if missing_diffs:
        missing_names = "、".join(f"{d['label']} ({d['field']})" for d in missing_diffs)
        return ComparabilityResult(
            state="insufficient_info",
            state_label="資訊不足",
            allow_merge_fit=False,
            reason_summary=f"缺少關鍵條件欄位：{missing_names}，請補填後再進行跨組比較。",
            diff_fields=missing_diffs,
        )

    # 3. 檢查需分層比較（同方法但波長、標準品、試劑批次等分層條件不同）
    stratify_diffs: list[dict[str, Any]] = []
    for key in stratify_keys:
        raw_a = _get_condition_value(run_a, key)
        raw_b = _get_condition_value(run_b, key)
        norm_a = _normalize_for_compare(raw_a)
        norm_b = _normalize_for_compare(raw_b)
        if norm_a != norm_b:
            stratify_diffs.append(
                {
                    "field": key,
                    "label": _field_label(key),
                    "severity": "stratify",
                    "run_a": _display_val(raw_a),
                    "run_b": _display_val(raw_b),
                    "reason": f"分層條件「{_field_label(key)}」不同（{_display_val(raw_a)} vs {_display_val(raw_b)}）。",
                }
            )

    if stratify_diffs:
        diff_labels = "、".join(d["label"] for d in stratify_diffs)
        return ComparabilityResult(
            state="stratified",
            state_label="需分層比較",
            allow_merge_fit=False,
            reason_summary=(
                f"同方法但「{diff_labels}」條件不同，應分層並列呈現，"
                "不可直接合併成同一條校正曲線或擬合模型。"
            ),
            diff_fields=stratify_diffs,
        )

    # 4. 可直接比較
    return ComparabilityResult(
        state="comparable",
        state_label="可直接比較",
        allow_merge_fit=True,
        reason_summary="實驗方法、必須一致條件與分層條件皆核對一致，允許並排疊圖與合併比較。",
        diff_fields=[],
    )


def deidentify_run_metadata(run: RunMetadata, alias: str = "匿名版本") -> dict[str, Any]:
    """
    產生去識別化之單次實驗摘要：
    移除 run_id、group_id、course_name、operation_events 與任何操作者個資欄位，
    僅保留科學比對所需的實驗條件。
    """
    safe_conditions: dict[str, Any] = {}
    for key, val in (run.conditions or {}).items():
        if key.strip().lower() in _SENSITIVE_CONDITION_KEYS:
            continue
        safe_conditions[key] = _display_val(val)

    return {
        "alias": alias,
        "exp_id": run.exp_id,
        "method_version": _display_val(run.method_version),
        "is_synthetic_demo": bool(run.is_synthetic_demo),
        "conditions": safe_conditions,
    }


def build_deidentified_comparison_summary(
    run_a: RunMetadata,
    run_b: RunMetadata,
    comparability_keys: dict[str, list[str]] | None = None,
    *,
    alias_a: str = "匿名版本 A",
    alias_b: str = "匿名版本 B",
) -> dict[str, Any]:
    """
    產出跨組去識別化比較摘要（不含組別編號、學號、姓名或原始 run_id），
    供跨組教學討論、報表匯出與 AI 小助手安全引用。
    """
    result = check_comparability(run_a, run_b, comparability_keys)

    recommendations: dict[ComparabilityState, str] = {
        "comparable": "可安全進行並排疊圖或合併擬合比較，仍建議核對重複數 n 與異常點旗標。",
        "stratified": "請以分層（不同顏色／子圖）並列觀察趨勢，禁止合併成單一標準曲線。",
        "insufficient_info": "請先回填缺失的關鍵實驗條件欄位，未補齊前不可進行跨組推論。",
        "incomparable": "系統已阻擋合併擬合；請於各自方法內獨立換算濃度或重新以同方法實測。",
    }

    diff_summary = [
        f"{d['label']}：{alias_a} 為 {d['run_a']}，{alias_b} 為 {d['run_b']}"
        for d in result.diff_fields
    ]

    return {
        "is_deidentified": True,
        "state": result.state,
        "state_label": result.state_label,
        "allow_merge_fit": result.allow_merge_fit,
        "reason_summary": result.reason_summary,
        "recommendation": recommendations[result.state],
        "run_a_profile": deidentify_run_metadata(run_a, alias=alias_a),
        "run_b_profile": deidentify_run_metadata(run_b, alias=alias_b),
        "diff_fields": result.diff_fields,
        "diff_summary": diff_summary,
    }


def check_batch_comparability(
    runs: list[RunMetadata],
    comparability_keys: dict[str, list[str]] | None = None,
    *,
    deidentify: bool = True,
) -> dict[str, Any]:
    """
    對多筆（≥ 2 筆）RunMetadata 進行兩兩配對檢查，回傳整體最嚴格之可比狀態與配對清單。
    """
    if len(runs) < 2:
        raise ValueError("批次可比較性檢查至少需要 2 筆實驗版本。")

    pairs: list[dict[str, Any]] = []
    worst_state: ComparabilityState = "comparable"

    for i in range(len(runs)):
        for j in range(i + 1, len(runs)):
            label_a = f"匿名版本 {i + 1}" if deidentify else runs[i].run_id
            label_b = f"匿名版本 {j + 1}" if deidentify else runs[j].run_id
            if deidentify:
                pair_entry = build_deidentified_comparison_summary(
                    runs[i],
                    runs[j],
                    comparability_keys,
                    alias_a=label_a,
                    alias_b=label_b,
                )
            else:
                res = check_comparability(runs[i], runs[j], comparability_keys)
                pair_entry = {
                    "is_deidentified": False,
                    "run_a_id": label_a,
                    "run_b_id": label_b,
                    **res.to_dict(),
                }
            pairs.append(pair_entry)
            pair_state: ComparabilityState = pair_entry["state"]
            if _STATE_PRIORITY[pair_state] > _STATE_PRIORITY[worst_state]:
                worst_state = pair_state

    state_labels: dict[ComparabilityState, str] = {
        "comparable": "可直接比較",
        "stratified": "需分層比較",
        "insufficient_info": "資訊不足",
        "incomparable": "不適合比較",
    }

    return {
        "run_count": len(runs),
        "pair_count": len(pairs),
        "is_deidentified": deidentify,
        "overall_state": worst_state,
        "overall_state_label": state_labels[worst_state],
        "allow_merge_fit": worst_state == "comparable",
        "pairs": pairs,
    }
