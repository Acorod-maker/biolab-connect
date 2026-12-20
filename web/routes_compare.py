"""跨組四態可比較性檢查網頁介面 (/compare)。"""

from __future__ import annotations

from typing import Any

from flask import Blueprint, render_template, request

from core.comparability.engine import (
    FIELD_LABELS,
    _normalize_for_compare,
    build_deidentified_comparison_summary,
    check_comparability,
)
from experiments.registry import get_experiment, list_all_experiments
from web.db import get_run, list_recent_runs

bp_compare = Blueprint("compare", __name__)

_STATE_META: dict[str, dict[str, str]] = {
    "comparable": {
        "tone": "ok",
        "badge": "可直接比較",
        "headline": "關鍵方法與實驗條件一致，允許並排疊圖與合併比較",
        "merge_label": "允許合併擬合",
    },
    "stratified": {
        "tone": "warn",
        "badge": "需分層比較",
        "headline": "同分析方法但分層條件不同，可並列觀察，禁止合併成單一校正曲線",
        "merge_label": "禁止合併擬合（須分層呈現）",
    },
    "insufficient_info": {
        "tone": "info",
        "badge": "資訊不足",
        "headline": "缺少必須核對之關鍵條件欄位，補齊前不可跨組推論",
        "merge_label": "暫緩合併（需補填條件）",
    },
    "incomparable": {
        "tone": "danger",
        "badge": "不適合比較（強制阻擋）",
        "headline": "跨實驗、跨方法或必須一致之關鍵條件不符，系統已強制阻擋合併擬合",
        "merge_label": "強制阻擋合併擬合",
    },
}

_DEMO_PRESETS: list[dict[str, str]] = [
    {
        "id": "comparable",
        "label": "示範 1：同方法同條件（可直接比較）",
        "run_a": "DEMO-BRAD-01",
        "run_b": "DEMO-BRAD-OUTLIER",
        "desc": "兩組皆使用 Bradford 595 nm、BSA 標準品與同批試劑，判定為「可直接比較」。",
    },
    {
        "id": "stratified",
        "label": "示範 2：Bradford BSA vs IgG（需分層）",
        "run_a": "DEMO-GROUP-A",
        "run_b": "DEMO-GROUP-B",
        "desc": "同為 Bradford 但標準品種類不同（BSA vs IgG），允許並列觀察但禁止合併曲線。",
    },
    {
        "id": "incomparable",
        "label": "示範 3：Bradford vs BCA（強制阻擋）",
        "run_a": "DEMO-GROUP-A",
        "run_b": "DEMO-GROUP-C",
        "desc": "不同蛋白質定量原理（Bradford vs BCA），強制阻擋跨方法合併擬合。",
    },
]


def _exp_title_map() -> dict[str, str]:
    return {p.exp_id: f"{p.card_number:02d} {p.title}" for p in list_all_experiments()}


