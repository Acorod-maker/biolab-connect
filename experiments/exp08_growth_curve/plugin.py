"""
實驗八：微生物生長曲線 (OD600) 卡帶實作
對應任務卡：TASKS.md -> 3-8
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


class Exp08GrowthCurvePlugin(BaseExperimentPlugin):
    exp_id = "exp08_growth_curve"
    card_number = 8
    title = "微生物生長曲線 (OD600)"
    category = "培養與分離"
    is_implemented = True

    one_line_principle = "以培養液濁度 OD600 追蹤微生物生長，於指數生長期求取比生長速率 μ 與倍增時間。"
    core_question = "菌株在特定培養條件下的指數生長期斜率 μ 與倍增時間是多少？"
    input_summary = "時間點 + OD600 讀值 + 培養基空白 + 高濁度稀釋倍數"
    output_summary = "ln(校正 OD600) 半對數生長圖 + μ 與倍增時間 + 高濁度警示"
    method_versions = ["OD600 Exponential Fit", "OD600 Manual Window"]

    def get_template_columns(self) -> list[dict[str, str]]:
        return [
            {"name": "time_min", "label": "培養時間", "required": "必填"},
            {"name": "sample_id", "label": "樣本／時間點編號", "required": "必填"},
            {"name": "sample_role", "label": "角色 (blank/unknown)", "required": "必填"},
            {"name": "value", "label": "OD600 讀值", "required": "必填"},
            {"name": "dilution_factor", "label": "高濁度稀釋倍數 (未稀釋填 1 或留空)", "required": "高濁度必填"},
            {"name": "biological_repeat_id", "label": "獨立培養瓶 ID", "required": "必填"},
            {"name": "technical_repeat_id", "label": "技術重測 ID", "required": "必填"},
        ]

    def get_condition_fields(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "exp_phase_mode",
                "label": "指數生長期選取方式",
                "type": "select",
                "options": ["自動偵測最大斜率區間", "手動指定時間區間"],
                "default": "自動偵測最大斜率區間",
            },
            {"name": "exp_start_time", "label": "手動區間起始時間", "type": "number", "default": 60},
            {"name": "exp_end_time", "label": "手動區間結束時間", "type": "number", "default": 210},
            {
                "name": "time_unit",
                "label": "時間單位",
                "type": "select",
                "options": ["min", "hr"],
                "default": "min",
            },
            {
                "name": "blank_handling",
                "label": "培養基空白處理",
                "type": "select",
                "options": ["系統扣除培養基空白", "儀器已預扣空白"],
                "default": "系統扣除培養基空白",
            },
            {
                "name": "path_length_mode",
                "label": "量測光徑／容器類型",
                "type": "select",
                "options": [
                    "1 cm 標準比色管 (線性上限 ~0.8)",
                    "96 孔盤 (~0.5 cm 光徑，線性上限 ~0.5)",
                ],
                "default": "1 cm 標準比色管 (線性上限 ~0.8)",
            },
            {"name": "od_saturation_limit", "label": "高濁度線性上限警示值", "type": "number", "default": 0.8},
            {"name": "strain", "label": "菌種名稱", "type": "text", "default": "E. coli DH5alpha"},
            {"name": "medium", "label": "培養基與溫度", "type": "text", "default": "LB, 37°C"},
        ]

    def get_comparability_keys(self) -> dict[str, list[str]]:
        return {
            "must_match": ["strain"],
            "stratify_if_diff": ["medium", "time_unit", "path_length_mode"],
            "required_info": ["strain", "medium"],
        }

    def load_demo_dataset(self) -> tuple[RunMetadata, list[ObservationRow]]:
        run_id = "DEMO-GROWTH-01"
        group_id = "Group_09"
        # Synthetic E. coli growth curve (doubling time ~30 min in exponential phase 60-180 min)
        rows: list[ObservationRow] = [
            ObservationRow(run_id, group_id, "BLK-LB", "blank", "B0", "T1", 0.045, "OD600", time_min=0.0),
            ObservationRow(run_id, group_id, "T-0", "unknown", "Flask-1", "T1", 0.095, "OD600", time_min=0.0, dilution_factor=1.0),
            ObservationRow(run_id, group_id, "T-30", "unknown", "Flask-1", "T1", 0.115, "OD600", time_min=30.0, dilution_factor=1.0),
            ObservationRow(run_id, group_id, "T-60", "unknown", "Flask-1", "T1", 0.185, "OD600", time_min=60.0, dilution_factor=1.0),
            ObservationRow(run_id, group_id, "T-90", "unknown", "Flask-1", "T1", 0.325, "OD600", time_min=90.0, dilution_factor=1.0),
            ObservationRow(run_id, group_id, "T-120", "unknown", "Flask-1", "T1", 0.605, "OD600", time_min=120.0, dilution_factor=1.0),
            # Diluted at 150 & 180 min (measured OD * dilution_factor)
            ObservationRow(run_id, group_id, "T-150", "unknown", "Flask-1", "T1", 0.325, "OD600", time_min=150.0, dilution_factor=4.0),
            ObservationRow(run_id, group_id, "T-180", "unknown", "Flask-1", "T1", 0.560, "OD600", time_min=180.0, dilution_factor=4.0),
            # Stationary / undiluted high OD example
            ObservationRow(run_id, group_id, "T-240", "unknown", "Flask-1", "T1", 1.150, "OD600", time_min=240.0, dilution_factor=1.0),
        ]
        meta = RunMetadata(
            run_id=run_id,
            exp_id=self.exp_id,
            course_name="生物化學實驗",
            group_id=group_id,
            method_version="OD600 Exponential Fit",
            conditions={
                "exp_phase_mode": "自動偵測最大斜率區間",
                "exp_start_time": 60,
                "exp_end_time": 180,
                "time_unit": "min",
                "blank_handling": "系統扣除培養基空白",
                "path_length_mode": "1 cm 標準比色管 (線性上限 ~0.8)",
                "od_saturation_limit": 0.8,
                "strain": "E. coli DH5alpha",
                "medium": "LB, 37°C",
            },
            is_synthetic_demo=True,
        )
        return meta, rows

    def analyze(self, rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
        cond = metadata.conditions or {}
        phase_mode = str(cond.get("exp_phase_mode", "自動偵測最大斜率區間"))
        start_t = float(cond.get("exp_start_time", 60.0) or 0.0)
        end_t = float(cond.get("exp_end_time", 210.0) or 210.0)
        time_unit = str(cond.get("time_unit", "min"))
        blank_handling = str(cond.get("blank_handling", "系統扣除培養基空白"))
        path_length_mode = str(cond.get("path_length_mode", "1 cm 標準比色管 (線性上限 ~0.8)"))
        od_sat = float(cond.get("od_saturation_limit", 0.8) or 0.8)
        is_plate_mode = "96 孔盤" in path_length_mode
        effective_od_sat = min(od_sat, 0.5) if is_plate_mode else od_sat

        flags: list[QualityFlag] = []
        if is_plate_mode:
            flags.append(
                QualityFlag(
                    code="PATH_LENGTH_PLATE_NOTE",
                    severity="info",
                    message=f"目前為 96 孔盤模式（光徑約 0.5 cm），已採用較保守之線性上限 {effective_od_sat:g}；不可直接與 1 cm 比色管 OD600 數值合併比較。",
                )
            )

        blanks = [r.value for r in rows if r.sample_role == "blank"]
        blank_mean = float(np.mean(blanks)) if (blanks and blank_handling == "系統扣除培養基空白") else 0.0
        if blanks and float(np.mean(blanks)) > 0.12:
            flags.append(
                QualityFlag(
                    code="MEDIUM_CONTAMINATION_SUSPECTED",
                    severity="warning",
                    message=f"培養基空白 OD600 偏高（{np.mean(blanks):.3f} > 0.12），請確認空白培養基是否污染或未混勻。",
                )
            )

        samples = [r for r in rows if r.sample_role != "blank" and r.time_min is not None]
        if len(samples) < 3:
            return AnalysisSummary(
                run_id=metadata.run_id,
                exp_id=self.exp_id,
                method_version=metadata.method_version,
                status="needs_info",
                missing_fields=["time_series_od600"],
                quality_flags=[QualityFlag(code="INSUFFICIENT_TIMEPOINTS", severity="blocker", message="有效時間點少於 3 點，無法計算生長速率。")],
            )

        def _convert_time(row: ObservationRow) -> float:
            raw_t = float(row.time_min or 0.0)
            row_tunit = str(row.extra.get("time_unit", "")).strip().lower()
            if time_unit == "hr" and row_tunit == "min":
                return round(raw_t / 60.0, 4)
            if time_unit == "min" and row_tunit == "hr":
                return round(raw_t * 60.0, 4)
            return raw_t

        samples_sorted = sorted(samples, key=_convert_time)
        result_table: list[dict[str, Any]] = []
        time_to_ln_all: dict[float, list[float]] = defaultdict(list)
        time_to_ln_clean: dict[float, list[float]] = defaultdict(list)

        valid_t: list[float] = []
        valid_ln: list[float] = []
        valid_text: list[str] = []
        warn_t: list[float] = []
        warn_ln: list[float] = []
        warn_text: list[str] = []
        bio_ids = set()

        for r in samples_sorted:
            bio_ids.add(r.biological_repeat_id)
            t = _convert_time(r)
            dil = float(r.dilution_factor) if (r.dilution_factor is not None and r.dilution_factor > 0) else 1.0
            undiluted_high = r.value > effective_od_sat and dil <= 1.0

            if undiluted_high:
                flags.append(
                    QualityFlag(
                        code="HIGH_OD_UNDILUTED",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"時間點 {t:g} {time_unit}（{r.sample_id}）原始 OD={r.value:.3f} 超過線性上限 {effective_od_sat:g} 且未稀釋，已保留並標記紅框，自動擬合時不納入此飽和點。",
                    )
                )

            corr_od = (float(r.value) - blank_mean) * dil
            ln_od: float | None = None
            if corr_od <= 0:
                flags.append(
                    QualityFlag(
                        code="NON_POSITIVE_OD",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"樣本 {r.sample_id} 扣空白後 OD ≤ 0，無法取自然對數。",
                    )
                )
            else:
                ln_od = round(math.log(corr_od), 4)
                time_to_ln_all[t].append(ln_od)
                if undiluted_high:
                    warn_t.append(t)
                    warn_ln.append(ln_od)
                    warn_text.append(f"{r.sample_id} (未稀釋高濁度)")
                else:
                    time_to_ln_clean[t].append(ln_od)
                    valid_t.append(t)
                    valid_ln.append(ln_od)
                    valid_text.append(f"{r.sample_id} (校正OD={corr_od:.3f})")

            result_table.append(
                {
                    f"時間 ({time_unit})": t,
                    "樣本編號": r.sample_id,
                    "原始 OD600": round(r.value, 3),
                    "稀釋倍數": dil,
                    "校正後 OD600": round(corr_od, 4),
                    "ln(校正 OD)": ln_od,
                    "濁度狀態": "高濁度未稀釋警示" if undiluted_high else "正常",
                }
            )

        # Fit exponential phase on mean ln(OD) per time point (exclude saturated undiluted points in auto mode)
        fit_map = time_to_ln_clean if (len(time_to_ln_clean) >= 3 and "手動" not in phase_mode) else time_to_ln_all
        unique_t = sorted(fit_map.keys())
        mean_ln = [float(np.mean(fit_map[t])) for t in unique_t]

        fit_t = np.array(unique_t, dtype=float)
        fit_y = np.array(mean_ln, dtype=float)

        if "手動" in phase_mode:
            mask = (fit_t >= start_t) & (fit_t <= end_t)
            if np.sum(mask) >= 2:
                sel_t, sel_y = fit_t[mask], fit_y[mask]
            else:
                sel_t, sel_y = fit_t, fit_y
                flags.append(
                    QualityFlag(
                        code="MANUAL_WINDOW_TOO_SMALL",
                        severity="warning",
                        message="手動指定時間區間內有效點少於 2 點，已改用全段時間計算。",
                    )
                )
        else:
            # Sliding window of size 4 (or 3) skipping flat lag-phase start points
            win = 4 if len(fit_t) >= 5 else min(3, len(fit_t))
            best_score = -1e9
            sel_t, sel_y = fit_t, fit_y
            for i in range(0, len(fit_t) - win + 1):
                wt = fit_t[i : i + win]
                wy = fit_y[i : i + win]
                m, b = np.polyfit(wt, wy, 1)
                pred = m * wt + b
                ss_res = float(np.sum((wy - pred) ** 2))
                ss_tot = float(np.sum((wy - np.mean(wy)) ** 2))
                r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 1e-12 else 0.0
                if m > 0 and r2 >= 0.90:
                    first_dt = float(wt[1] - wt[0])
                    first_slope = float(wy[1] - wy[0]) / first_dt if first_dt > 1e-9 else float(m)
                    lag_penalty = 0.65 if first_slope < 0.7 * float(m) else 1.0
                    # Prefer steeper exponential windows with high linearity and later (post-lag) alignment on exact ties
                    score = float(m) * (r2 ** 3) * lag_penalty + i * 1e-6
                    if score > best_score:
                        best_score = score
                        sel_t, sel_y = wt, wy

        mu, intercept = np.polyfit(sel_t, sel_y, 1)
        mu = float(mu)
        pred_sel = mu * sel_t + float(intercept)
        ss_res = float(np.sum((sel_y - pred_sel) ** 2))
        ss_tot = float(np.sum((sel_y - np.mean(sel_y)) ** 2))
        r_squared = round(1.0 - (ss_res / ss_tot), 4) if ss_tot > 1e-12 else 1.0
        doubling_time = round(math.log(2.0) / mu, 2) if mu > 1e-9 else None

        traces: list[dict[str, Any]] = []
        if valid_t:
            traces.append(
                {
                    "x": valid_t,
                    "y": valid_ln,
                    "mode": "markers",
                    "name": "ln(校正 OD600)",
                    "marker": {"size": 10},
                    "text": valid_text,
                }
            )
        if warn_t:
            traces.append(
                {
                    "x": warn_t,
                    "y": warn_ln,
                    "mode": "markers",
                    "name": "高濁度未稀釋警示點",
                    "marker": {"size": 13, "color": "rgba(220,38,38,0.2)", "line": {"color": "#dc2626", "width": 2.5}},
                    "text": warn_text,
                }
            )
        if len(sel_t) >= 2:
            traces.append(
                {
                    "x": [float(sel_t[0]), float(sel_t[-1])],
                    "y": [round(float(mu * sel_t[0] + intercept), 4), round(float(mu * sel_t[-1] + intercept), 4)],
                    "mode": "lines",
                    "name": f"指數生長期擬合 (μ={mu:.4f}/{time_unit}, R²={r_squared:.3f})",
                }
            )

        td_text = f"{doubling_time:.2f} {time_unit}" if doubling_time is not None else "無法計算 (斜率 ≤ 0)"
        return AnalysisSummary(
            run_id=metadata.run_id,
            exp_id=self.exp_id,
            method_version=metadata.method_version,
            status="ok",
            missing_fields=[],
            quality_flags=flags,
            metrics={
                "growth_rate_mu": round(mu, 5),
                "time_unit": time_unit,
                "doubling_time": doubling_time,
                "r_squared": r_squared,
                "exp_window": [float(sel_t[0]), float(sel_t[-1])],
                "biological_n": len(bio_ids),
                "display_spec": {
                    "version": 1,
                    "metrics": {
                        "growth_rate_mu": {"label": "比生長速率 μ", "precision": 5},
                        "doubling_time": {"label": "倍增時間 (td)", "unit_from": "time_unit", "precision": 2},
                        "r_squared": {"label": "指數期線性 R²", "precision": 4},
                        "biological_n": {"label": "獨立培養瓶數 (n)", "precision": 0},
                        "time_unit": {"label": "時間單位", "group": "detail"},
                        "exp_window": {"label": "指數生長期時間區間", "group": "detail"},
                    },
                },
            },
            result_table=result_table,
            plotly_payload={
                "traces": traces,
                "layout": {
                    "title": f"微生物半對數生長曲線（倍增時間 td = {td_text}）",
                    "xaxis": {"title": f"時間 ({time_unit})"},
                    "yaxis": {"title": "ln(校正後 OD600)"},
                },
            },
            three_sentences=ThreeSentences(
                what_calculated=f"已求得指數生長期比生長速率 μ={mu:.4f} /{time_unit}，倍增時間為 {td_text}（R²={r_squared:.3f}）。",
                based_on_what=f"依據時間區間 {sel_t[0]:g}–{sel_t[-1]:g} {time_unit} 之校正後 OD600（獨立培養瓶 n={len(bio_ids)}）。",
                what_cannot_claim="OD600 僅反映總濁度（包含死菌），無法單憑 OD600 區分活菌數，且高濁度未稀釋點位可能低估真實生長速率。",
            ),
        )

    def get_diagnostic_rules(self) -> list[dict[str, Any]]:
        return [
            {
                "question_id": "GRW-Q1",
                "phenomenon": "後期高濁度讀值趨平，需區分真實穩定期或分光光度計飽和。",
                "causes": ["OD600 超過 0.8–1.0 時超出比爾定律線性範圍", "未先稀釋量測導致曲線提早假性趨平"],
                "prompt": "高濁度時間點（OD > 0.8）是否有先以新鮮培養基稀釋後再測，並填寫稀釋倍數？",
            },
            {
                "question_id": "GRW-Q2",
                "phenomenon": "遲滯期（Lag Phase）異常延長，遲遲未進入指數期。",
                "causes": ["接種前菌種處於死滅期或冰箱保存過久", "培養基含有抗生素或溫度未達最適生長溫度"],
                "prompt": "接種前是否先進行過夜活化培養（Overnight Culture），並確認培養箱溫度與轉速？",
            },
            {
                "question_id": "GRW-Q3",
                "phenomenon": "培養基空白組（Blank）OD600 明顯偏高（> 0.12）。",
                "causes": ["無菌操作過程導致空白培養基污染", "比色管刮傷或未擦拭指紋氣泡"],
                "prompt": "空白對照管在肉眼觀察下是否已經出現輕微混濁？",
            },
            {
                "question_id": "GRW-Q4",
                "phenomenon": "倍增時間比文獻標準明顯偏長（生長緩慢）。",
                "causes": ["培養瓶液體體積過多導致溶氧不足", "搖床轉速過低使菌體沉澱"],
                "prompt": "三角瓶內的培養液體積是否控制在瓶容積的 1/5 以下以確保充足溶氧？",
            },
            {
                "question_id": "GRW-Q5",
                "phenomenon": "不同時間點的校正 OD 出現突發性暴衝或驟降。",
                "causes": ["稀釋倍數漏乘或寫反", "取樣前未將沉澱菌體充分震盪混勻"],
                "prompt": "異常跳動的時間點是否有核對當時的稀釋倍數紀錄？",
            },
            {
                "question_id": "GRW-Q6",
                "phenomenon": "0 分鐘起始點扣空白後出現負值。",
                "causes": ["剛接種時菌量極低且空白管與樣本管比色皿透光度微幅差異"],
                "prompt": "是否使用同一支或經過配對校正的比色皿量測空白與樣本？",
            },
        ]
