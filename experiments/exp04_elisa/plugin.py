"""
實驗四：ELISA（抗體辨識與定量）卡帶實作
對應任務卡：TASKS.md -> 3-4
參考文獻：Thermo Fisher Scientific / Abcam / BosterBio ELISA Troubleshooting Guides
"""

from __future__ import annotations

import math
import re
import warnings
from collections import defaultdict
from typing import Any

import numpy as np
from scipy.optimize import OptimizeWarning, curve_fit

from contracts.base_experiment import BaseExperimentPlugin
from contracts.schemas import (
    AnalysisSummary,
    ObservationRow,
    QualityFlag,
    RunMetadata,
    ThreeSentences,
)

WELL_RE = re.compile(r"^([A-Ha-h])\s*0?(\d{1,2})$")


def _four_pl(x: np.ndarray, a: float, b: float, c: float, d: float) -> np.ndarray:
    """四參數對數曲線 (4PL): y = D + (A - D) / (1 + (x / C)^B)。"""
    x_safe = np.maximum(x, 1e-12)
    c_safe = max(float(c), 1e-12)
    ratio = np.power(x_safe / c_safe, b)
    return d + (a - d) / (1.0 + ratio)


def _invert_four_pl(y: float, a: float, b: float, c: float, d: float) -> float | None:
    """由 4PL 反推濃度 x；若落於漸近線外或無實數解則回傳 None。"""
    low, high = (min(a, d), max(a, d))
    if y <= low or y >= high or abs(y - d) < 1e-12 or abs(a - y) < 1e-12:
        return None
    term = (a - d) / (y - d) - 1.0
    if term <= 0 or abs(b) < 1e-9:
        return None
    try:
        return float(c * (term ** (1.0 / b)))
    except (OverflowError, ValueError, ZeroDivisionError):
        return None


def _parse_well(well_pos: str | None) -> tuple[int, int, bool] | None:
    """解析 96 孔盤孔位 (如 A1 -> row=0, col=0, is_edge=True)。"""
    if not well_pos:
        return None
    m = WELL_RE.match(well_pos.strip())
    if not m:
        return None
    row_idx = ord(m.group(1).upper()) - ord("A")
    col_idx = int(m.group(2)) - 1
    if not (0 <= row_idx < 8 and 0 <= col_idx < 12):
        return None
    is_edge = row_idx in (0, 7) or col_idx in (0, 11)
    return row_idx, col_idx, is_edge


