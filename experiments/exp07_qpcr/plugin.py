"""
實驗七：qPCR 相對表現量 (ΔΔCq) 卡帶實作
對應任務卡：TASKS.md -> 3-7
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import numpy as np

from contracts.base_experiment import BaseExperimentPlugin
from contracts.schemas import (
    AnalysisSummary,
    ObservationRow,
    QualityFlag,
    RunMetadata,
    ThreeSentences,
)


class Exp07QpcrPlugin(BaseExperimentPlugin):
    exp_id = "exp07_qpcr"
    card_number = 7
    title = "qPCR 相對表現量 (ΔΔCq)"
    category = "分子檢測"
    is_implemented = True

    one_line_principle = "追蹤螢光跨過門檻的循環數 Cq，以參考基因校正並比較目標基因的相對表現倍數。"
    core_question = "處理組相對於校準對照組的目標基因表現量變化倍數為何？"
    input_summary = "生物樣本 ID + 目標/參考基因 Cq + 陰性對照 + 校準組"
    output_summary = "ΔCq 與相對表現量點圖 + 各樣本表現倍數表"
    method_versions = ["2^(-ΔΔCq) 經典法", "Pfaffl 效率校正法"]

    def get_template_columns(self) -> list[dict[str, str]]:
        return [
            {"name": "sample_id", "label": "樣本／組別名稱", "required": "必填"},
            {"name": "sample_role", "label": "角色 (unknown/reference/negative_ctrl)", "required": "必填"},
            {"name": "value", "label": "Cq 值 (未檢出請留空，勿填 0)", "required": "必填"},
            {"name": "biological_repeat_id", "label": "獨立生物重複 ID", "required": "必填"},
            {"name": "technical_repeat_id", "label": "技術重測 ID", "required": "必填"},
        ]

    def get_condition_fields(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "quant_method",
                "label": "相對定量計算法",
                "type": "select",
                "options": [
                    "2^(-ΔΔCq) 經典法 (假設效率 100%)",
                    "Pfaffl 效率校正法 (自訂擴增效率)",
                ],
                "default": "2^(-ΔΔCq) 經典法 (假設效率 100%)",
            },
            {"name": "reference_gene", "label": "參考基因名稱", "type": "text", "default": "GAPDH"},
            {"name": "calibrator_group", "label": "校準對照組名稱", "type": "text", "default": "Control"},
            {"name": "cq_sd_threshold", "label": "技術重複 Cq 差異警示門檻", "type": "number", "default": 0.5},
            {"name": "target_efficiency_pct", "label": "目標基因擴增效率 (%)", "type": "number", "default": 100},
            {"name": "ref_efficiency_pct", "label": "參考基因擴增效率 (%)", "type": "number", "default": 100},
        ]

    def get_comparability_keys(self) -> dict[str, list[str]]:
        return {
            "must_match": ["reference_gene", "quant_method"],
            "stratify_if_diff": ["calibrator_group"],
            "required_info": ["reference_gene", "calibrator_group"],
        }

    def load_demo_dataset(self) -> tuple[RunMetadata, list[ObservationRow]]:
        run_id = "DEMO-QPCR-01"
        group_id = "Group_09"
        rows: list[ObservationRow] = [
            # Control biological replicates (GAPDH ~ 18.0, TargetA ~ 24.0 -> ΔCq = 6.0)
            ObservationRow(run_id, group_id, "Control-1", "reference", "Bio-1", "T1", 18.05, "Cq", extra={"gene_name": "GAPDH", "group_name": "Control"}),
            ObservationRow(run_id, group_id, "Control-1", "reference", "Bio-1", "T2", 18.15, "Cq", extra={"gene_name": "GAPDH", "group_name": "Control"}),
            ObservationRow(run_id, group_id, "Control-1", "unknown", "Bio-1", "T1", 24.02, "Cq", extra={"gene_name": "TargetA", "group_name": "Control"}),
            ObservationRow(run_id, group_id, "Control-1", "unknown", "Bio-1", "T2", 24.18, "Cq", extra={"gene_name": "TargetA", "group_name": "Control"}),
            ObservationRow(run_id, group_id, "Control-2", "reference", "Bio-2", "T1", 18.20, "Cq", extra={"gene_name": "GAPDH", "group_name": "Control"}),
            ObservationRow(run_id, group_id, "Control-2", "unknown", "Bio-2", "T1", 24.25, "Cq", extra={"gene_name": "TargetA", "group_name": "Control"}),
            # Treated biological replicates (TargetA Cq drops by ~2 cycles -> ~4x upregulation)
            ObservationRow(run_id, group_id, "Treat-1", "reference", "Bio-3", "T1", 18.10, "Cq", extra={"gene_name": "GAPDH", "group_name": "Treat"}),
            ObservationRow(run_id, group_id, "Treat-1", "reference", "Bio-3", "T2", 18.18, "Cq", extra={"gene_name": "GAPDH", "group_name": "Treat"}),
            ObservationRow(run_id, group_id, "Treat-1", "unknown", "Bio-3", "T1", 22.05, "Cq", extra={"gene_name": "TargetA", "group_name": "Treat"}),
            ObservationRow(run_id, group_id, "Treat-1", "unknown", "Bio-3", "T2", 22.15, "Cq", extra={"gene_name": "TargetA", "group_name": "Treat"}),
            ObservationRow(run_id, group_id, "Treat-2", "reference", "Bio-4", "T1", 18.30, "Cq", extra={"gene_name": "GAPDH", "group_name": "Treat"}),
            ObservationRow(run_id, group_id, "Treat-2", "unknown", "Bio-4", "T1", 22.22, "Cq", extra={"gene_name": "TargetA", "group_name": "Treat"}),
            # NTC negative control (NaN = Undetermined, clean)
            ObservationRow(run_id, group_id, "NTC-1", "negative_ctrl", "C0", "T1", float("nan"), "Cq", extra={"gene_name": "TargetA", "group_name": "NTC"}),
        ]
        meta = RunMetadata(
            run_id=run_id,
            exp_id=self.exp_id,
            course_name="生物化學實驗",
            group_id=group_id,
            method_version="2^(-ΔΔCq) 經典法",
            conditions={
                "quant_method": "2^(-ΔΔCq) 經典法 (假設效率 100%)",
                "reference_gene": "GAPDH",
                "calibrator_group": "Control",
                "cq_sd_threshold": 0.5,
                "target_efficiency_pct": 100,
                "ref_efficiency_pct": 100,
            },
            is_synthetic_demo=True,
        )
        return meta, rows

    def analyze(self, rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
        cond = metadata.conditions or {}
        quant_method = str(cond.get("quant_method", "2^(-ΔΔCq) 經典法 (假設效率 100%)"))
        ref_gene = str(cond.get("reference_gene", "GAPDH") or "GAPDH").strip()
        cal_group = str(cond.get("calibrator_group", "Control") or "Control").strip()
        sd_thresh = float(cond.get("cq_sd_threshold", 0.5) or 0.5)
        target_eff = float(cond.get("target_efficiency_pct", 100.0) or 100.0)
        ref_eff = float(cond.get("ref_efficiency_pct", 100.0) or 100.0)
        use_pfaffl = "Pfaffl" in quant_method

        flags: list[QualityFlag] = []
        if not rows:
            return AnalysisSummary(
                run_id=metadata.run_id,
                exp_id=self.exp_id,
                method_version=metadata.method_version,
                status="needs_info",
                missing_fields=["cq_values"],
                quality_flags=[QualityFlag(code="NO_DATA", severity="blocker", message="尚未提供任何 Cq 數據。")],
            )

        # Group observations by (group_name, biological_repeat_id)
        bio_samples: dict[tuple[str, str], dict[str, list[float]]] = defaultdict(lambda: {"ref": [], "target": []})

        for r in rows:
            if r.sample_role == "negative_ctrl":
                if not math.isnan(r.value) and r.value > 0:
                    flags.append(
                        QualityFlag(
                            code="NTC_AMPLIFICATION",
                            severity="warning",
                            sample_id=r.sample_id,
                            message=f"陰性對照 {r.sample_id} 出現擴增訊號（Cq={r.value:.2f}），請確認是否為試劑污染或引子二聚體。",
                        )
                    )
                continue

            if math.isnan(r.value):
                flags.append(
                    QualityFlag(
                        code="UNDETERMINED_CQ",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"樣本 {r.sample_id} 為未檢出（Undetermined），已保留紀錄但不納入指數計算。",
                    )
                )
                continue

            if r.value <= 0:
                flags.append(
                    QualityFlag(
                        code="CQ_ZERO_FORBIDDEN",
                        severity="blocker",
                        sample_id=r.sample_id,
                        message=f"樣本 {r.sample_id} 的 Cq 值為 {r.value}：未檢出孔位嚴禁填寫 0（會嚴重扭曲 2^(-ΔΔCq) 計算），請改為留空。",
                    )
                )
                continue

            gene = str(r.extra.get("gene_name", "")).strip()
            is_ref = (gene.lower() == ref_gene.lower()) if gene else (r.sample_role == "reference")
            grp_name = str(r.extra.get("group_name") or r.sample_id.split("-")[0]).strip()
            key = (grp_name, r.biological_repeat_id)
            bio_samples[key]["ref" if is_ref else "target"].append(float(r.value))

        # Compute ΔCq per biological repeat
        sample_records: list[dict[str, Any]] = []
        cal_delta_cqs: list[float] = []
        cal_target_cqs: list[float] = []
        cal_ref_cqs: list[float] = []

        for (grp_name, bio_id), data in bio_samples.items():
            refs = data["ref"]
            targs = data["target"]
            if not refs or not targs:
                flags.append(
                    QualityFlag(
                        code="MISSING_PAIR_CQ",
                        severity="warning",
                        sample_id=f"{grp_name}-{bio_id}",
                        message=f"生物樣本 {grp_name} ({bio_id}) 缺少成對的參考基因或目標基因 Cq 值，無法計算 ΔCq。",
                    )
                )
                continue

            ref_mean = float(np.mean(refs))
            targ_mean = float(np.mean(targs))
            if len(refs) > 1 and float(np.std(refs, ddof=1)) > sd_thresh:
                flags.append(
                    QualityFlag(
                        code="HIGH_TECH_CQ_SD",
                        severity="warning",
                        sample_id=f"{grp_name}-{bio_id}",
                        message=f"樣本 {grp_name} ({bio_id}) 參考基因技術重複 SD 超過 {sd_thresh} 循環，建議檢查移液誤差。",
                    )
                )
            if len(targs) > 1 and float(np.std(targs, ddof=1)) > sd_thresh:
                flags.append(
                    QualityFlag(
                        code="HIGH_TECH_CQ_SD",
                        severity="warning",
                        sample_id=f"{grp_name}-{bio_id}",
                        message=f"樣本 {grp_name} ({bio_id}) 目標基因技術重複 SD 超過 {sd_thresh} 循環，建議檢查移液誤差。",
                    )
                )

            delta_cq = targ_mean - ref_mean
            is_cal = grp_name.strip().lower() == cal_group.strip().lower()
            if is_cal:
                cal_delta_cqs.append(delta_cq)
                cal_target_cqs.append(targ_mean)
                cal_ref_cqs.append(ref_mean)

            sample_records.append(
                {
                    "group_name": grp_name,
                    "biological_repeat_id": bio_id,
                    "mean_ref_cq": round(ref_mean, 3),
                    "mean_target_cq": round(targ_mean, 3),
                    "delta_cq": round(delta_cq, 3),
                    "is_calibrator": is_cal,
                }
            )

        if not cal_delta_cqs and sample_records:
            first_grp = sample_records[0]["group_name"]
            for rec in sample_records:
                if rec["group_name"] == first_grp:
                    cal_delta_cqs.append(rec["delta_cq"])
                    cal_target_cqs.append(rec["mean_target_cq"])
                    cal_ref_cqs.append(rec["mean_ref_cq"])
            flags.append(
                QualityFlag(
                    code="AUTO_CALIBRATOR_FALLBACK",
                    severity="info",
                    message=f"未找到指定校準組「{cal_group}」，暫以「{first_grp}」作為基準組。",
                )
            )

        cal_dcq_mean = float(np.mean(cal_delta_cqs)) if cal_delta_cqs else 0.0
        cal_t_mean = float(np.mean(cal_target_cqs)) if cal_target_cqs else 0.0
        cal_r_mean = float(np.mean(cal_ref_cqs)) if cal_ref_cqs else 0.0
        e_t = 1.0 + target_eff / 100.0
        e_r = 1.0 + ref_eff / 100.0

        result_table: list[dict[str, Any]] = []
        plot_x: list[str] = []
        plot_y: list[float] = []
        plot_text: list[str] = []

        for rec in sample_records:
            ddcq = rec["delta_cq"] - cal_dcq_mean
            if use_pfaffl:
                fc = (e_t ** (cal_t_mean - rec["mean_target_cq"])) / (e_r ** (cal_r_mean - rec["mean_ref_cq"]))
            else:
                fc = 2.0 ** (-ddcq)

            fc_round = round(float(fc), 3)
            label = f"{rec['group_name']} ({rec['biological_repeat_id']})"
            plot_x.append(label)
            plot_y.append(fc_round)
            plot_text.append(f"ΔΔCq={ddcq:.2f}, 相對倍數={fc_round:.2f}")

            result_table.append(
                {
                    "組別": rec["group_name"],
                    "生物重複 ID": rec["biological_repeat_id"],
                    f"參考基因 ({ref_gene}) 平均 Cq": rec["mean_ref_cq"],
                    "目標基因平均 Cq": rec["mean_target_cq"],
                    "ΔCq": rec["delta_cq"],
                    "ΔΔCq": round(ddcq, 3),
                    "相對表現倍數": fc_round,
                }
            )

        traces: list[dict[str, Any]] = []
        if plot_x:
            traces.append(
                {
                    "x": plot_x,
                    "y": plot_y,
                    "mode": "markers",
                    "name": "各生物樣本相對表現倍數",
                    "marker": {"size": 12},
                    "text": plot_text,
                }
            )
            traces.append(
                {
                    "x": plot_x,
                    "y": [1.0] * len(plot_x),
                    "mode": "lines",
                    "name": "校準對照組基準線 (1.0)",
                    "line": {"dash": "dash", "color": "#64748b"},
                }
            )

        has_blocker = any(f.severity == "blocker" for f in flags)
        return AnalysisSummary(
            run_id=metadata.run_id,
            exp_id=self.exp_id,
            method_version=metadata.method_version,
            status="error" if has_blocker else "ok",
            missing_fields=[],
            quality_flags=flags,
            metrics={
                "quant_method": "Pfaffl" if use_pfaffl else "2^(-ddCq)",
                "reference_gene": ref_gene,
                "calibrator_group": cal_group,
                "biological_n": len(sample_records),
                "display_spec": {
                    "version": 1,
                    "metrics": {
                        "quant_method": {"label": "定量方法"},
                        "reference_gene": {"label": "參考基因"},
                        "calibrator_group": {"label": "校準對照組"},
                        "biological_n": {"label": "獨立生物樣本數 (n)", "precision": 0},
                    },
                },
            },
            result_table=result_table,
            plotly_payload={
                "traces": traces,
                "layout": {
                    "title": f"qPCR 相對表現量分析（基準：{cal_group}）",
                    "xaxis": {"title": "樣本與生物重複"},
                    "yaxis": {"title": "相對表現倍數 (Fold Change)"},
                },
            },
            three_sentences=ThreeSentences(
                what_calculated=f"已完成 {len(result_table)} 個獨立生物樣本之 ΔCq 與相對表現倍數計算。",
                based_on_what=f"依據參考基因 {ref_gene}、校準組 {cal_group} 及「{'Pfaffl 效率校正法' if use_pfaffl else '2^(-ΔΔCq) 經典法'}」。",
                what_cannot_claim="未驗證兩基因擴增效率相近（90–110%）前，不可過度解讀微小倍數差異；未檢出孔位亦不可當作 Cq=0 納入平均。",
            ),
        )

    def get_diagnostic_rules(self) -> list[dict[str, Any]]:
        return [
            {
                "question_id": "QPCR-Q1",
                "phenomenon": "出現未檢出孔位（Undetermined）或誤填為 Cq=0。",
                "causes": ["目標基因表現量極低或模板稀釋過度", "誤將 Undetermined 填為 0 造成指數計算爆炸"],
                "prompt": "未檢出是出現在目標基因、參考基因，還是陰性對照（NTC）？",
            },
            {
                "question_id": "QPCR-Q2",
                "phenomenon": "陰性對照（NTC）出現可測得之 Cq 循環數。",
                "causes": ["試劑或移液過程交叉污染", "引子形成非特異性二聚體（Primer-Dimer）"],
                "prompt": "NTC 的熔解曲線（Melt Curve）是否呈現與目標產物不同的低溫雜峰？",
            },
            {
                "question_id": "QPCR-Q3",
                "phenomenon": "同一樣本的技術重複 Cq 落差超過 0.5 循環。",
                "causes": ["微量分注氣泡或吸頭殘留", "反應盤膜未壓緊導致局部蒸發"],
                "prompt": "高落差孔位在封膜或離心步驟時是否有觀察到氣泡？",
            },
            {
                "question_id": "QPCR-Q4",
                "phenomenon": "參考基因（如 GAPDH）在不同處理組之間 Cq 偏移超過 1~2 循環。",
                "causes": ["實驗處理本身影響了內參基因轉錄", "各樣本總 RNA 定量或反轉錄效率不一致"],
                "prompt": "各組樣本投入反轉錄的總 RNA 濃度與 A260/280 純度是否一致？",
            },
            {
                "question_id": "QPCR-Q5",
                "phenomenon": "使用 2^(-ΔΔCq) 時懷疑目標基因與參考基因擴增效率不同。",
                "causes": ["引子效率偏離 90–110% 範圍", "高濃度樣本含 PCR 抑制劑"],
                "prompt": "是否有做過連續稀釋標準曲線確認兩組引子的擴增效率（E）？",
            },
            {
                "question_id": "QPCR-Q6",
                "phenomenon": "所有樣本 Cq 值整體偏後（> 35 循環）或無訊號。",
                "causes": ["反轉錄失敗或 RNA 降解", "忘記加入聚合酶或探針/螢光染料失效"],
                "prompt": "參考基因在對照組是否有在正常循環數（約 15–25 循環）內起跳？",
            },
        ]
