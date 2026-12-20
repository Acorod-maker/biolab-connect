"""
實驗五：PCR 配液與 DNA 電泳卡帶實作
對應任務卡：TASKS.md -> 3-5
參考文獻：New England Biolabs (NEB) / Bio-Rad PCR & Agarose Gel Troubleshooting Guides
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
from core.prep.calculator import calculate_pcr_master_mix


class Exp05PcrGelPlugin(BaseExperimentPlugin):
    exp_id = "exp05_pcr_gel"
    card_number = 5
    title = "PCR 配液與 DNA 電泳"
    category = "分子檢測"
    is_implemented = True

    one_line_principle = "PCR 擴增指定 DNA 區段；電泳依長度分離片段，與同膠已知 Ladder 的遷移距離對 log10(bp) 比對估算大小。"
    core_question = "產物片段長度是否符合預期？陽性與無模板對照是否正常？"
    input_summary = "Ladder 已知長度(bp)與遷移距離 + 樣本條帶位置 + 對照組與配液參數"
    output_summary = "配液試算表 + 遷移距離對 log10(bp) 校正曲線 + 片段大小估算表"
    method_versions = [
        "Endpoint PCR + Agarose Gel",
        "Colony PCR",
        "RT-PCR 產物確認",
    ]

    def get_template_columns(self) -> list[dict[str, str]]:
        return [
            {"name": "lane_id", "label": "泳道編號 (如 L1, L2)", "required": "必填"},
            {"name": "sample_id", "label": "樣本／條帶編號", "required": "必填"},
            {"name": "sample_role", "label": "角色 (marker/unknown/positive_ctrl/negative_ctrl)", "required": "必填"},
            {"name": "known_conc", "label": "Ladder 已知片段大小 (bp)", "required": "marker 必填"},
            {"name": "value", "label": "遷移距離 (mm/px/Rf，無條帶填 0)", "required": "必填"},
            {"name": "biological_repeat_id", "label": "獨立生物重複 ID", "required": "必填"},
            {"name": "technical_repeat_id", "label": "技術重測 ID", "required": "必填"},
        ]

    def get_condition_fields(self) -> list[dict[str, Any]]:
        return [
            {"name": "gel_id", "label": "凝膠編號（不同片膠請換編號）", "type": "text", "default": "GEL-01", "group": "電泳膠圖與估算設定"},
            {"name": "gel_percent", "label": "瓊脂糖膠體濃度 (%)", "type": "number", "default": 1.5, "group": "電泳膠圖與估算設定"},
            {
                "name": "distance_unit",
                "label": "遷移距離單位",
                "type": "select",
                "options": ["mm", "px", "Rf (相對遷移率 0~1)"],
                "default": "mm",
                "group": "電泳膠圖與估算設定",
            },
            {
                "name": "calibration_mode",
                "label": "片段大小校正模式",
                "type": "select",
                "options": [
                    "局部兩點內插 (建議)",
                    "全段對數線性回歸",
                ],
                "default": "局部兩點內插 (建議)",
                "group": "電泳膠圖與估算設定",
            },
            {"name": "expected_bp", "label": "預期產物大小 (bp)", "type": "number", "default": 500, "group": "電泳膠圖與估算設定"},
            {"name": "size_tolerance_pct", "label": "大小容許誤差 (%)", "type": "number", "default": 10, "group": "電泳膠圖與估算設定"},
            {"name": "reaction_count", "label": "PCR 反應總管數（含 POS／NTC）", "type": "number", "default": 8, "group": "PCR 配液紀錄（選填，留作報告附錄）"},
            {"name": "per_tube_volume_ul", "label": "單管反應總體積 (µL)", "type": "number", "default": 25, "group": "PCR 配液紀錄（選填，留作報告附錄）"},
            {"name": "template_ul", "label": "單管模板體積 (µL)", "type": "number", "default": 2, "group": "PCR 配液紀錄（選填，留作報告附錄）"},
            {"name": "overage_factor", "label": "配液預留損耗倍率", "type": "number", "default": 1.1, "group": "PCR 配液紀錄（選填，留作報告附錄）"},
        ]

    def get_comparability_keys(self) -> dict[str, list[str]]:
        return {
            "must_match": ["gel_id"],
            "stratify_if_diff": ["gel_percent", "calibration_mode", "distance_unit"],
            "required_info": ["gel_id", "gel_percent"],
        }

    def load_demo_dataset(self) -> tuple[RunMetadata, list[ObservationRow]]:
        run_id = "DEMO-PCR-01"
        group_id = "Group_09"
        # Synthetic 1.5% agarose gel (distance mm vs bp): d = a - b*log10(bp)
        rows: list[ObservationRow] = [
            ObservationRow(run_id, group_id, "LAD-3000", "marker", "M0", "T1", 12.0, "mm", known_conc=3000.0, lane_id="L1"),
            ObservationRow(run_id, group_id, "LAD-1500", "marker", "M0", "T1", 18.0, "mm", known_conc=1500.0, lane_id="L1"),
            ObservationRow(run_id, group_id, "LAD-1000", "marker", "M0", "T1", 21.5, "mm", known_conc=1000.0, lane_id="L1"),
            ObservationRow(run_id, group_id, "LAD-500", "marker", "M0", "T1", 27.5, "mm", known_conc=500.0, lane_id="L1"),
            ObservationRow(run_id, group_id, "LAD-250", "marker", "M0", "T1", 33.5, "mm", known_conc=250.0, lane_id="L1"),
            ObservationRow(run_id, group_id, "LAD-100", "marker", "M0", "T1", 41.5, "mm", known_conc=100.0, lane_id="L1"),
            # Positive control (expected ~500 bp)
            ObservationRow(run_id, group_id, "POS-CTRL", "positive_ctrl", "C1", "T1", 27.4, "mm", lane_id="L2"),
            # Negative / No-template control (0 = no band)
            ObservationRow(run_id, group_id, "NTC-1", "negative_ctrl", "C0", "T1", 0.0, "mm", lane_id="L3"),
            # Unknown samples
            ObservationRow(run_id, group_id, "Sample-WT", "unknown", "Bio-1", "T1", 27.6, "mm", lane_id="L4"),
            ObservationRow(run_id, group_id, "Sample-Mut", "unknown", "Bio-2", "T1", 21.6, "mm", lane_id="L5"),
            # Primer-dimer / small artifact in L6
            ObservationRow(run_id, group_id, "Sample-Dimer", "unknown", "Bio-3", "T1", 40.8, "mm", lane_id="L6"),
        ]
        meta = RunMetadata(
            run_id=run_id,
            exp_id=self.exp_id,
            course_name="生物化學實驗",
            group_id=group_id,
            method_version="Endpoint PCR + Agarose Gel",
            conditions={
                "calibration_mode": "局部兩點內插 (建議)",
                "distance_unit": "mm",
                "expected_bp": 500,
                "size_tolerance_pct": 10,
                "reaction_count": 8,
                "per_tube_volume_ul": 25,
                "template_ul": 2,
                "overage_factor": 1.1,
                "gel_percent": 1.5,
                "gel_id": "GEL-01",
            },
            is_synthetic_demo=True,
        )
        return meta, rows

    def analyze(self, rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
        cond = metadata.conditions or {}
        calibration_mode = str(cond.get("calibration_mode", "局部兩點內插 (Local Bracketing，建議)"))
        dist_unit = str(cond.get("distance_unit", "mm"))
        expected_bp = float(cond.get("expected_bp", 500) or 0)
        tol_pct = float(cond.get("size_tolerance_pct", 10) or 10)

        reaction_count = int(cond.get("reaction_count", 8) or 8)
        per_tube_vol = float(cond.get("per_tube_volume_ul", 25.0) or 25.0)
        template_ul = float(cond.get("template_ul", 2.0) or 2.0)
        overage = float(cond.get("overage_factor", 1.1) or 1.1)

        flags: list[QualityFlag] = []

        # 1. Shared Master Mix calculation (single source of truth from core/prep/calculator.py)
        master_mix = calculate_pcr_master_mix(
            reaction_count=max(1, reaction_count),
            per_tube_volume_ul=per_tube_vol,
            template_ul=template_ul,
            overage_factor=overage,
        )

        # 2. Extract & validate Ladder markers
        markers = [r for r in rows if r.sample_role == "marker" and r.known_conc is not None and r.known_conc > 0]
        if len(markers) < 2:
            return AnalysisSummary(
                run_id=metadata.run_id,
                exp_id=self.exp_id,
                method_version=metadata.method_version,
                status="needs_info",
                missing_fields=["ladder_markers"],
                quality_flags=[
                    QualityFlag(
                        code="INSUFFICIENT_LADDER",
                        severity="blocker",
                        message="同膠 DNA Ladder 少於 2 個條帶，無法校正片段大小。",
                    )
                ],
                metrics={"master_mix_plan": master_mix.to_dict()},
            )

        # Sort markers by migration distance ascending
        markers_sorted = sorted(markers, key=lambda r: float(r.value))
        lad_dist = np.array([float(r.value) for r in markers_sorted], dtype=float)
        lad_bp = np.array([float(r.known_conc or 1.0) for r in markers_sorted], dtype=float)
        lad_log_bp = np.log10(lad_bp)

        # Check monotonicity (longer bp should migrate shorter distance)
        if np.any(np.diff(lad_bp) > 0):
            flags.append(
                QualityFlag(
                    code="LADDER_NON_MONOTONIC",
                    severity="warning",
                    message="Ladder 條帶遷移距離與 bp 大小未呈單調遞減，請核對條帶標記順序。",
                )
            )

        # Global log-linear regression for R² and optional global mode
        slope, intercept = np.polyfit(lad_dist, lad_log_bp, 1)
        pred_log = slope * lad_dist + intercept
        ss_res = float(np.sum((lad_log_bp - pred_log) ** 2))
        ss_tot = float(np.sum((lad_log_bp - np.mean(lad_log_bp)) ** 2))
        r_squared = round(1.0 - (ss_res / ss_tot), 4) if ss_tot > 1e-12 else 1.0

        use_local = "局部" in calibration_mode or "Local" in calibration_mode
        min_d, max_d = float(np.min(lad_dist)), float(np.max(lad_dist))

        def estimate_bp(dist: float) -> float | None:
            if dist < min_d or dist > max_d:
                return None
            if use_local:
                log_val = float(np.interp(dist, lad_dist, lad_log_bp))
            else:
                log_val = float(slope * dist + intercept)
            return round(10.0 ** log_val, 1)

        # 3. Analyze sample & control lanes
        lane_bands: dict[str, list[ObservationRow]] = defaultdict(list)
        sample_rows = [r for r in rows if r.sample_role != "marker"]
        for r in sample_rows:
            if r.value > 0:
                lane_bands[r.lane_id or r.sample_id].append(r)

        for lane_key, b_rows in lane_bands.items():
            if len(b_rows) > 1:
                flags.append(
                    QualityFlag(
                        code="MULTIPLE_BANDS_DETECTED",
                        severity="warning",
                        sample_id=b_rows[0].sample_id,
                        message=f"泳道 {lane_key} 出現 {len(b_rows)} 條條帶，可能存在非特異性擴增或引子二聚體。",
                    )
                )

        result_table: list[dict[str, Any]] = []
        plot_x: list[float] = []
        plot_y: list[float] = []
        plot_text: list[str] = []
        bio_ids = set()

        for r in sample_rows:
            if r.sample_role == "unknown":
                bio_ids.add(r.biological_repeat_id)

            has_band = r.value > 0
            est_bp: float | None = None
            note = "無條帶"

            if r.sample_role == "positive_ctrl" and not has_band:
                flags.append(
                    QualityFlag(
                        code="POS_CTRL_FAILED",
                        severity="blocker",
                        sample_id=r.sample_id,
                        message=f"陽性對照 {r.sample_id} 未見預期條帶，本次 PCR 擴增可能失敗！",
                    )
                )
                note = "陽性對照失敗 (無條帶)"
            elif r.sample_role == "positive_ctrl" and has_band:
                est_bp = estimate_bp(r.value)
                if est_bp is None:
                    flags.append(
                        QualityFlag(
                            code="OUT_OF_LADDER_RANGE",
                            severity="warning",
                            sample_id=r.sample_id,
                            message=f"陽性對照 {r.sample_id} 遷移距離 {r.value} {dist_unit} 超出 Ladder 範圍 [{min_d}, {max_d}]，無法核對預期大小。",
                        )
                    )
                    note = "陽性對照超出 Ladder 範圍"
                else:
                    plot_x.append(float(r.value))
                    plot_y.append(round(math.log10(est_bp), 4))
                    plot_text.append(f"{r.sample_id} ({est_bp:.0f} bp)")
                    if expected_bp > 0:
                        diff_pct = abs(est_bp - expected_bp) / expected_bp * 100.0
                        if diff_pct > tol_pct:
                            flags.append(
                                QualityFlag(
                                    code="POS_CTRL_SIZE_MISMATCH",
                                    severity="warning",
                                    sample_id=r.sample_id,
                                    message=f"陽性對照 {r.sample_id} 估算大小 {est_bp:.0f} bp 偏離預期 {expected_bp:.0f} bp（誤差 {diff_pct:.1f}% > ±{tol_pct:g}%），請核對引子與 Ladder。",
                                )
                            )
                            note = f"陽性對照偏離預期 ({diff_pct:.1f}%)"
                        else:
                            note = "陽性對照符合預期大小"
                    else:
                        note = "陽性對照已估算大小"
            elif r.sample_role == "negative_ctrl":
                if has_band:
                    est_bp = estimate_bp(r.value)
                    flags.append(
                        QualityFlag(
                            code="NTC_CONTAMINATION",
                            severity="blocker",
                            sample_id=r.sample_id,
                            message=f"無模板對照 (NTC) {r.sample_id} 出現條帶（約 {est_bp or '超出範圍'} bp），疑似試劑污染或引子二聚體！",
                        )
                    )
                    note = "NTC 出現條帶 (疑似污染)"
                else:
                    note = "正常 (無條帶)"
            elif has_band:
                est_bp = estimate_bp(r.value)
                if est_bp is None:
                    flags.append(
                        QualityFlag(
                            code="OUT_OF_LADDER_RANGE",
                            severity="warning",
                            sample_id=r.sample_id,
                            message=f"樣本 {r.sample_id} 遷移距離 {r.value} {dist_unit} 超出 Ladder 範圍 [{min_d}, {max_d}]，禁止外插估算 bp。",
                        )
                    )
                    note = "超出 Ladder 範圍 (不外插)"
                else:
                    plot_x.append(float(r.value))
                    plot_y.append(round(math.log10(est_bp), 4))
                    plot_text.append(f"{r.sample_id} ({est_bp:.0f} bp)")
                    if est_bp < 120:
                        flags.append(
                            QualityFlag(
                                code="PRIMER_DIMER_SUSPECTED",
                                severity="warning",
                                sample_id=r.sample_id,
                                message=f"樣本 {r.sample_id} 條帶約 {est_bp:.0f} bp（< 120 bp），疑似 Primer-Dimer（引子二聚體）。",
                            )
                        )
                        note = "疑似 Primer-Dimer"
                    elif expected_bp > 0:
                        diff_pct = abs(est_bp - expected_bp) / expected_bp * 100.0
                        if diff_pct <= tol_pct:
                            note = "符合預期大小"
                        else:
                            flags.append(
                                QualityFlag(
                                    code="SIZE_MISMATCH_EXPECTED",
                                    severity="info",
                                    sample_id=r.sample_id,
                                    message=f"樣本 {r.sample_id} 估算大小 {est_bp:.0f} bp 偏離預期 {expected_bp:.0f} bp（誤差 {diff_pct:.1f}% > ±{tol_pct:g}%），請確認是否為突變、剪接變異或非特異擴增。",
                                )
                            )
                            note = f"偏離預期 ({diff_pct:.1f}%)"
                    else:
                        note = "已估算大小"

            role_label_map = {
                "marker": "分子量標準",
                "unknown": "未知樣本",
                "positive_ctrl": "陽性對照",
                "negative_ctrl": "陰性對照 (NTC)",
                "reference": "參考組",
            }
            result_table.append(
                {
                    "lane_id": r.lane_id or "-",
                    "sample_id": r.sample_id,
                    "role": role_label_map.get(r.sample_role, r.sample_role),
                    "migration_distance": r.value,
                    "unit": dist_unit,
                    "estimated_bp": est_bp,
                    "assessment": note,
                }
            )

        # 4. Plotly payload (Ladder curve + Sample bands)
        grid_d = np.linspace(min_d, max_d, 50)
        if use_local:
            grid_log = np.interp(grid_d, lad_dist, lad_log_bp)
        else:
            grid_log = slope * grid_d + intercept

        traces: list[dict[str, Any]] = [
            {
                "x": [round(float(v), 3) for v in lad_dist],
                "y": [round(float(v), 4) for v in lad_log_bp],
                "mode": "markers",
                "name": "DNA Ladder 實測點",
                "text": [f"{r.sample_id} ({int(r.known_conc or 0)} bp)" for r in markers_sorted],
            },
            {
                "x": [round(float(v), 3) for v in grid_d],
                "y": [round(float(v), 4) for v in grid_log],
                "mode": "lines",
                "name": "局部內插校正線" if use_local else f"全段回歸線 (R²={r_squared:.4f})",
            },
        ]
        if plot_x:
            traces.append(
                {
                    "x": plot_x,
                    "y": plot_y,
                    "mode": "markers",
                    "name": "樣本／對照組條帶",
                    "marker": {"size": 11, "symbol": "diamond"},
                    "text": plot_text,
                }
            )

        layout = {
            "title": f"DNA 電泳校正曲線（{'局部內插' if use_local else f'全段回歸 R²={r_squared:.4f}'}）",
            "xaxis": {"title": f"遷移距離 ({dist_unit})"},
            "yaxis": {"title": "片段大小 log10(bp)"},
        }

        pos_rows = [r for r in sample_rows if r.sample_role == "positive_ctrl"]
        ntc_rows = [r for r in sample_rows if r.sample_role == "negative_ctrl"]
        if not pos_rows:
            pos_status = "未提供陽性對照"
        elif any(r.value <= 0 for r in pos_rows):
            pos_status = "異常（未見條帶）"
        else:
            pos_status = "正常（有亮帶）"

        if not ntc_rows:
            ntc_status = "未提供 NTC"
        elif any(r.value > 0 for r in ntc_rows):
            ntc_status = "異常（疑似污染）"
        else:
            ntc_status = "正常（無條帶）"

        return AnalysisSummary(
            run_id=metadata.run_id,
            exp_id=self.exp_id,
            method_version=metadata.method_version,
            status="ok",
            missing_fields=[],
            quality_flags=flags,
            metrics={
                "pos_ctrl_status": pos_status,
                "ntc_status": ntc_status,
                "calibration_mode": "local_bracketing" if use_local else "global_log_linear",
                "r_squared_global": r_squared,
                "ladder_range_bp": [float(np.min(lad_bp)), float(np.max(lad_bp))],
                "biological_n": len(bio_ids),
                "master_mix_plan": master_mix.to_dict(),
                "display_spec": {
                    "version": 1,
                    "metrics": {
                        "pos_ctrl_status": {"label": "陽性對照 (POS)"},
                        "ntc_status": {"label": "無模板對照 (NTC)"},
                        "r_squared_global": {"label": "Ladder 校正 R²", "precision": 4},
                        "biological_n": {"label": "獨立生物樣本數 (n)", "precision": 0},
                        "calibration_mode": {"label": "校正模式", "group": "detail"},
                        "ladder_range_bp": {"label": "同膠 Ladder 範圍 (bp)", "group": "detail"},
                        "master_mix_plan": {"label": "PCR Master Mix 配液試算明細", "group": "detail"},
                    },
                    "results": {
                        "lane_id": {"label": "泳道"},
                        "sample_id": {"label": "樣本／條帶編號"},
                        "role": {"label": "類型"},
                        "migration_distance": {"label": "遷移距離", "precision": 2},
                        "unit": {"label": "單位"},
                        "estimated_bp": {"label": "估算大小 (bp)", "precision": 1},
                        "assessment": {"label": "判讀結果"},
                    },
                },
            },
            result_table=result_table,
            plotly_payload={"traces": traces, "layout": layout},
            three_sentences=ThreeSentences(
                what_calculated=f"已完成 {len(result_table)} 個泳道之片段大小估算與 {reaction_count} 管 PCR 配液試算（獨立生物重複 n={len(bio_ids)}）。",
                based_on_what=f"依據同膠 {len(markers)} 個 Ladder 條帶（{'局部兩點內插' if use_local else f'全段對數回歸 R²={r_squared:.4f}'}）與對照組檢核。",
                what_cannot_claim="電泳條帶大小僅為片段長度估算，不可單憑單一條帶宣稱序列完全正確（需定序確認），亦不可將不同片凝膠的遷移距離直接混用比對。",
            ),
        )

    def get_diagnostic_rules(self) -> list[dict[str, Any]]:
        return [
            {
                "question_id": "PCR-Q1",
                "phenomenon": "目標泳道未見預期條帶（No Band）。",
                "causes": ["退火溫度（Ta）過高導致引子無法結合", "模板 DNA 濃度過低或含乙醇/酚等抑制劑", "聚合酶或 dNTP 失效"],
                "prompt": "同次電泳的「陽性對照組」是否有出現預期位置的清晰條帶？",
            },
            {
                "question_id": "PCR-Q2",
                "phenomenon": "無模板對照組（NTC）出現條帶。",
                "causes": ["試劑（水、Buffer 或 Primer）遭先前產物交叉污染", "低分子量處為 Primer-Dimer（引子二聚體）而非污染產物"],
                "prompt": "NTC 出現的條帶大小是否明顯小於 100 bp（接近膠體最底端模糊帶）？",
            },
            {
                "question_id": "PCR-Q3",
                "phenomenon": "目標條帶下方（< 100 bp）出現強烈模糊亮帶（Primer-Dimer）。",
                "causes": ["引子 3' 端互補形成二聚體", "引子濃度過高或室溫配液過久導致非特異性結合"],
                "prompt": "配製 PCR 反應液時是否全程置於冰上，並使用 Hot-Start 聚合酶？",
            },
            {
                "question_id": "PCR-Q4",
                "phenomenon": "單一泳道出現多條非預期大小的雜帶（Nonspecific Bands）。",
                "causes": ["退火溫度過低", "Mg2+ 濃度偏高或模板量過多", "循環數（Cycles）過多（> 35 圈）"],
                "prompt": "是否嘗試過提高退火溫度 2–5°C（或進行梯度 PCR）來提升專一性？",
            },
            {
                "question_id": "PCR-Q5",
                "phenomenon": "DNA Ladder 條帶黏在一起、解析度不足，無法區分目標大小。",
                "causes": ["瓊脂糖膠體濃度不適合目標片段大小（如小片段卻用 0.8% 低濃度膠）", "電泳時間過短或電壓過高導致發熱"],
                "prompt": "所使用的膠體百分比（%）是否符合該目標片段（bp）的建議分離範圍？",
            },
            {
                "question_id": "PCR-Q6",
                "phenomenon": "樣本條帶呈現嚴重拖尾（Smear）或卡在點樣孔。",
                "causes": ["模板 DNA（特別是基因組 DNA）上樣量過高或降解", "電泳緩衝液（TAE/TBE）過舊離子濃度異常"],
                "prompt": "點樣量或 PCR 產物上樣體積是否過大，且電泳槽緩衝液是否為新鮮配製？",
            },
        ]