class Exp04ElisaPlugin(BaseExperimentPlugin):
    exp_id = "exp04_elisa"
    card_number = 4
    title = "ELISA（抗體辨識與定量）"
    category = "分子檢測"
    is_implemented = True

    one_line_principle = "利用抗體專一辨識特定分子並轉為顏色訊號，以 4PL S 型曲線或對數線性模型推估未知樣本濃度。"
    core_question = "未知樣本的抗原／抗體濃度是多少？孔盤背景與邊緣效應是否異常？"
    input_summary = "孔位(選填) + 標準濃度 + 吸光值 + 稀釋倍數 + 生物/技術重複 ID"
    output_summary = "4PL/線性標準曲線 + 96孔盤熱圖(有孔位時) + 濃度與品質表"
    method_versions = [
        "Sandwich ELISA (4PL)",
        "Competitive ELISA (4PL)",
        "Indirect ELISA (Semi-Quant)",
    ]

    def get_template_columns(self) -> list[dict[str, str]]:
        return [
            {"name": "sample_id", "label": "樣本編號", "required": "必填"},
            {"name": "sample_role", "label": "角色 (blank/standard/unknown/positive_ctrl/negative_ctrl)", "required": "必填"},
            {"name": "known_conc", "label": "標準品濃度 (ng/mL)", "required": "標準品必填"},
            {"name": "value", "label": "吸光值 (OD450)", "required": "必填"},
            {"name": "dilution_factor", "label": "稀釋倍數", "required": "回推原液必填"},
            {"name": "well_pos", "label": "96 孔盤孔位 (如 A1，選填)", "required": "熱圖必填"},
            {"name": "biological_repeat_id", "label": "獨立生物重複 ID", "required": "必填"},
            {"name": "technical_repeat_id", "label": "技術重測 ID", "required": "必填"},
        ]

    def get_condition_fields(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "assay_type",
                "label": "ELISA 定量模式",
                "type": "select",
                "options": [
                    "Sandwich (正相關)",
                    "Competitive (競爭法，反相關)",
                    "Indirect (半定量比較)",
                ],
                "default": "Sandwich (正相關)",
            },
            {
                "name": "curve_model",
                "label": "標準曲線擬合模型",
                "type": "select",
                "options": [
                    "4PL S 型曲線 (標準建議)",
                    "半對數線性 (標準點較少時)",
                    "直線回歸",
                ],
                "default": "4PL S 型曲線 (標準建議)",
            },
            {
                "name": "blank_handling",
                "label": "空白對照處理",
                "type": "select",
                "options": ["系統扣除空白均值", "儀器已預扣空白"],
                "default": "系統扣除空白均值",
            },
            {
                "name": "cv_threshold_pct",
                "label": "技術重複 CV% 警示門檻",
                "type": "number",
                "default": 15,
            },
            {"name": "kit_lot", "label": "試劑盒批次", "type": "text", "default": "KIT-2026A"},
            {"name": "wavelength_nm", "label": "量測波長 (nm)", "type": "number", "default": 450},
        ]

    def get_comparability_keys(self) -> dict[str, list[str]]:
        return {
            "must_match": ["assay_type"],
            "stratify_if_diff": ["kit_lot", "wavelength_nm", "curve_model"],
            "required_info": ["kit_lot", "wavelength_nm"],
        }

    def load_demo_dataset(self) -> tuple[RunMetadata, list[ObservationRow]]:
        run_id = "DEMO-ELISA-01"
        group_id = "Group_09"
        rows: list[ObservationRow] = [
            # Blank wells
            ObservationRow(run_id, group_id, "BLK-1", "blank", "B0", "T1", 0.052, "OD450", well_pos="A1"),
            ObservationRow(run_id, group_id, "BLK-2", "blank", "B0", "T2", 0.058, "OD450", well_pos="A2"),
            # Standards (Sandwich 4PL synthetic curve: A~0.02, D~2.45, C~12, B~1.15)
            ObservationRow(run_id, group_id, "STD-0.5", "standard", "S1", "T1", 0.112, "OD450", known_conc=0.5, well_pos="B2"),
            ObservationRow(run_id, group_id, "STD-0.5", "standard", "S1", "T2", 0.118, "OD450", known_conc=0.5, well_pos="B3"),
            ObservationRow(run_id, group_id, "STD-2", "standard", "S2", "T1", 0.325, "OD450", known_conc=2.0, well_pos="C2"),
            ObservationRow(run_id, group_id, "STD-2", "standard", "S2", "T2", 0.335, "OD450", known_conc=2.0, well_pos="C3"),
            ObservationRow(run_id, group_id, "STD-8", "standard", "S3", "T1", 0.985, "OD450", known_conc=8.0, well_pos="D2"),
            ObservationRow(run_id, group_id, "STD-8", "standard", "S3", "T2", 1.005, "OD450", known_conc=8.0, well_pos="D3"),
            ObservationRow(run_id, group_id, "STD-25", "standard", "S4", "T1", 1.790, "OD450", known_conc=25.0, well_pos="E2"),
            ObservationRow(run_id, group_id, "STD-25", "standard", "S4", "T2", 1.810, "OD450", known_conc=25.0, well_pos="E3"),
            ObservationRow(run_id, group_id, "STD-100", "standard", "S5", "T1", 2.310, "OD450", known_conc=100.0, well_pos="F2"),
            ObservationRow(run_id, group_id, "STD-100", "standard", "S5", "T2", 2.330, "OD450", known_conc=100.0, well_pos="F3"),
            # Unknown biological samples with technical duplicates
            ObservationRow(run_id, group_id, "UNK-Ctrl", "unknown", "Bio-1", "T1", 0.610, "OD450", dilution_factor=10.0, well_pos="B5"),
            ObservationRow(run_id, group_id, "UNK-Ctrl", "unknown", "Bio-1", "T2", 0.628, "OD450", dilution_factor=10.0, well_pos="B6"),
            ObservationRow(run_id, group_id, "UNK-Treat", "unknown", "Bio-2", "T1", 1.440, "OD450", dilution_factor=10.0, well_pos="C5"),
            ObservationRow(run_id, group_id, "UNK-Treat", "unknown", "Bio-2", "T2", 1.465, "OD450", dilution_factor=10.0, well_pos="C6"),
            # Out-of-range high sample (retained, not extrapolated)
            ObservationRow(run_id, group_id, "UNK-High", "unknown", "Bio-3", "T1", 2.680, "OD450", dilution_factor=10.0, well_pos="D5"),
        ]
        meta = RunMetadata(
            run_id=run_id,
            exp_id=self.exp_id,
            course_name="生物化學實驗",
            group_id=group_id,
            method_version="Sandwich ELISA (4PL)",
            conditions={
                "assay_type": "Sandwich (正相關)",
                "curve_model": "4PL S 型曲線 (標準建議)",
                "blank_handling": "系統扣除空白均值",
                "cv_threshold_pct": 15,
                "kit_lot": "KIT-2026A",
                "wavelength_nm": 450,
            },
            is_synthetic_demo=True,
        )
        return meta, rows

    def analyze(self, rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
        cond = metadata.conditions or {}
        assay_type = str(cond.get("assay_type", "Sandwich (正相關)"))
        curve_model = str(cond.get("curve_model", "4PL (四參數對數曲線)"))
        blank_handling = str(cond.get("blank_handling", "系統扣除空白均值"))
        cv_threshold = float(cond.get("cv_threshold_pct", 15.0) or 15.0)
        is_competitive = "Competitive" in assay_type or "競爭" in assay_type

        flags: list[QualityFlag] = []
        missing_fields: list[str] = []

        # 1. Blank handling
        blanks = [r.value for r in rows if r.sample_role == "blank"]
        blank_mean = float(np.mean(blanks)) if (blanks and blank_handling == "系統扣除空白均值") else 0.0
        if blanks and float(np.mean(blanks)) > 0.25:
            flags.append(
                QualityFlag(
                    code="HIGH_BACKGROUND",
                    severity="warning",
                    message=f"空白對照均值偏高（OD={np.mean(blanks):.3f} > 0.25），可能存在洗滌不完全或顯色過度。",
                )
            )

        # 2. Extract standards
        stds = [r for r in rows if r.sample_role == "standard" and r.known_conc is not None]
        if len(stds) < 2:
            return AnalysisSummary(
                run_id=metadata.run_id,
                exp_id=self.exp_id,
                method_version=metadata.method_version,
                status="needs_info",
                missing_fields=["standard_curve_points"],
                quality_flags=[
                    QualityFlag(
                        code="INSUFFICIENT_STANDARDS",
                        severity="blocker",
                        message="標準品數據少於 2 點，無法建立 ELISA 標準曲線。",
                    )
                ],
            )

        std_x = np.array([float(r.known_conc or 0.0) for r in stds], dtype=float)
        std_y = np.array([float(r.value - blank_mean) for r in stds], dtype=float)
        unique_conc = np.unique(std_x)

        # Fit selected model with graceful fallback
        active_model = curve_model
        fit_params: dict[str, Any] = {}
        predict_y = None
        invert_x = None

        if curve_model.startswith("4PL"):
            if len(unique_conc) >= 4 and np.all(std_x > 0):
                try:
                    y_min, y_max = float(np.min(std_y)), float(np.max(std_y))
                    a0 = y_max if is_competitive else y_min
                    d0 = y_min if is_competitive else y_max
                    b0 = 1.0 if is_competitive else -1.0
                    c0 = float(np.median(unique_conc))
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", OptimizeWarning)
                        popt, _ = curve_fit(
                            _four_pl,
                            std_x,
                            std_y,
                            p0=[a0, b0, c0, d0],
                            bounds=([-np.inf, -10.0, 1e-9, -np.inf], [np.inf, 10.0, np.inf, np.inf]),
                            maxfev=10000,
                        )
                    a_fit, b_fit, c_fit, d_fit = [float(v) for v in popt]
                    fit_params = {"A": a_fit, "B": b_fit, "C": c_fit, "D": d_fit}
                    predict_y = lambda xv: _four_pl(np.asarray(xv, dtype=float), a_fit, b_fit, c_fit, d_fit)
                    invert_x = lambda yv: _invert_four_pl(yv, a_fit, b_fit, c_fit, d_fit)
                except Exception:
                    active_model = "Log-Linear (半對數線性)"
                    flags.append(
                        QualityFlag(
                            code="CURVE_FALLBACK",
                            severity="warning",
                            message="4PL 非線性擬合未收斂，已自動切換為 Log-Linear 半對數線性模型。",
                        )
                    )
            else:
                active_model = "Log-Linear (半對數線性)"
                flags.append(
                    QualityFlag(
                        code="CURVE_FALLBACK",
                        severity="warning",
                        message="有效標準品濃度梯度少於 4 組或含 0 濃度，4PL 已自動切換為 Log-Linear／Linear 模型。",
                    )
                )

        if active_model.startswith("Log-Linear") and predict_y is None:
            pos_mask = std_x > 0
            if np.sum(pos_mask) >= 2 and len(np.unique(std_x[pos_mask])) >= 2:
                lx = np.log10(std_x[pos_mask])
                slope, intercept = np.polyfit(lx, std_y[pos_mask], 1)
                fit_params = {"slope": float(slope), "intercept": float(intercept)}
                predict_y = lambda xv: slope * np.log10(np.maximum(np.asarray(xv, dtype=float), 1e-12)) + intercept
                invert_x = lambda yv: (10 ** ((yv - intercept) / slope)) if abs(slope) > 1e-12 else None
            else:
                active_model = "Linear (線性回歸)"

        if active_model.startswith("Linear") or predict_y is None:
            active_model = "Linear (線性回歸)"
            slope, intercept = np.polyfit(std_x, std_y, 1)
            fit_params = {"slope": float(slope), "intercept": float(intercept)}
            predict_y = lambda xv: slope * np.asarray(xv, dtype=float) + intercept
            invert_x = lambda yv: ((yv - intercept) / slope) if abs(slope) > 1e-12 else None

        # R² and standard outlier check (retain outliers, never delete!)
        y_hat = np.asarray(predict_y(std_x), dtype=float)
        residuals = std_y - y_hat
        ss_res = float(np.sum(residuals ** 2))
        ss_tot = float(np.sum((std_y - np.mean(std_y)) ** 2))
        r_squared = round(1.0 - (ss_res / ss_tot), 4) if ss_tot > 1e-12 else 1.0
        res_std = float(np.std(residuals)) if len(residuals) > 2 else 0.0

        outlier_std_x: list[float] = []
        outlier_std_y: list[float] = []
        outlier_std_text: list[str] = []
        for idx, r in enumerate(stds):
            if res_std > 1e-6 and abs(residuals[idx]) > 2.5 * res_std:
                outlier_std_x.append(float(std_x[idx]))
                outlier_std_y.append(float(std_y[idx]))
                outlier_std_text.append(r.sample_id)
                flags.append(
                    QualityFlag(
                        code="OUTLIER_RETAINED",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"標準品 {r.sample_id} (濃度 {r.known_conc}) 殘差偏離較大，已保留於圖表並紅框標記。",
                    )
                )

        # Valid standard range
        std_y_min = float(np.min(std_y))
        std_y_max = float(np.max(std_y))

        # 3. Group unknown & control samples by (sample_id, biological_repeat_id)
        target_rows = [r for r in rows if r.sample_role in ("unknown", "positive_ctrl", "negative_ctrl")]
        grouped: dict[tuple[str, str], list[ObservationRow]] = defaultdict(list)
        for r in target_rows:
            grouped[(r.sample_id, r.biological_repeat_id)].append(r)

        result_table: list[dict[str, Any]] = []
        unk_plot_x: list[float] = []
        unk_plot_y: list[float] = []
        unk_plot_text: list[str] = []
        bio_ids = set()

        for (sample_id, bio_id), grp_rows in grouped.items():
            if grp_rows[0].sample_role == "unknown":
                bio_ids.add(bio_id)
            net_ods = [float(r.value - blank_mean) for r in grp_rows]
            mean_net_od = float(np.mean(net_ods))
            sd_net_od = float(np.std(net_ods, ddof=1)) if len(net_ods) > 1 else 0.0
            cv_pct = (sd_net_od / abs(mean_net_od) * 100.0) if (len(net_ods) > 1 and abs(mean_net_od) > 1e-9) else 0.0

            if len(net_ods) > 1 and cv_pct > cv_threshold:
                flags.append(
                    QualityFlag(
                        code="HIGH_TECH_CV",
                        severity="warning",
                        sample_id=sample_id,
                        message=f"樣本 {sample_id} 技術重複 CV={cv_pct:.1f}% 超過門檻 {cv_threshold:.0f}%，建議檢查移液誤差或孔內氣泡。",
                    )
                )

            in_range = std_y_min <= mean_net_od <= std_y_max
            est_conc: float | None = None
            if not in_range:
                flags.append(
                    QualityFlag(
                        code="OUT_OF_RANGE",
                        severity="warning",
                        sample_id=sample_id,
                        message=f"樣本 {sample_id} 淨吸光值 ({mean_net_od:.3f}) 超出標準曲線有效範圍 [{std_y_min:.3f}, {std_y_max:.3f}]，不強行外插計算。",
                    )
                )
            else:
                raw_est = invert_x(mean_net_od)
                if raw_est is None or raw_est < 0 or math.isnan(raw_est):
                    flags.append(
                        QualityFlag(
                            code="OUT_OF_RANGE",
                            severity="warning",
                            sample_id=sample_id,
                            message=f"樣本 {sample_id} 落於 4PL 曲線平台漸近線外，無法可靠反推濃度。",
                        )
                    )
                else:
                    est_conc = round(float(raw_est), 3)
                    unk_plot_x.append(est_conc)
                    unk_plot_y.append(round(mean_net_od, 4))
                    unk_plot_text.append(sample_id)

            dil = grp_rows[0].dilution_factor
            stock_conc: float | None = None
            if est_conc is not None:
                if dil is None:
                    missing_fields.append("dilution_factor")
                    flags.append(
                        QualityFlag(
                            code="MISSING_DILUTION",
                            severity="warning",
                            sample_id=sample_id,
                            message=f"樣本 {sample_id} 缺少稀釋倍數：僅回報測得濃度 {est_conc:.3f} ng/mL，不推算原液濃度。",
                        )
                    )
                else:
                    stock_conc = round(est_conc * float(dil), 3)

            role_label_map = {
                "blank": "空白對照",
                "standard": "標準品",
                "unknown": "未知樣本",
                "positive_ctrl": "陽性對照",
                "negative_ctrl": "陰性對照",
                "reference": "參考組",
            }
            result_table.append(
                {
                    "sample_id": sample_id,
                    "role": role_label_map.get(grp_rows[0].sample_role, grp_rows[0].sample_role),
                    "biological_repeat_id": bio_id,
                    "tech_n": len(grp_rows),
                    "mean_net_od": round(mean_net_od, 4),
                    "tech_cv_pct": round(cv_pct, 2) if len(net_ods) > 1 else None,
                    "sample_conc_ng_ml": est_conc,
                    "dilution_factor": dil,
                    "stock_conc_ng_ml": stock_conc,
                    "range_status": "有效範圍內" if est_conc is not None else "超出標準範圍 (不外插)",
                }
            )

        # 4. Build Plotly traces (standard curve + unknowns + optional 96-well heatmap)
        pos_std_x = std_x[std_x > 0]
        if len(pos_std_x) > 0 and active_model != "Linear (線性回歸)":
            grid_x = np.geomspace(float(np.min(pos_std_x)), float(np.max(pos_std_x)), 60)
        else:
            grid_x = np.linspace(float(np.min(std_x)), float(np.max(std_x)), 60)
        grid_y = np.asarray(predict_y(grid_x), dtype=float)

        traces: list[dict[str, Any]] = [
            {
                "x": [float(v) for v in std_x],
                "y": [round(float(v), 4) for v in std_y],
                "mode": "markers",
                "name": "標準品實測點",
                "text": [r.sample_id for r in stds],
            },
            {
                "x": [round(float(v), 4) for v in grid_x],
                "y": [round(float(v), 4) for v in grid_y],
                "mode": "lines",
                "name": f"擬合曲線 ({active_model.split(' ')[0]}, R²={r_squared:.4f})",
            },
        ]
        if unk_plot_x:
            traces.append(
                {
                    "x": unk_plot_x,
                    "y": unk_plot_y,
                    "mode": "markers",
                    "name": "有效未知樣本",
                    "marker": {"size": 11, "symbol": "diamond"},
                    "text": unk_plot_text,
                }
            )
        if outlier_std_x:
            traces.append(
                {
                    "x": outlier_std_x,
                    "y": outlier_std_y,
                    "mode": "markers",
                    "name": "異常保留點 (需人工核對)",
                    "marker": {"size": 13, "color": "rgba(220,38,38,0.2)", "line": {"color": "#dc2626", "width": 2.5}},
                    "text": outlier_std_text,
                }
            )

        # 5. Optional 96-well plate heatmap & edge-effect detection (only when well_pos exists!)
        has_wells = False
        plate_matrix: list[list[float | None]] = [[None for _ in range(12)] for _ in range(8)]
        plate_text: list[list[str]] = [["" for _ in range(12)] for _ in range(8)]
        plate_labels: list[list[str]] = [["" for _ in range(12)] for _ in range(8)]
        _well_tag = {
            "blank": "BLK",
            "standard": "STD",
            "unknown": "UNK",
            "positive_ctrl": "POS",
            "negative_ctrl": "NEG",
        }
        edge_vals: list[float] = []
        inner_vals: list[float] = []
        for r in rows:
            parsed = _parse_well(r.well_pos)
            if parsed is not None:
                has_wells = True
                ri, ci, is_edge = parsed
                plate_matrix[ri][ci] = round(float(r.value), 4)
                plate_text[ri][ci] = f"{r.well_pos}｜{r.sample_id} ({r.sample_role})<br>OD: {r.value:.4f}"
                plate_labels[ri][ci] = _well_tag.get(r.sample_role, "DAT")
                if r.sample_role == "blank":
                    (edge_vals if is_edge else inner_vals).append(float(r.value))

        extra_figures: list[dict[str, Any]] = []
        if has_wells:
            extra_figures.append(
                {
                    "title": "96 孔盤訊號熱圖",
                    "traces": [
                        {
                            "type": "heatmap",
                            "z": plate_matrix,
                            "x": [str(i) for i in range(1, 13)],
                            "y": list("ABCDEFGH"),
                            "text": plate_labels,
                            "customdata": plate_text,
                            "texttemplate": "%{text}",
                            "textfont": {"size": 9},
                            "hovertemplate": "%{customdata}<extra></extra>",
                            "hoverongaps": False,
                            "name": "96 孔盤訊號熱圖",
                            "colorscale": "YlOrRd",
                            "colorbar": {"title": "OD"},
                            "xgap": 2,
                            "ygap": 2,
                        }
                    ],
                    "layout": {
                        "title": "96 孔盤原始吸光值分布熱圖（檢視邊緣效應與孔位異常）",
                        "plot_bgcolor": "#eef3f4",
                        "xaxis": {"title": "孔盤欄位 (1–12)", "type": "category", "automargin": True, "showgrid": True, "gridcolor": "#d5e0e3"},
                        "yaxis": {"title": "孔盤列位 (A–H)", "type": "category", "autorange": "reversed", "automargin": True, "showgrid": True, "gridcolor": "#d5e0e3"},
                        "margin": {"l": 68, "r": 32, "t": 54, "b": 56},
                    },
                }
            )
            if edge_vals and inner_vals and (np.mean(edge_vals) - np.mean(inner_vals)) > 0.1:
                flags.append(
                    QualityFlag(
                        code="EDGE_EFFECT_SUSPECTED",
                        severity="warning",
                        message="外圈空白孔訊號顯著高於內圈（疑似邊緣蒸發／溫差效應），建議檢視 96 孔盤熱圖。",
                    )
                )

        layout: dict[str, Any] = {
            "title": f"ELISA 標準曲線與定量分析（{active_model.split(' ')[0]}｜R²={r_squared:.4f}）",
            "xaxis": {
                "title": "標準品濃度 (ng/mL)",
                "type": "log" if active_model != "Linear (線性回歸)" and np.all(std_x > 0) else "linear",
                "automargin": True,
            },
            "yaxis": {"title": "淨吸光值 ΔOD", "automargin": True},
            "margin": {"l": 72, "r": 24, "t": 50, "b": 56},
        }

        plotly_payload: dict[str, Any] = {"traces": traces, "layout": layout}
        if extra_figures:
            plotly_payload["figures"] = extra_figures

        return AnalysisSummary(
            run_id=metadata.run_id,
            exp_id=self.exp_id,
            method_version=metadata.method_version,
            status="needs_info" if missing_fields else "ok",
            missing_fields=sorted(set(missing_fields)),
            quality_flags=flags,
            metrics={
                "model_used": active_model,
                "r_squared": r_squared,
                "blank_mean": round(blank_mean, 4),
                "has_plate_heatmap": has_wells,
                "biological_n": len(bio_ids),
                "fit_params": {k: round(v, 4) for k, v in fit_params.items()},
                "display_spec": {
                    "version": 1,
                    "metrics": {
                        "model_used": {"label": "標準曲線模型"},
                        "r_squared": {"label": "曲線擬合 R²", "precision": 4},
                        "blank_mean": {"label": "空白均值 (OD)", "precision": 4},
                        "has_plate_heatmap": {"label": "96 孔盤熱圖"},
                        "biological_n": {"label": "獨立生物樣本數 (n)", "precision": 0},
                        "fit_params": {"label": "擬合參數明細", "group": "detail"},
                    },
                    "results": {
                        "sample_id": {"label": "樣本編號"},
                        "role": {"label": "類型"},
                        "biological_repeat_id": {"label": "生物重複"},
                        "tech_n": {"label": "技術重複數", "precision": 0},
                        "mean_net_od": {"label": "淨吸光均值", "precision": 4},
                        "tech_cv_pct": {"label": "技術 CV (%)", "precision": 2},
                        "sample_conc_ng_ml": {"label": "測得濃度 (ng/mL)", "precision": 3},
                        "dilution_factor": {"label": "稀釋倍數", "precision": 1},
                        "stock_conc_ng_ml": {"label": "原液濃度 (ng/mL)", "precision": 2},
                        "range_status": {"label": "範圍判讀"},
                    },
                },
            },
            result_table=result_table,
            plotly_payload=plotly_payload,
            three_sentences=ThreeSentences(
                what_calculated=f"已使用 {active_model.split(' ')[0]}（R²={r_squared:.4f}）完成 {len(result_table)} 組樣本之 ELISA 濃度推估（獨立生物重複 n={len(bio_ids)}）。",
                based_on_what=f"依據同盤標準品（{len(stds)} 點）、空白處理「{blank_handling}」" + ("及 96 孔盤孔位熱圖。" if has_wells else "（未提供孔位，未產生孔盤熱圖）。"),
                what_cannot_claim="超出標準曲線範圍之樣本不可硬算外插濃度；跨批次或不同試劑盒（kit_lot）數據不可直接合併比較。",
            ),
        )

    def get_diagnostic_rules(self) -> list[dict[str, Any]]:
        return [
            {
                "question_id": "ELI-Q1",
                "phenomenon": "空白對照孔與低濃度標準品吸光值偏高（High Background）。",
                "causes": ["洗滌次數或浸泡時間不足（未洗淨未結合酵素抗體）", "TMB 顯色時間過長", "封閉液與抗體不匹配"],
                "prompt": "請問空白對照孔（Blank）是否也呈現明顯偏高的訊號？",
            },
            {
                "question_id": "ELI-Q2",
                "phenomenon": "96 孔盤外圈（A/H 行或 1/12 列）訊號系統性偏高或偏低（Edge Effect）。",
                "causes": ["孵育期間孔盤未密封導致外圈蒸發濃縮", "培養箱內溫度梯度或堆疊孔盤造成受熱不均"],
                "prompt": "檢視 96 孔盤熱圖時，偏離點是否集中出現在最外圍的孔位？",
            },
            {
                "question_id": "ELI-Q3",
                "phenomenon": "高濃度標準品或未知樣本吸光值擠在上限平台區（飽和），4PL 無法區分濃度。",
                "causes": ["樣本稀釋倍數不足（超出偵測動態範圍）", "高濃度區產生 Hook Effect（勾狀效應）"],
                "prompt": "未知樣本的原始吸光值是否已經高於最高濃度標準品的讀值？",
            },
            {
                "question_id": "ELI-Q4",
                "phenomenon": "同一樣本的技術重複（Duplicate/Triplicate）CV% 超過 15%。",
                "causes": ["分注微量液體時產生氣泡或吸頭殘留", "洗盤後拍乾力道不均或孔壁刮傷"],
                "prompt": "高變異的重複孔中，是否有單一孔位在讀盤前觀察到氣泡或異物？",
            },
            {
                "question_id": "ELI-Q5",
                "phenomenon": "整體標準曲線與樣本訊號極微弱甚至接近空白（No/Low Signal）。",
                "causes": ["HRP 酵素結合抗體失活或誤用含疊氮化鈉（NaN3）緩衝液抑制 HRP", "顯色受質失效或漏加中止液後未於時限內讀盤"],
                "prompt": "陽性對照組與最高濃度標準品是否也沒有出現預期顯色？",
            },
            {
                "question_id": "ELI-Q6",
                "phenomenon": "標準曲線斜率呈負相關（濃度越高 OD 越低）。",
                "causes": ["使用競爭法（Competitive ELISA）設計", "標準品稀釋管順序標記顛倒"],
                "prompt": "本次實驗是否為「競爭法（Competitive ELISA）」？若否，請核對標準品管序。",
            },
        ]
