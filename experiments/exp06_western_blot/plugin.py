"""
實驗六：SDS-PAGE／Western blot 卡帶實作
對應任務卡：TASKS.md -> 3-6
參考文獻：Bio-Rad Antibodies / Abcam / Proteintech Western Blot Troubleshooting Guides
"""

from __future__ import annotations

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


class Exp06WesternBlotPlugin(BaseExperimentPlugin):
    exp_id = "exp06_western_blot"
    card_number = 6
    title = "SDS-PAGE／Western blot"
    category = "分子檢測"
    is_implemented = True

    one_line_principle = "依分子量分離蛋白質並以抗體專一辨識；扣除背景後以穩定內參或總蛋白進行正規化比較。"
    core_question = "目標蛋白相對於對照組的正規化訊號倍數為何？內參是否穩定且無過曝飽和？"
    input_summary = "泳道目標帶強度 + 內參/總蛋白強度 + 背景值(選填) + 生物/技術重複 ID"
    output_summary = "背景校正表 + 正規化 Fold Change 點圖 + 飽和與單膜防呆警示"
    method_versions = [
        "Western Blot (Housekeeping Normalization)",
        "Western Blot (Total Protein Normalization)",
        "Western Blot (Background-Only)",
    ]

    def get_template_columns(self) -> list[dict[str, str]]:
        return [
            {"name": "lane_id", "label": "泳道編號 (如 L1)", "required": "必填"},
            {"name": "sample_id", "label": "樣本／組別名稱", "required": "必填"},
            {"name": "sample_role", "label": "角色 (reference/negative_ctrl/unknown/positive_ctrl)", "required": "必填"},
            {"name": "value", "label": "目標蛋白條帶強度 (ImageJ)", "required": "必填"},
            {"name": "known_conc", "label": "內參蛋白／總蛋白強度 (正規化用)", "required": "正規化必填"},
            {"name": "biological_repeat_id", "label": "獨立生物重複 ID (防單膜偽充)", "required": "必填"},
            {"name": "technical_repeat_id", "label": "技術重測 ID", "required": "必填"},
        ]

    def get_condition_fields(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "normalization_mode",
                "label": "正規化策略",
                "type": "select",
                "options": [
                    "Housekeeping 內參蛋白正規化",
                    "Total Protein 總蛋白染色正規化",
                    "僅扣背景比較 (不正規化)",
                ],
                "default": "Housekeeping 內參蛋白正規化",
            },
            {
                "name": "background_mode",
                "label": "背景扣除方式",
                "type": "select",
                "options": [
                    "各泳道個別扣背景",
                    "全膜統一背景值",
                    "已於 ImageJ 扣背景",
                ],
                "default": "各泳道個別扣背景",
            },
            {"name": "global_background", "label": "全膜統一背景強度", "type": "number", "default": 0},
            {
                "name": "saturation_bit_depth",
                "label": "影像位元深度 (過曝檢查)",
                "type": "select",
                "options": ["16-bit (上限 65535)", "8-bit (上限 255)", "自訂飽和門檻"],
                "default": "16-bit (上限 65535)",
            },
            {"name": "custom_saturation_limit", "label": "自訂飽和上限值", "type": "number", "default": 65535},
            {"name": "loading_control", "label": "內參蛋白／總蛋白名稱", "type": "text", "default": "beta-actin"},
            {"name": "exposure_sec", "label": "曝光秒數 (sec)", "type": "number", "default": 15},
            {"name": "reference_group", "label": "對照組基準名稱", "type": "text", "default": "Control"},
        ]

    def get_comparability_keys(self) -> dict[str, list[str]]:
        return {
            "must_match": ["loading_control", "normalization_mode"],
            "stratify_if_diff": ["exposure_sec", "saturation_bit_depth"],
            "required_info": ["loading_control", "normalization_mode"],
        }

    def load_demo_dataset(self) -> tuple[RunMetadata, list[ObservationRow]]:
        run_id = "DEMO-WB-01"
        group_id = "Group_09"
        rows: list[ObservationRow] = [
            # Control biological replicates across two membranes
            ObservationRow(
                run_id, group_id, "Control-1", "reference", "Bio-1", "T1",
                12500.0, "AU", known_conc=24800.0, lane_id="L1",
                extra={"background": 500.0, "membrane_id": "M1"},
            ),
            ObservationRow(
                run_id, group_id, "Control-2", "reference", "Bio-2", "T1",
                13100.0, "AU", known_conc=25200.0, lane_id="L2",
                extra={"background": 520.0, "membrane_id": "M2"},
            ),
            # Treated group (approx 2.0x upregulation)
            ObservationRow(
                run_id, group_id, "Drug-Low-1", "unknown", "Bio-3", "T1",
                19200.0, "AU", known_conc=24900.0, lane_id="L3",
                extra={"background": 510.0, "membrane_id": "M1"},
            ),
            ObservationRow(
                run_id, group_id, "Drug-Low-2", "unknown", "Bio-4", "T1",
                20100.0, "AU", known_conc=25500.0, lane_id="L4",
                extra={"background": 530.0, "membrane_id": "M2"},
            ),
            # High-dose group with one saturated point (retained, flagged)
            ObservationRow(
                run_id, group_id, "Drug-High-1", "unknown", "Bio-5", "T1",
                36500.0, "AU", known_conc=24600.0, lane_id="L5",
                extra={"background": 500.0, "membrane_id": "M1"},
            ),
            ObservationRow(
                run_id, group_id, "Drug-High-2", "unknown", "Bio-6", "T1",
                64200.0, "AU", known_conc=25100.0, lane_id="L6",
                extra={"background": 520.0, "membrane_id": "M2"},
            ),
        ]
        meta = RunMetadata(
            run_id=run_id,
            exp_id=self.exp_id,
            course_name="生物化學實驗",
            group_id=group_id,
            method_version="Western Blot (Housekeeping Normalization)",
            conditions={
                "normalization_mode": "Housekeeping 內參蛋白正規化",
                "background_mode": "各泳道個別扣背景 (extra.background)",
                "global_background": 0,
                "saturation_bit_depth": "16-bit (上限 65535)",
                "custom_saturation_limit": 65535,
                "loading_control": "beta-actin",
                "exposure_sec": 15,
                "reference_group": "Control",
            },
            is_synthetic_demo=True,
        )
        return meta, rows

    def analyze(self, rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
        cond = metadata.conditions or {}
        norm_mode = str(cond.get("normalization_mode", "Housekeeping 內參蛋白正規化"))
        bg_mode = str(cond.get("background_mode", "各泳道個別扣背景 (extra.background)"))
        global_bg = float(cond.get("global_background", 0.0) or 0.0)
        bit_depth = str(cond.get("saturation_bit_depth", "16-bit (上限 65535)"))
        custom_limit = float(cond.get("custom_saturation_limit", 65535.0) or 65535.0)
        ref_group_kw = str(cond.get("reference_group", "Control") or "Control").strip().lower()

        if "8-bit" in bit_depth:
            sat_limit = 255.0
        elif "16-bit" in bit_depth:
            sat_limit = 65535.0
        else:
            sat_limit = custom_limit
        sat_warn_threshold = 0.95 * sat_limit

        use_norm = "不正規化" not in norm_mode
        flags: list[QualityFlag] = []
        missing_fields: list[str] = []

        if not rows:
            return AnalysisSummary(
                run_id=metadata.run_id,
                exp_id=self.exp_id,
                method_version=metadata.method_version,
                status="needs_info",
                missing_fields=["band_intensities"],
                quality_flags=[
                    QualityFlag(code="NO_DATA", severity="blocker", message="未提供任何泳道量化強度資料。")
                ],
            )

        # 1. Compute net target & loading control per row
        processed: list[dict[str, Any]] = []
        lc_values: list[float] = []
        bio_ids = set()
        membrane_ids = set()

        for r in rows:
            bio_ids.add(r.biological_repeat_id)
            if r.extra.get("membrane_id"):
                membrane_ids.add(str(r.extra["membrane_id"]))

            # Background subtraction
            if "ImageJ" in bg_mode:
                bg = 0.0
            elif "全膜統一" in bg_mode:
                bg = global_bg
            else:
                bg = float(r.extra.get("background", global_bg) or 0.0)

            net_target = float(r.value) - bg
            if net_target < 0:
                flags.append(
                    QualityFlag(
                        code="NEGATIVE_NET_SIGNAL",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"樣本 {r.sample_id} 扣背景後強度小於 0（raw={r.value}, bg={bg}），已截斷為 0。",
                    )
                )
                net_target = 0.0

            # Saturation check on target
            is_saturated = float(r.value) >= sat_warn_threshold
            if is_saturated:
                flags.append(
                    QualityFlag(
                        code="SIGNAL_SATURATED",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"樣本 {r.sample_id} 目標蛋白強度 ({r.value:.0f}) 達飽和門檻 95%（上限 {sat_limit:.0f}），定量可能失真（已保留於圖表）。",
                    )
                )

            # Loading control
            lc_raw = r.known_conc if r.known_conc is not None else r.extra.get("loading_control_intensity")
            net_lc: float | None = None
            if use_norm:
                if lc_raw is None or float(lc_raw) <= 0:
                    missing_fields.append("loading_control_intensity")
                    flags.append(
                        QualityFlag(
                            code="MISSING_LOADING_CONTROL",
                            severity="warning",
                            sample_id=r.sample_id,
                            message=f"樣本 {r.sample_id} 缺少有效內參／總蛋白強度，無法進行正規化。",
                        )
                    )
                else:
                    lc_float = float(lc_raw)
                    if lc_float >= sat_warn_threshold:
                        is_saturated = True
                        flags.append(
                            QualityFlag(
                                code="SIGNAL_SATURATED",
                                severity="warning",
                                sample_id=r.sample_id,
                                message=f"樣本 {r.sample_id} 內參蛋白強度 ({lc_float:.0f}) 接近飽和，建議減少上樣量至 10–20 µg 或縮短曝光。",
                            )
                        )
                    lc_bg = float(r.extra.get("lc_background", 0.0) or 0.0)
                    net_lc = max(1e-9, lc_float - lc_bg)
                    lc_values.append(net_lc)

            norm_ratio = (net_target / net_lc) if (use_norm and net_lc is not None) else (net_target if not use_norm else None)
            processed.append(
                {
                    "row": r,
                    "bg": bg,
                    "net_target": net_target,
                    "net_lc": net_lc,
                    "norm_ratio": norm_ratio,
                    "is_saturated": is_saturated,
                }
            )

        # 2. Check loading control stability (CV% > 20%)
        lc_cv_pct: float | None = None
        if use_norm and len(lc_values) >= 2:
            lc_mean = float(np.mean(lc_values))
            lc_sd = float(np.std(lc_values, ddof=1))
            lc_cv_pct = (lc_sd / lc_mean * 100.0) if lc_mean > 1e-9 else 0.0
            if lc_cv_pct > 20.0:
                flags.append(
                    QualityFlag(
                        code="UNSTABLE_LOADING_CONTROL",
                        severity="warning",
                        message=f"各泳道內參／總蛋白變異係數 CV={lc_cv_pct:.1f}% (> 20%)，內參可能受實驗處理影響，建議改用 Total Protein 染色正規化。",
                    )
                )

        # 3. Single-membrane / pseudo-replication guard
        single_membrane_warning = False
        if len(bio_ids) < 2 or (len(membrane_ids) == 1 and len(rows) > 2):
            single_membrane_warning = True
            flags.append(
                QualityFlag(
                    code="SINGLE_MEMBRANE_WARNING",
                    severity="warning",
                    message=f"偵測到獨立生物重複僅 n={len(bio_ids)}（或僅單一轉漬膜 {list(membrane_ids) or ['未標註']}），嚴禁將同膜技術重測偽充為獨立生物重複！",
                )
            )

        # 4. Reference baseline & Fold Change
        ref_ratios = [
            p["norm_ratio"]
            for p in processed
            if p["norm_ratio"] is not None
            and (
                p["row"].sample_role in ("reference", "negative_ctrl")
                or ref_group_kw in p["row"].sample_id.lower()
            )
        ]
        if not ref_ratios:
            valid_ratios = [p["norm_ratio"] for p in processed if p["norm_ratio"] is not None]
            ref_baseline = valid_ratios[0] if valid_ratios else 1.0
            flags.append(
                QualityFlag(
                    code="AUTO_REFERENCE_FALLBACK",
                    severity="info",
                    message="未明確標註對照組（reference/negative_ctrl），暫以第一筆有效樣本為 Fold Change = 1.0 基準。",
                )
            )
        else:
            ref_baseline = float(np.mean(ref_ratios))

        result_table: list[dict[str, Any]] = []
        norm_x: list[str] = []
        norm_y: list[float] = []
        norm_text: list[str] = []
        sat_x: list[str] = []
        sat_y: list[float] = []
        sat_text: list[str] = []

        for p in processed:
            r: ObservationRow = p["row"]
            ratio = p["norm_ratio"]
            fc = round(ratio / ref_baseline, 3) if (ratio is not None and ref_baseline > 1e-12) else None

            if fc is not None:
                if p["is_saturated"]:
                    sat_x.append(r.sample_id)
                    sat_y.append(fc)
                    sat_text.append(f"{r.sample_id} (過曝飽和)")
                else:
                    norm_x.append(r.sample_id)
                    norm_y.append(fc)
                    norm_text.append(f"{r.sample_id} (Bio: {r.biological_repeat_id})")

            result_table.append(
                {
                    "lane_id": r.lane_id or "-",
                    "sample_id": r.sample_id,
                    "biological_repeat_id": r.biological_repeat_id,
                    "raw_target": r.value,
                    "background": round(p["bg"], 2),
                    "net_target": round(p["net_target"], 2),
                    "net_loading_ctrl": round(p["net_lc"], 2) if p["net_lc"] is not None else None,
                    "fold_change": fc,
                    "saturation_flag": "過曝警示" if p["is_saturated"] else "正常",
                }
            )

        # 5. Plotly traces (all points retained, saturated points highlighted in red)
        traces: list[dict[str, Any]] = []
        if norm_x:
            traces.append(
                {
                    "x": norm_x,
                    "y": norm_y,
                    "mode": "markers",
                    "name": "正常訊號樣本 (Fold Change)",
                    "marker": {"size": 11},
                    "text": norm_text,
                }
            )
        if sat_x:
            traces.append(
                {
                    "x": sat_x,
                    "y": sat_y,
                    "mode": "markers",
                    "name": "過曝飽和點 (僅供參考)",
                    "marker": {"size": 13, "color": "rgba(220,38,38,0.2)", "line": {"color": "#dc2626", "width": 2.5}},
                    "text": sat_text,
                }
            )

        all_x = norm_x + sat_x
        if all_x:
            traces.append(
                {
                    "x": all_x,
                    "y": [1.0] * len(all_x),
                    "mode": "lines",
                    "name": "對照組基準線 (Fold Change = 1.0)",
                    "line": {"dash": "dash", "color": "#64748b"},
                }
            )

        layout = {
            "title": f"Western blot 正規化相對表現倍數（{norm_mode.split(' ')[0]}）",
            "xaxis": {"title": "樣本編號"},
            "yaxis": {"title": "相對表現倍數 (Fold Change)"},
        }

        cannot_claim = (
            "目前僅有單一生物重複或單一轉漬膜資料，絕不可宣稱具統計顯著性或跨實驗室普遍性結論；過曝點位僅作定性參考。"
            if single_membrane_warning
            else "半定量免疫墨點結果受曝光時間與抗體線性範圍限制，過曝飽和點不可直接當作線性倍數宣稱。"
        )

        return AnalysisSummary(
            run_id=metadata.run_id,
            exp_id=self.exp_id,
            method_version=metadata.method_version,
            status="needs_info" if missing_fields else "ok",
            missing_fields=sorted(set(missing_fields)),
            quality_flags=flags,
            metrics={
                "normalization_mode": norm_mode,
                "saturation_limit": sat_limit,
                "loading_control_cv_pct": round(lc_cv_pct, 2) if lc_cv_pct is not None else None,
                "biological_n": len(bio_ids),
                "membrane_count": len(membrane_ids),
                "single_membrane_warning": single_membrane_warning,
                "display_spec": {
                    "version": 1,
                    "metrics": {
                        "normalization_mode": {"label": "正規化模式"},
                        "loading_control_cv_pct": {"label": "內參變異係數 CV", "unit": "%", "precision": 2},
                        "biological_n": {"label": "獨立生物樣本數 (n)", "precision": 0},
                        "membrane_count": {"label": "墨點膜數量", "precision": 0},
                        "saturation_limit": {"label": "飽和上限值", "group": "detail", "precision": 0},
                        "single_membrane_warning": {"label": "單膜重複警示", "group": "detail"},
                    },
                    "results": {
                        "lane_id": {"label": "泳道"},
                        "sample_id": {"label": "樣本編號"},
                        "biological_repeat_id": {"label": "生物重複 ID"},
                        "raw_target": {"label": "目標蛋白原始強度", "precision": 1},
                        "background": {"label": "背景強度", "precision": 1},
                        "net_target": {"label": "淨目標強度", "precision": 1},
                        "net_loading_ctrl": {"label": "淨內參強度", "precision": 1},
                        "fold_change": {"label": "相對倍數 (Fold)", "precision": 3},
                        "saturation_flag": {"label": "飽和檢查"},
                    },
                },
            },
            result_table=result_table,
            plotly_payload={"traces": traces, "layout": layout},
            three_sentences=ThreeSentences(
                what_calculated=f"已完成 {len(result_table)} 個泳道之背景校正與相對表現倍數（Fold Change）計算（獨立生物重複 n={len(bio_ids)}）。",
                based_on_what=f"依據「{norm_mode}」與「{bg_mode}」，並以 {sat_limit:.0f}（{bit_depth.split(' ')[0]}）檢查過曝飽和。",
                what_cannot_claim=cannot_claim,
            ),
        )

    def get_diagnostic_rules(self) -> list[dict[str, Any]]:
        return [
            {
                "question_id": "WB-Q1",
                "phenomenon": "內參蛋白（如 beta-actin / GAPDH）條帶過粗、飽和甚至中間出現反白（Ghost Band）。",
                "causes": ["細胞裂解液上樣量過高（> 30–50 µg）導致化學發光受質耗盡", "內參一抗或高靈敏度 ECL 曝光時間過長"],
                "prompt": "是否嘗試將總蛋白上樣量降至 10–20 µg，並把內參一抗稀釋至 1:5,000–1:20,000？",
            },
            {
                "question_id": "WB-Q2",
                "phenomenon": "內參蛋白強度在不同處理組之間波動過大（CV > 20%）。",
                "causes": ["實驗藥物或處理條件本身改變了細胞骨架／代謝型內參表現", "BCA 定量誤差導致各孔實際上樣量不均"],
                "prompt": "內參蛋白在各處理組之間的強度是否保持穩定未隨處理改變？",
            },
            {
                "question_id": "WB-Q3",
                "phenomenon": "整張轉漬膜出現深灰／黑色高背景（High Background）或雜訊點。",
                "causes": ["探測磷酸化蛋白時誤用脫脂牛奶（含內源性磷蛋白）封閉", "PVDF 膜在轉漬或洗滌過程中乾燥", "TBST 洗滌次數或體積不足"],
                "prompt": "若偵測磷酸化蛋白，封閉液是否已改用 3–5% BSA（而非脫脂牛奶）且膜全程保持濕潤？",
            },
            {
                "question_id": "WB-Q4",
                "phenomenon": "所有泳道完全沒有訊號（No Signal），包含對照組。",
                "causes": ["轉漬方向接反（蛋白轉進濾紙而非膜上）", "一抗/二抗物種不匹配或含 NaN3 抑制 HRP 活性", "轉漬時間不足（大分子量蛋白未轉出）"],
                "prompt": "轉漬後是否有先用麗春紅（Ponceau S）確認蛋白質已成功轉移到膜上？",
            },
            {
                "question_id": "WB-Q5",
                "phenomenon": "條帶呈現微笑狀（Smiling Effect）或歪斜。",
                "causes": ["電泳電壓過高導致凝膠發熱不均", "緩衝液配製不均或電泳槽冷卻不足"],
                "prompt": "電泳過程中是否觀察到電泳槽明顯發熱，且電壓設定是否高於建議值？",
            },
            {
                "question_id": "WB-Q6",
                "phenomenon": "將同一張膜上的技術重複直接當成 n=3 進行統計分析。",
                "causes": ["誤將技術重測或同一樣本重複點樣當作獨立生物重複"],
                "prompt": "目前的數據是否來自至少 2–3 組獨立培養／處理的生物樣本（不同 biological_repeat_id）？",
            },
        ]