def _build_condition_rows(
    cond_a: dict[str, Any],
    cond_b: dict[str, Any],
    diff_fields: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    diff_by_field = {d["field"]: d for d in diff_fields}
    keys: list[str] = []
    for key in list(cond_a.keys()) + list(cond_b.keys()) + list(diff_by_field.keys()):
        if key in {"demo_label", "exp_id", "method_version"}:
            continue
        if key not in keys:
            keys.append(key)

    rows: list[dict[str, Any]] = []
    for key in keys:
        val_a = cond_a.get(key)
        val_b = cond_b.get(key)
        diff_info = diff_by_field.get(key)
        if diff_info:
            severity = diff_info["severity"]
            reason = diff_info["reason"]
        elif _normalize_for_compare(val_a) != _normalize_for_compare(val_b):
            severity = "other_diff"
            reason = "條件數值不同（非主要阻擋項或於阻擋後未展開分層）"
        else:
            severity = "match"
            reason = "條件一致"
        rows.append(
            {
                "field": key,
                "label": FIELD_LABELS.get(key, key),
                "val_a": "（未填）" if val_a in (None, "") else val_a,
                "val_b": "（未填）" if val_b in (None, "") else val_b,
                "severity": severity,
                "reason": reason,
            }
        )
    return rows


@bp_compare.route("/compare", methods=["GET", "POST"])
def compare_view():
    """跨組四態可比較性檢查頁面。"""
    exp_titles = _exp_title_map()
    recent_runs = list_recent_runs(limit=100)
    run_ids_available = {r["run_id"] for r in recent_runs}

    # 預選參數來源：POST 表單或 GET query string
    src = request.form if request.method == "POST" else request.args
    run_a_id = src.get("run_a", "").strip()
    run_b_id = src.get("run_b", "").strip()
    if request.method == "POST":
        deidentify = src.get("deidentify") == "yes"
    else:
        deidentify = src.get("deidentify", "yes").strip().lower() not in {"0", "false", "no"}

    available_presets = [
        preset
        for preset in _DEMO_PRESETS
        if preset["run_a"] in run_ids_available and preset["run_b"] in run_ids_available
    ]

    comparison: dict[str, Any] | None = None
    condition_rows: list[dict[str, Any]] = []
    error_message: str | None = None
    meta_a = None
    meta_b = None

    if run_a_id and run_b_id:
        if run_a_id == run_b_id:
            error_message = "請選擇兩個不同的實驗版本進行跨組比較。"
        else:
            stored_a = get_run(run_a_id)
            stored_b = get_run(run_b_id)
            if stored_a is None or stored_b is None:
                missing = [rid for rid, obj in ((run_a_id, stored_a), (run_b_id, stored_b)) if obj is None]
                error_message = f"找不到指定的實驗版本：{', '.join(missing)}。"
            else:
                meta_a = stored_a.metadata
                meta_b = stored_b.metadata
                comparability_keys: dict[str, list[str]] | None = None
                if meta_a.exp_id == meta_b.exp_id:
                    try:
                        comparability_keys = get_experiment(meta_a.exp_id).get_comparability_keys()
                    except KeyError:
                        comparability_keys = None

                if deidentify:
                    comparison = build_deidentified_comparison_summary(
                        meta_a,
                        meta_b,
                        comparability_keys,
                        alias_a="匿名組別 A",
                        alias_b="匿名組別 B",
                    )
                    cond_a = comparison["run_a_profile"]["conditions"]
                    cond_b = comparison["run_b_profile"]["conditions"]
                else:
                    raw_res = check_comparability(meta_a, meta_b, comparability_keys)
                    summary_rec = build_deidentified_comparison_summary(
                        meta_a, meta_b, comparability_keys
                    )["recommendation"]
                    comparison = {
                        "is_deidentified": False,
                        **raw_res.to_dict(),
                        "recommendation": summary_rec,
                        "run_a_profile": {
                            "alias": f"{meta_a.group_id} ({meta_a.run_id})",
                            "exp_id": meta_a.exp_id,
                            "method_version": meta_a.method_version or "（未填）",
                            "is_synthetic_demo": meta_a.is_synthetic_demo,
                            "conditions": meta_a.conditions,
                        },
                        "run_b_profile": {
                            "alias": f"{meta_b.group_id} ({meta_b.run_id})",
                            "exp_id": meta_b.exp_id,
                            "method_version": meta_b.method_version or "（未填）",
                            "is_synthetic_demo": meta_b.is_synthetic_demo,
                            "conditions": meta_b.conditions,
                        },
                    }
                    cond_a = meta_a.conditions
                    cond_b = meta_b.conditions

                comparison["state_meta"] = _STATE_META[comparison["state"]]
                condition_rows = _build_condition_rows(cond_a, cond_b, comparison.get("diff_fields", []))

    return render_template(
        "compare.html",
        recent_runs=recent_runs,
        exp_titles=exp_titles,
        presets=available_presets,
        run_a_id=run_a_id,
        run_b_id=run_b_id,
        deidentify=deidentify,
        comparison=comparison,
        condition_rows=condition_rows,
        error_message=error_message,
        meta_a=meta_a,
        meta_b=meta_b,
    )
