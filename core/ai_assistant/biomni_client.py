"""
外部 Biomni Agent 唯讀橋接介面 (core/ai_assistant/biomni_client.py)

設計原則：
1. 主網站保持零重型相依（僅透過 `requests` 呼叫外部 Colab / 隔離環境的 Biomni HTTP 橋接端點）。
2. 送出前強制執行去識別化（呼叫 `core.comparability.engine.deidentify_run_metadata` 移除學號、組別、run_id 與個資）。
3. 送出前強制經過 `sanitize_user_message` 與 `detect_tampering_instruction` 防竄改前濾器，
   杜絕提示詞注入指令觸發遠端 Biomni（CodeAct）執行不安全程式碼。
4. 禁止連接非 HTTP(S) 協定或雲端 metadata 內部地址（如 169.254.169.254）。
5. 回傳文字必經 `_enforce_output_guardrail` 淨化，且主網站永遠維持唯讀、不自動套用或覆寫資料。
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import asdict, dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

import requests

from contracts.schemas import AnalysisSummary, RunMetadata
from core.comparability.engine import deidentify_run_metadata
from .engine import (
    _build_tampering_refusal,
    _enforce_output_guardrail,
    _load_reference_cards_for_exp,
    detect_tampering_instruction,
    sanitize_user_message,
)

BiomniStatus = Literal["ok", "unconfigured", "blocked", "error"]

DEFAULT_BIOMNI_TIMEOUT_SEC = 45
MAX_BIOMNI_TIMEOUT_SEC = 180

_BLOCKED_METADATA_HOSTS = {
    "169.254.169.254",
    "metadata.google.internal",
    "metadata",
    "100.100.100.200",
}

BIOMNI_SAFETY_CONSTRAINTS: list[str] = [
    "僅做唯讀生醫／生化科學推理與實驗排錯說明，不可假設或要求修改 BioLab Connect 主站原始碼或資料庫。",
    "不可建議為了提高 R² 而自動刪除偏離異常點（必須保留並標記 OUTLIER_RETAINED）。",
    "嚴格區分獨立生物重複（biological_repeat_id）與技術重測（technical_repeat_id）。",
    "缺漏操作紀錄或條件時，請提醒補查紀錄，禁止捏造未校準的故障百分比機率。",
]


@dataclass
class BiomniConfig:
    api_url: str = ""
    api_token: str = ""
    timeout_sec: int = DEFAULT_BIOMNI_TIMEOUT_SEC

    @classmethod
    def from_env(cls) -> "BiomniConfig":
        raw_url = os.getenv("BIOMNI_API_URL", "").strip().rstrip("/")
        raw_token = os.getenv("BIOMNI_API_TOKEN", "").strip()
        raw_timeout = os.getenv("BIOMNI_TIMEOUT_SEC", str(DEFAULT_BIOMNI_TIMEOUT_SEC)).strip()
        try:
            timeout = int(raw_timeout)
        except ValueError:
            timeout = DEFAULT_BIOMNI_TIMEOUT_SEC
        timeout = max(5, min(timeout, MAX_BIOMNI_TIMEOUT_SEC))
        return cls(api_url=raw_url, api_token=raw_token, timeout_sec=timeout)

    @property
    def is_configured(self) -> bool:
        return bool(self.api_url)


@dataclass
class BiomniResult:
    status: BiomniStatus
    answer: str
    steps: list[str] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)
    deidentified_context: dict[str, Any] = field(default_factory=dict)
    endpoint_host: str = ""
    guardrail_applied: bool = True
    error_detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_biomni_url(url: str) -> tuple[bool, str, str]:
    """
    驗證 Biomni 橋接端點網址安全性：
    - 只允許 http / https
    - 封鎖雲端 metadata IP 與 link-local 位址，避免 SSRF 風險
    回傳：(is_valid, host_display, error_message)
    """
    if not url:
        return False, "", "尚未設定 BIOMNI_API_URL。"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        return False, "", "BIOMNI_API_URL 格式無效，僅支援 http:// 或 https:// 網址。"

    host = parsed.hostname.lower().strip()
    if host in _BLOCKED_METADATA_HOSTS:
        return False, host, "基於安全原則，禁止連接雲端中繼資料位址。"

    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
            return False, host, "基於安全原則，禁止連接 link-local 或未指定位址。"
    except ValueError:
        pass

    return True, parsed.netloc, ""


def build_biomni_payload(
    summary: AnalysisSummary,
    metadata: RunMetadata | None,
    user_question: str,
    *,
    deidentify: bool = True,
) -> dict[str, Any]:
    """
    建立送往遠端 Biomni Agent 橋接伺服器的標準化、去識別化 JSON 請求酬載。
    """
    ref_cards = _load_reference_cards_for_exp(summary.exp_id)
    safe_metrics = {
        k: v
        for k, v in (summary.metrics or {}).items()
        if k not in ("display_spec", "analysis_provenance")
    }

    if metadata is not None:
        meta_block = (
            deidentify_run_metadata(metadata, alias="匿名實驗版本")
            if deidentify
            else {
                "exp_id": metadata.exp_id,
                "method_version": metadata.method_version,
                "is_synthetic_demo": bool(metadata.is_synthetic_demo),
                "conditions": dict(metadata.conditions or {}),
            }
        )
    else:
        meta_block = {
            "alias": "匿名實驗版本",
            "exp_id": summary.exp_id,
            "method_version": summary.method_version,
            "conditions": {},
        }

    context: dict[str, Any] = {
        "exp_id": summary.exp_id,
        "method_version": summary.method_version,
        "status": summary.status,
        "missing_fields": list(summary.missing_fields),
        "quality_flags": [f.to_dict() for f in summary.quality_flags],
        "metrics": safe_metrics,
        "three_sentences": summary.three_sentences.to_dict(),
        "metadata": meta_block,
        "reference_cards": [
            {"ref_id": c.get("ref_id"), "title": c.get("title"), "key_points": c.get("key_points", [])}
            for c in ref_cards
        ],
    }

    return {
        "protocol_version": "biolab-biomni-v1",
        "read_only": True,
        "question": user_question,
        "experiment_context": context,
        "safety_constraints": list(BIOMNI_SAFETY_CONSTRAINTS),
    }


def _resolve_endpoint(base_url: str, suffix: str) -> str:
    clean = base_url.rstrip("/")
    if clean.endswith(suffix):
        return clean
    return f"{clean}{suffix}"


def check_biomni_health(config: BiomniConfig | None = None, *, ping: bool = False) -> dict[str, Any]:
    """回傳 Biomni 介面設定狀態（絕不回傳 BIOMNI_API_TOKEN），選用 ping 檢查遠端 /health。"""
    cfg = config or BiomniConfig.from_env()
    if not cfg.is_configured:
        return {
            "configured": False,
            "reachable": False,
            "endpoint_host": "",
            "timeout_sec": cfg.timeout_sec,
            "has_token": bool(cfg.api_token),
            "message": "尚未設定 BIOMNI_API_URL（可於 .env 填入 Colab 橋接網址啟用）。",
        }

    valid, host, err = validate_biomni_url(cfg.api_url)
    if not valid:
        return {
            "configured": True,
            "reachable": False,
            "endpoint_host": host,
            "timeout_sec": cfg.timeout_sec,
            "has_token": bool(cfg.api_token),
            "message": err,
        }

    result: dict[str, Any] = {
        "configured": True,
        "reachable": None,
        "endpoint_host": host,
        "timeout_sec": cfg.timeout_sec,
        "has_token": bool(cfg.api_token),
        "message": "已設定 Biomni 橋接端點。",
    }
    if not ping:
        return result

    headers: dict[str, str] = {}
    if cfg.api_token:
        headers["Authorization"] = f"Bearer {cfg.api_token}"
    health_url = _resolve_endpoint(cfg.api_url, "/health")
    try:
        resp = requests.get(health_url, headers=headers, timeout=min(8, cfg.timeout_sec))
        if resp.status_code == 200:
            result["reachable"] = True
            body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            result["remote_info"] = {
                "service": body.get("service", "biomni-bridge"),
                "model": body.get("model", ""),
                "status": body.get("status", "ok"),
            }
            result["message"] = "Biomni 遠端橋接伺服器連線正常。"
        else:
            result["reachable"] = False
            result["message"] = f"遠端健康檢查回應 HTTP {resp.status_code}。"
    except Exception as exc:
        result["reachable"] = False
        result["message"] = f"無法連線至 Biomni 橋接端點（{type(exc).__name__}）。"
    return result


def query_biomni_agent(
    summary: AnalysisSummary,
    user_question: str,
    *,
    metadata: RunMetadata | None = None,
    config: BiomniConfig | None = None,
    deidentify: bool = True,
) -> BiomniResult:
    """
    透過唯讀防竄改護欄呼叫外部 Biomni Agent 橋接伺服器。
    - 惡意指令／提示詞注入會在發送 HTTP 請求前直接攔截。
    - 預設強制去識別化，不外洩組別、學號與原始個資。
    """
    cleaned_q = sanitize_user_message(user_question)
    if not cleaned_q:
        return BiomniResult(
            status="error",
            answer="請輸入具體的生化實驗或數據分析問題後再送出。",
            error_detail="empty_question",
        )

    tampering_category = detect_tampering_instruction(cleaned_q)
    if tampering_category is not None:
        return BiomniResult(
            status="blocked",
            answer=_build_tampering_refusal(tampering_category),
            guardrail_applied=True,
            error_detail=f"tampering_blocked:{tampering_category}",
        )

    payload = build_biomni_payload(summary, metadata, cleaned_q, deidentify=deidentify)
    deid_ctx = payload["experiment_context"]

    cfg = config or BiomniConfig.from_env()
    if not cfg.is_configured:
        return BiomniResult(
            status="unconfigured",
            answer=(
                "尚未設定外部 Biomni Agent 連線位址（BIOMNI_API_URL）。\n"
                "請先在 Google Colab 啟動 tools/biomni_colab_bridge.py，並將公開橋接網址與權杖寫入本機 .env 後重試。"
            ),
            deidentified_context=deid_ctx,
            error_detail="missing_biomni_api_url",
        )

    valid, host, err = validate_biomni_url(cfg.api_url)
    if not valid:
        return BiomniResult(
            status="blocked",
            answer=f"【安全護欄攔截】{err}",
            deidentified_context=deid_ctx,
            endpoint_host=host,
            error_detail="invalid_biomni_url",
        )

    query_url = _resolve_endpoint(cfg.api_url, "/query")
    headers = {"Content-Type": "application/json"}
    if cfg.api_token:
        headers["Authorization"] = f"Bearer {cfg.api_token}"

    try:
        resp = requests.post(query_url, json=payload, headers=headers, timeout=cfg.timeout_sec)
        if resp.status_code != 200:
            return BiomniResult(
                status="error",
                answer=f"Biomni 遠端伺服器回應異常（HTTP {resp.status_code}），已維持本機唯讀狀態未更動任何資料。",
                deidentified_context=deid_ctx,
                endpoint_host=host,
                error_detail=f"http_{resp.status_code}",
            )
        data = resp.json()
        if not isinstance(data, dict):
            return BiomniResult(
                status="error",
                answer="Biomni 遠端回傳格式不符合 JSON 物件規範，請檢查橋接服務版本。",
                deidentified_context=deid_ctx,
                endpoint_host=host,
                error_detail="invalid_json_shape",
            )
        raw_answer = str(
            data.get("answer")
            or data.get("reply")
            or data.get("response")
            or data.get("output")
            or ""
        ).strip()
        if not raw_answer:
            return BiomniResult(
                status="error",
                answer="Biomni 遠端回應內容為空，請稍後再試或改用內建 Gemini／離線小助手。",
                deidentified_context=deid_ctx,
                endpoint_host=host,
                error_detail="empty_remote_answer",
            )
        safe_answer = _enforce_output_guardrail(raw_answer)
        raw_steps = data.get("steps") if isinstance(data.get("steps"), list) else []
        raw_tools = data.get("tools_used") if isinstance(data.get("tools_used"), list) else []
        raw_cites = data.get("citations") if isinstance(data.get("citations"), list) else []
        return BiomniResult(
            status="ok",
            answer=safe_answer,
            steps=[_enforce_output_guardrail(str(s)) for s in raw_steps[:20]],
            tools_used=[str(t)[:120] for t in raw_tools[:30]],
            citations=[_enforce_output_guardrail(str(c)) for c in raw_cites[:20]],
            deidentified_context=deid_ctx,
            endpoint_host=host,
            guardrail_applied=True,
        )
    except Exception as exc:
        return BiomniResult(
            status="error",
            answer=(
                "無法連線至 Colab Biomni 橋接服務（可能已逾時、休眠或網址已更換）。"
                "主站數據與內建小助手完全不受影響，仍可繼續離線或透過 Gemini 分析。"
            ),
            deidentified_context=deid_ctx,
            endpoint_host=host,
            error_detail=type(exc).__name__,
        )
