"""二合一網頁 AI 小助手與可比較性檢查 JSON API (web/routes_api.py) — 對應任務卡 2-2"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from flask import Blueprint, jsonify, request

from contracts.schemas import AnalysisSummary, RunMetadata
from core.ai_assistant.engine import build_assistant_response
from core.comparability.engine import build_deidentified_comparison_summary, check_comparability
from experiments.registry import get_experiment

bp_api = Blueprint("api", __name__, url_prefix="/api")


def _resolve_summary(plugin: Any, run_id: str | None, draft_id: str | None = None) -> AnalysisSummary:
    """優先讀取目前草稿或已保存之 run_id 分析摘要，若皆無才退回示範資料集分析。"""
    if draft_id:
        try:
            from web.routes_workspace import read_draft_summary_for_api

            draft_summary = read_draft_summary_for_api(plugin.exp_id, draft_id)
            if draft_summary is not None:
                return draft_summary
        except Exception:
            pass

    if run_id:
        try:
            from web.db import get_run

            stored = get_run(run_id)
            if stored is not None and stored.metadata.exp_id == plugin.exp_id:
                if stored.summary is not None:
                    return stored.summary
                return plugin.analyze(stored.observations, stored.metadata)
        except Exception:
            pass

    demo_meta, demo_rows = plugin.load_demo_dataset()
    return plugin.analyze(demo_rows, demo_meta)


@bp_api.post("/assistant")
def assistant_interact():
    """
    接收前端右側「二合一 AI 小助手」的按鈕回答 (`selected_answer`) 或自由提問 (`user_message`)，
    結合當前實驗數據摘要與規則樹，回傳更新後的四塊診斷卡與護欄對話回覆。
    """
    payload = request.get_json(silent=True) or {}
    exp_id = str(payload.get("exp_id", "exp01_bradford"))
    run_id = payload.get("run_id")
    draft_id = payload.get("draft_id")
    selected_answer = payload.get("selected_answer")
    current_question_id = payload.get("current_question_id")
    answered_history = payload.get("answered_history")
    user_message = payload.get("user_message")

    plugin = get_experiment(exp_id)
    if plugin is None:
        return jsonify({"error": f"未知實驗 ID: {exp_id}"}), 404

    clean_draft_id = str(draft_id).strip() if draft_id else None
    summary = _resolve_summary(plugin, str(run_id) if run_id else None, draft_id=clean_draft_id)
    safe_history = [
        {"question_id": str(item.get("question_id", ""))[:40], "answer": str(item.get("answer", ""))[:20]}
        for item in (answered_history if isinstance(answered_history, list) else [])[:20]
        if isinstance(item, dict)
    ]
    from core.ai_assistant.engine import sanitize_user_message

    safe_user_message = sanitize_user_message(str(user_message)) if user_message else None
    safe_selected_answer = str(selected_answer).strip()[:20] if selected_answer else None

    resp = build_assistant_response(
        summary=summary,
        diagnostic_rules=plugin.get_diagnostic_rules(),
        selected_answer=safe_selected_answer,
        user_message=safe_user_message,
        current_question_id=str(current_question_id).strip()[:40] if current_question_id else None,
        answered_history=safe_history,
    )
    resp_dict = resp.to_dict()
    if clean_draft_id and (safe_selected_answer or safe_user_message):
        try:
            from web.routes_workspace import append_draft_ai_history

            append_draft_ai_history(
                exp_id,
                clean_draft_id,
                {
                    "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "kind": "guided" if safe_selected_answer else "chat",
                    "prompt": f"排錯回答：{safe_selected_answer}" if safe_selected_answer else str(safe_user_message),
                    "reply": resp_dict.get("chat_reply", ""),
                    "mode_badge": resp_dict.get("mode_badge", ""),
                },
            )
        except Exception:
            pass
    return jsonify(resp_dict)


@bp_api.post("/comparability")
def comparability_check_api():
    """
    跨組四態可比較性檢查 JSON API（呼叫 core.comparability 引擎，預設輸出去識別化摘要）。
    """
    payload = request.get_json(silent=True) or {}
    exp_id = str(payload.get("exp_id", "exp01_bradford"))
    deidentify = bool(payload.get("deidentify", True))

    plugin = get_experiment(exp_id)
    if plugin is None:
        return jsonify({"error": f"未知實驗 ID: {exp_id}"}), 404

    raw_a = payload.get("run_a")
    raw_b = payload.get("run_b")
    if not isinstance(raw_a, dict) or not isinstance(raw_b, dict):
        return jsonify({"error": "請提供 run_a 與 run_b 兩筆實驗條件物件。"}), 400

    run_a = RunMetadata(
        run_id=str(raw_a.get("run_id", "RUN-A")),
        exp_id=str(raw_a.get("exp_id", exp_id)),
        course_name=str(raw_a.get("course_name", "")),
        group_id=str(raw_a.get("group_id", "")),
        method_version=str(raw_a.get("method_version", "")),
        conditions=dict(raw_a.get("conditions", {})),
    )
    run_b = RunMetadata(
        run_id=str(raw_b.get("run_id", "RUN-B")),
        exp_id=str(raw_b.get("exp_id", exp_id)),
        course_name=str(raw_b.get("course_name", "")),
        group_id=str(raw_b.get("group_id", "")),
        method_version=str(raw_b.get("method_version", "")),
        conditions=dict(raw_b.get("conditions", {})),
    )
    keys = plugin.get_comparability_keys()
    if deidentify:
        return jsonify(build_deidentified_comparison_summary(run_a, run_b, keys))
    return jsonify(check_comparability(run_a, run_b, keys).to_dict())


@bp_api.post("/pcr-prep")
def pcr_prep_api():
    """實驗五頁內即時 PCR Master Mix 試算 API（與 /prep 及 tkinter 共用 core.prep.calculator）。"""
    from core.prep.calculator import calculate_pcr_master_mix

    payload = request.get_json(silent=True) or {}
    try:
        plan = calculate_pcr_master_mix(
            reaction_count=int(payload.get("reaction_count", 8)),
            per_tube_volume_ul=float(payload.get("per_tube_volume_ul", 25.0)),
            template_ul=float(payload.get("template_ul", 2.0)),
            overage_factor=float(payload.get("overage_factor", 1.1)),
            preset=str(payload.get("preset", "2x_master_mix") or "2x_master_mix"),
        )
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(plan.to_dict())


def _resolve_summary_and_meta(
    plugin: Any,
    run_id: str | None,
    draft_id: str | None = None,
) -> tuple[AnalysisSummary, RunMetadata | None]:
    """同時取得目前版本之 AnalysisSummary 與 RunMetadata（供 Biomni 介面進行去識別化封裝）。"""
    if draft_id:
        try:
            from web.routes_workspace import read_draft_summary_for_api

            draft_summary = read_draft_summary_for_api(plugin.exp_id, draft_id)
            if draft_summary is not None:
                return draft_summary, None
        except Exception:
            pass

    if run_id:
        try:
            from web.db import get_run

            stored = get_run(run_id)
            if stored is not None and stored.metadata.exp_id == plugin.exp_id:
                summary = stored.summary if stored.summary is not None else plugin.analyze(stored.observations, stored.metadata)
                return summary, stored.metadata
        except Exception:
            pass

    demo_meta, demo_rows = plugin.load_demo_dataset()
    return plugin.analyze(demo_rows, demo_meta), demo_meta


@bp_api.get("/biomni/status")
def biomni_status_api():
    """檢查外部 Biomni Agent 橋接設定狀態（支援 ?ping=1 測試遠端 /health，絕不洩漏金鑰）。"""
    from core.ai_assistant.biomni_client import check_biomni_health

    ping = request.args.get("ping", "").strip().lower() in ("1", "true", "yes")
    return jsonify(check_biomni_health(ping=ping))


@bp_api.post("/biomni/query")
def biomni_query_api():
    """
    唯讀 Biomni Agent 查詢接口：
    將當前實驗摘要自動去識別化並通過防竄改前濾器後，轉送至 Colab/外部 Biomni 橋接服務。
    """
    from core.ai_assistant.biomni_client import query_biomni_agent

    payload = request.get_json(silent=True) or {}
    exp_id = str(payload.get("exp_id", "exp01_bradford"))
    run_id = payload.get("run_id")
    draft_id = payload.get("draft_id")
    question = str(payload.get("question") or payload.get("user_message") or "")

    plugin = get_experiment(exp_id)
    if plugin is None:
        return jsonify({"error": f"未知實驗 ID: {exp_id}"}), 404

    clean_draft_id = str(draft_id).strip() if draft_id else None
    summary, metadata = _resolve_summary_and_meta(
        plugin,
        str(run_id) if run_id else None,
        draft_id=clean_draft_id,
    )
    result = query_biomni_agent(
        summary=summary,
        user_question=question,
        metadata=metadata,
        deidentify=True,
    )
    status_code = 200
    if result.status == "blocked":
        status_code = 400
    elif result.status == "unconfigured":
        status_code = 503
    return jsonify(result.to_dict()), status_code
