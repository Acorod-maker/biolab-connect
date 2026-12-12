"""同一實驗的分析版本差異；不進行跨組可比較性判斷。"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from typing import Any

from contracts.schemas import AnalysisSummary, ObservationRow, RunMetadata

from .presentation import RESERVED_METRICS


def observation_fingerprint(row: ObservationRow) -> str:
    data = row.to_dict()
    data.pop("run_id")
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _row_changes(previous: list[ObservationRow], current: list[ObservationRow]) -> dict[str, Any]:
    old = Counter(observation_fingerprint(row) for row in previous)
    new = Counter(observation_fingerprint(row) for row in current)
    old_rows = {observation_fingerprint(row): row.to_dict() for row in previous}
    new_rows = {observation_fingerprint(row): row.to_dict() for row in current}
    return {
        "added": [{"fingerprint": key, "count": count, "row": new_rows[key]} for key, count in (new - old).items()],
        "removed": [{"fingerprint": key, "count": count, "row": old_rows[key]} for key, count in (old - new).items()],
        "unchanged_count": sum((old & new).values()),
        "added_samples": sorted({r.sample_id for r in current} - {r.sample_id for r in previous}),
        "removed_samples": sorted({r.sample_id for r in previous} - {r.sample_id for r in current}),
    }


def _metric(value: Any) -> tuple[float | None, str | None]:
    if not isinstance(value, dict):
        return None, None
    number, unit = value.get("value"), value.get("unit")
    if (isinstance(number, bool) or not isinstance(number, (int, float))
            or not isinstance(unit, str) or not unit.strip()):
        return None, None
    try:
        if not math.isfinite(number):
            return None, None
    except OverflowError:
        return None, None
    return number, unit


def _same_value(old: Any, new: Any) -> bool:
    if isinstance(old, bool) != isinstance(new, bool):
        return False
    return old == new


def _finite(value: int | float) -> bool:
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _record_difference(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    old_counts = Counter(json.dumps(item, ensure_ascii=False, sort_keys=True) for item in old)
    added = []
    for item in new:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if old_counts[key]:
            old_counts[key] -= 1
        else:
            added.append(item)
    return added


def compare_redo_runs(
    prev_run: RunMetadata,
    new_run: RunMetadata,
    prev_rows: list[ObservationRow] | None = None,
    new_rows: list[ObservationRow] | None = None,
    prev_summary: AnalysisSummary | None = None,
    new_summary: AnalysisSummary | None = None,
) -> dict[str, Any]:
    """保留雙 metadata 介面；可選資料與摘要提供更完整的客觀差異。

    指標必須使用 {"value": 數值, "unit": 單位} 且兩側單位一致才計算差異。
    """
    if prev_run.exp_id != new_run.exp_id or prev_run.group_id != new_run.group_id:
        raise ValueError("重做比較僅適用同一實驗及組別。")
    for metadata, rows in ((prev_run, prev_rows), (new_run, new_rows)):
        if rows is not None and any(
            row.run_id != metadata.run_id or row.group_id != metadata.group_id for row in rows
        ):
            raise ValueError("觀測資料與比較版本不一致。")
    changed = []
    details = []
    for key in sorted(set(prev_run.conditions) | set(new_run.conditions)):
        old_present = key in prev_run.conditions
        new_present = key in new_run.conditions
        old = prev_run.conditions.get(key)
        new = new_run.conditions.get(key)
        status = ("added" if not old_present else "removed" if not new_present
                  else "unchanged" if _same_value(old, new) else "changed")
        if status != "unchanged":
            changed.append(key)
        details.append({"field": key, "status": status, "old_present": old_present,
                        "new_present": new_present, "old": old, "new": new})

    warning = (
        "本次同時更動多項條件，無法單憑目前資料將結果差異歸因於其中一個因素。"
        if len(changed) > 1 else None
    )
    same_method = prev_run.method_version == new_run.method_version
    if "assay_method" in prev_run.conditions or "assay_method" in new_run.conditions:
        same_method = (same_method and bool(prev_run.conditions.get("assay_method"))
                       and prev_run.conditions.get("assay_method") == new_run.conditions.get("assay_method"))
    metrics: dict[str, Any] = {}
    if prev_summary is not None and new_summary is not None:
        if (prev_summary.run_id != prev_run.run_id or new_summary.run_id != new_run.run_id
                or prev_summary.exp_id != prev_run.exp_id or new_summary.exp_id != new_run.exp_id
                or prev_summary.method_version != prev_run.method_version
                or new_summary.method_version != new_run.method_version):
            raise ValueError("分析摘要與版本不一致。")
        for key in sorted((set(prev_summary.metrics) & set(new_summary.metrics)) - RESERVED_METRICS):
            before, before_unit = _metric(prev_summary.metrics[key])
            after, after_unit = _metric(new_summary.metrics[key])
            reason = None
            if not same_method:
                reason = "方法不同，無法直接比較。"
            elif prev_summary.status != "ok" or new_summary.status != "ok" or prev_summary.missing_fields or new_summary.missing_fields:
                reason = "資料不足，無法直接比較。"
            elif before is None or after is None:
                reason = "數值或單位資訊不足，無法直接比較。"
            elif before_unit != after_unit:
                reason = "單位不同，無法直接比較。"
            difference = after - before if reason is None and before is not None and after is not None else None
            if difference is not None and not _finite(difference):
                difference = None
                reason = "數值差異超出可表示範圍。"
            percentage = difference / before * 100 if difference is not None and before is not None and before > 0 else None
            if percentage is not None and not math.isfinite(percentage):
                percentage = None
                reason = "百分比超出可表示範圍。"
            metrics[key] = {
                "old": prev_summary.metrics[key], "new": new_summary.metrics[key],
                "unit": before_unit if before_unit == after_unit else None,
                "difference": difference,
                "percent_change": percentage,
                "reason": reason if reason else ("基準值非正，不計算百分比。" if before is not None and before <= 0 else None),
            }

    quality = None
    if prev_summary is not None and new_summary is not None:
        old_flags = [f.to_dict() for f in prev_summary.quality_flags]
        new_flags = [f.to_dict() for f in new_summary.quality_flags]
        quality = {
            "old_flags": old_flags, "new_flags": new_flags,
            "added_flags": _record_difference(old_flags, new_flags),
            "resolved_flags": _record_difference(new_flags, old_flags),
            "old_missing_fields": prev_summary.missing_fields,
            "new_missing_fields": new_summary.missing_fields,
            "added_missing_fields": sorted(set(new_summary.missing_fields) - set(prev_summary.missing_fields)),
            "resolved_missing_fields": sorted(set(prev_summary.missing_fields) - set(new_summary.missing_fields)),
            "old_status": prev_summary.status, "new_status": new_summary.status,
        }
    return {
        "parent_run_id": prev_run.run_id, "new_run_id": new_run.run_id,
        "changed_factors": changed, "multi_factor_warning": warning,
        "method": {"old": prev_run.method_version, "new": new_run.method_version, "same": same_method},
        "conditions": details,
        "change_reasons": [event for event in new_run.operation_events if event.get("type") == "redo_change_reason"],
        "observation_changes": _row_changes(prev_rows, new_rows) if prev_rows is not None and new_rows is not None else None,
        "operation_events": {
            "old": prev_run.operation_events, "new": new_run.operation_events,
            "added": _record_difference(prev_run.operation_events, new_run.operation_events),
            "removed": _record_difference(new_run.operation_events, prev_run.operation_events),
        },
        "metrics": metrics, "quality": quality,
    }
