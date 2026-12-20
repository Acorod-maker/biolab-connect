"""
實驗九：蛋白質純化與分餾卡帶實作
對應任務卡：TASKS.md -> 3-9
"""

from __future__ import annotations

from typing import Any

from contracts.base_experiment import BaseExperimentPlugin
from contracts.schemas import (
    AnalysisSummary,
    ObservationRow,
    QualityFlag,
    RunMetadata,
    ThreeSentences,
)


class Exp09PurificationPlugin(BaseExperimentPlugin):
    exp_id = "exp09_purification"
    card_number = 9
    title = "蛋白質純化與分餾"
    category = "培養與分離"
    is_implemented = True

    one_line_principle = "依分子特性分段純化與收集，追蹤每一步驟的總蛋白與總活性，衡量回收率與純化倍數的取捨。"
    core_question = "各純化步驟或分餾管的比活性提升多少？整體活性回收率是否合理？"
    input_summary = "純化步驟／分餾編號 + 體積 (mL) + 蛋白濃度 (mg/mL) + 活性濃度 (U/mL)"
    output_summary = "純化倍數與回收率對照圖 + 標準蛋白質純化表"
    method_versions = ["Standard Purification Table", "Fraction Pooling Analysis"]

    def get_template_columns(self) -> list[dict[str, str]]:
        return [
            {"name": "sample_id", "label": "純化步驟／分餾編號", "required": "必填"},
            {"name": "sample_role", "label": "角色 (reference/unknown)", "required": "必填"},
            {"name": "value", "label": "活性濃度 (U/mL)", "required": "必填"},
            {"name": "known_conc", "label": "蛋白質濃度 (mg/mL)", "required": "必填"},
            {"name": "volume_ml", "label": "體積 (mL)", "required": "總量與回收率必填"},
            {"name": "biological_repeat_id", "label": "純化批次 ID", "required": "必填"},
            {"name": "technical_repeat_id", "label": "技術重測 ID", "required": "必填"},
        ]

    def get_condition_fields(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "pooling_mode",
                "label": "分析與顯示模式",
                "type": "select",
                "options": ["顯示所有純化步驟／分餾管", "標示高比活性推薦合併管"],
                "default": "顯示所有純化步驟／分餾管",
            },
            {
                "name": "protein_assay",
                "label": "總蛋白定量方法",
                "type": "select",
                "options": ["Bradford", "BCA", "A280 吸光值"],
                "default": "Bradford",
            },
            {"name": "baseline_step", "label": "基準起始步驟名稱", "type": "text", "default": "Crude Extract"},
            {
                "name": "unit_definition",
                "label": "酵素活性單位 (U) 定義",
                "type": "text",
                "default": "1 U = 37°C 每分鐘產生 1 µmol 產物",
            },
        ]

    def get_comparability_keys(self) -> dict[str, list[str]]:
        return {
            "must_match": ["unit_definition"],
            "stratify_if_diff": ["protein_assay"],
            "required_info": ["unit_definition", "protein_assay"],
        }

    def load_demo_dataset(self) -> tuple[RunMetadata, list[ObservationRow]]:
        run_id = "DEMO-PUR-01"
        group_id = "Group_09"
        rows: list[ObservationRow] = [
            ObservationRow(
                run_id, group_id, "Crude Extract", "reference", "Batch-1", "T1",
                12.0, "U/mL", known_conc=10.0, extra={"volume_ml": 100.0},
            ),
            ObservationRow(
                run_id, group_id, "Ammonium Sulfate (40-60%)", "unknown", "Batch-1", "T1",
                36.0, "U/mL", known_conc=8.0, extra={"volume_ml": 25.0},
            ),
            ObservationRow(
                run_id, group_id, "Ion-Exchange (DEAE)", "unknown", "Batch-1", "T1",
                75.0, "U/mL", known_conc=2.5, extra={"volume_ml": 10.0},
            ),
            ObservationRow(
                run_id, group_id, "Gel Filtration (Peak)", "unknown", "Batch-1", "T1",
                110.0, "U/mL", known_conc=0.8, extra={"volume_ml": 5.0},
            ),
        ]
        meta = RunMetadata(
            run_id=run_id,
            exp_id=self.exp_id,
            course_name="生物化學實驗",
            group_id=group_id,
            method_version="Standard Purification Table",
            conditions={
                "pooling_mode": "顯示所有純化步驟／分餾管",
                "protein_assay": "Bradford",
                "baseline_step": "Crude Extract",
                "unit_definition": "1 U = 37°C 每分鐘產生 1 µmol 產物",
            },
            is_synthetic_demo=True,
        )
        return meta, rows

    def analyze(self, rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
        cond = metadata.conditions or {}
        pooling_mode = str(cond.get("pooling_mode", "顯示所有純化步驟／分餾管"))
        baseline_kw = str(cond.get("baseline_step", "Crude Extract") or "Crude Extract").strip().lower()
        unit_def = str(cond.get("unit_definition", "標準課堂定義"))

        flags: list[QualityFlag] = []
        missing_fields: list[str] = []

        if not rows:
            return AnalysisSummary(
                run_id=metadata.run_id,
                exp_id=self.exp_id,
                method_version=metadata.method_version,
                status="needs_info",
                missing_fields=["purification_steps"],
                quality_flags=[QualityFlag(code="NO_DATA", severity="blocker", message="尚未提供任何純化步驟或分餾資料。")],
            )

        computed: list[dict[str, Any]] = []
        for r in rows:
            raw_vol = r.extra.get("volume_ml")
            vol_ml: float | None = None
            try:
                if raw_vol is not None and str(raw_vol).strip() != "":
                    parsed_vol = float(raw_vol)
                    if parsed_vol > 0:
                        vol_ml = parsed_vol
            except (TypeError, ValueError):
                vol_ml = None

            if vol_ml is None:
                missing_fields.append("volume_ml")
                flags.append(
                    QualityFlag(
                        code="MISSING_VOLUME",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"步驟 {r.sample_id} 缺少有效體積 (mL)：保留比活性計算，不以假設體積推算總蛋白、總活性與回收率。",
                    )
                )

            act_conc = float(r.value)
            prot_conc = float(r.known_conc) if (r.known_conc is not None and float(r.known_conc) > 0) else None
            if prot_conc is None:
                missing_fields.append("protein_conc")
                flags.append(
                    QualityFlag(
                        code="MISSING_PROTEIN_CONC",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"步驟 {r.sample_id} 缺少有效蛋白質濃度 (mg/mL)，無法計算比活性。",
                    )
                )

            total_prot = (prot_conc * vol_ml) if (prot_conc is not None and vol_ml is not None) else None
            total_act = (act_conc * vol_ml) if vol_ml is not None else None
            # Specific activity (U/mg) = (U/mL) / (mg/mL), valid even when volume is missing
            spec_act = (act_conc / prot_conc) if (prot_conc is not None and prot_conc > 1e-12) else None

            computed.append(
                {
                    "row": r,
                    "volume_ml": vol_ml,
                    "prot_conc": prot_conc,
                    "act_conc": act_conc,
                    "total_prot": total_prot,
                    "total_act": total_act,
                    "spec_act": spec_act,
                }
            )

        # Determine baseline step
        base_item = next(
            (c for c in computed if c["row"].sample_role == "reference" or baseline_kw in c["row"].sample_id.lower()),
            computed[0],
        )
        base_total_act = base_item["total_act"]
        base_spec_act = base_item["spec_act"]

        # Compute pooling threshold from non-baseline fractions so Crude Extract does not dilute threshold
        non_base_specs = [c["spec_act"] for c in computed if c is not base_item and c["spec_act"] is not None]
        all_specs = [c["spec_act"] for c in computed if c["spec_act"] is not None]
        pool_ref_vals = non_base_specs or all_specs
        avg_spec_act = (sum(pool_ref_vals) / len(pool_ref_vals)) if pool_ref_vals else None
        highlight_high = "高比活性" in pooling_mode

        result_table: list[dict[str, Any]] = []
        steps_x: list[str] = []
        fold_y: list[float | None] = []
        yield_y: list[float | None] = []
        prev_spec_act: float | None = None
        prev_total_act: float | None = None

        for idx, c in enumerate(computed):
            r: ObservationRow = c["row"]
            yield_pct: float | None = (
                round((c["total_act"] / base_total_act) * 100.0, 2)
                if (c["total_act"] is not None and base_total_act is not None and base_total_act > 1e-12)
                else None
            )
            step_yield_pct: float | None = (
                100.0
                if idx == 0 and c["total_act"] is not None
                else (
                    round((c["total_act"] / prev_total_act) * 100.0, 2)
                    if (c["total_act"] is not None and prev_total_act is not None and prev_total_act > 1e-12)
                    else None
                )
            )
            pur_fold: float | None = (
                round(c["spec_act"] / base_spec_act, 2)
                if (c["spec_act"] is not None and base_spec_act is not None and base_spec_act > 1e-12)
                else None
            )

            if idx > 0 and yield_pct is not None and yield_pct > 100.0:
                flags.append(
                    QualityFlag(
                        code="RECOVERY_OVER_100",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"步驟 {r.sample_id} 活性回收率達 {yield_pct:.1f}% (> 100%)：請檢查體積或稀釋倍數是否漏乘，或確認是否移除了粗萃液中的抑制物。",
                    )
                )
            if prev_spec_act is not None and c["spec_act"] is not None and c["spec_act"] < prev_spec_act * 0.95:
                flags.append(
                    QualityFlag(
                        code="SPECIFIC_ACTIVITY_DROP",
                        severity="warning",
                        sample_id=r.sample_id,
                        message=f"步驟 {r.sample_id} 比活性（{c['spec_act']:.2f} U/mg）低於前一步驟，可能發生目標蛋白失活或雜蛋白共洗脫。",
                    )
                )
            if c["spec_act"] is not None:
                prev_spec_act = c["spec_act"]
            if c["total_act"] is not None:
                prev_total_act = c["total_act"]

            rec_tag = ""
            if highlight_high:
                if c is base_item:
                    rec_tag = "基準步驟"
                elif c["spec_act"] is not None and avg_spec_act is not None:
                    rec_tag = "推薦合併" if c["spec_act"] >= avg_spec_act else "比活性較低"
                else:
                    rec_tag = "待補蛋白濃度"

            row_dict: dict[str, Any] = {
                "純化步驟／分餾": r.sample_id,
                "體積 (mL)": round(c["volume_ml"], 2) if c["volume_ml"] is not None else None,
                "蛋白濃度 (mg/mL)": round(c["prot_conc"], 3) if c["prot_conc"] is not None else None,
                "活性濃度 (U/mL)": round(c["act_conc"], 2),
                "總蛋白 (mg)": round(c["total_prot"], 2) if c["total_prot"] is not None else None,
                "總活性 (U)": round(c["total_act"], 2) if c["total_act"] is not None else None,
                "比活性 (U/mg)": round(c["spec_act"], 2) if c["spec_act"] is not None else None,
                "單步回收率 (%)": step_yield_pct,
                "累計回收率 (%)": yield_pct,
                "純化倍數": pur_fold,
            }
            if highlight_high:
                row_dict["合併建議"] = rec_tag
            result_table.append(row_dict)

            steps_x.append(r.sample_id)
            fold_y.append(pur_fold)
            yield_y.append(yield_pct)

        traces: list[dict[str, Any]] = [
            {
                "x": steps_x,
                "y": fold_y,
                "type": "bar",
                "name": "純化倍數 (Fold)",
            },
            {
                "x": steps_x,
                "y": yield_y,
                "mode": "lines+markers",
                "name": "累積活性回收率 (%)",
                "yaxis": "y2",
                "marker": {"size": 10},
            },
        ]

        layout = {
            "title": {"text": "蛋白質純化表：純化倍數 vs 累積活性回收率", "y": 0.96},
            "xaxis": {"title": "純化步驟／分餾編號", "automargin": True},
            "yaxis": {"title": "純化倍數 (Fold)", "automargin": True},
            "yaxis2": {"title": "累積回收率 (%)", "overlaying": "y", "side": "right", "automargin": True},
            "legend": {"orientation": "h", "x": 0.5, "xanchor": "center", "y": 1.03, "yanchor": "bottom"},
            "margin": {"t": 84, "r": 78, "b": 56, "l": 64},
        }

        final_step = result_table[-1]
        fold_txt = f"{final_step['純化倍數']}x" if final_step["純化倍數"] is not None else "待補濃度"
        yield_txt = f"{final_step['累計回收率 (%)']}%" if final_step["累計回收率 (%)"] is not None else "缺體積未推算"
        return AnalysisSummary(
            run_id=metadata.run_id,
            exp_id=self.exp_id,
            method_version=metadata.method_version,
            status="needs_info" if missing_fields else "ok",
            missing_fields=sorted(set(missing_fields)),
            quality_flags=flags,
            metrics={
                "baseline_step": base_item["row"].sample_id,
                "final_purification_fold": final_step["純化倍數"],
                "final_yield_pct": final_step["累計回收率 (%)"],
                "final_specific_activity": final_step["比活性 (U/mg)"],
                "step_count": len(result_table),
                "display_spec": {
                    "version": 1,
                    "metrics": {
                        "baseline_step": {"label": "基準純化步驟"},
                        "final_purification_fold": {"label": "最終純化倍數", "unit": "x", "precision": 2},
                        "final_yield_pct": {"label": "總活性回收率", "unit": "%", "precision": 1},
                        "final_specific_activity": {"label": "最終比活性", "unit": "U/mg", "precision": 2},
                        "step_count": {"label": "純化步驟數", "precision": 0},
                    },
                },
            },
            result_table=result_table,
            plotly_payload={"traces": traces, "layout": layout},
            three_sentences=ThreeSentences(
                what_calculated=f"已完成 {len(result_table)} 個純化步驟的標準純化表，最終純化倍數為 {fold_txt}、累積總活性回收率 {yield_txt}。",
                based_on_what=f"依據基準步驟「{base_item['row'].sample_id}」與各步驟體積、蛋白濃度及活性定義（{unit_def}）。",
                what_cannot_claim="不同純化步驟若未採用完全相同的酵素活性測定條件與緩衝液，不可直接跨步驟比較比活性或宣稱純度達電泳單一帶；缺體積步驟不可假設體積推算回收率。",
            ),
        )

    def get_diagnostic_rules(self) -> list[dict[str, Any]]:
        return [
            {
                "question_id": "PUR-Q4",
                "phenomenon": "純化表基本趨勢已建立，建議核對各步驟層析緩衝液空白與 SDS-PAGE 純度佐證。",
                "causes": ["高濃度咪唑（Imidazole）、界面活性劑或 Tris 干擾 Bradford／BCA 顯色", "含核酸或芳香族小分子干擾 A280"],
                "prompt": "測蛋白濃度時的空白組是否使用「與樣本完全相同的層析緩衝液」？",
            },
            {
                "question_id": "PUR-Q1",
                "phenomenon": "純化步驟的活性回收率超過 100%。",
                "causes": ["步驟間的總體積或稀釋倍數單位漏乘", "粗萃液中的內源性抑制物或干擾分子在純化後被移除"],
                "prompt": "該步驟的總活性（U/mL × 體積）與稀釋倍數是否已核對無誤？",
            },
            {
                "question_id": "PUR-Q2",
                "phenomenon": "純化倍數雖有上升，但總活性回收率驟降（< 20%）。",
                "causes": ["目標蛋白在層析或鹽析過程中變性失活", "緩衝液缺乏保護劑（如甘油、DTT 或蛋白酶抑制劑）"],
                "prompt": "純化全程是否在低溫（4°C／冰上）操作，並加入適當的蛋白酶抑制劑？",
            },
            {
                "question_id": "PUR-Q3",
                "phenomenon": "純化後比活性（U/mg）不升反降。",
                "causes": ["目標蛋白失活但雜蛋白仍然存在", "選用的層析管柱 pH 或鹽濃度未能有效分離雜蛋白"],
                "prompt": "是否有用 SDS-PAGE 確認該步驟的目標蛋白條帶比例確實有增加？",
            },
            {
                "question_id": "PUR-Q5",
                "phenomenon": "分餾管（Fractions）合併時不確定該取多寬的波峰。",
                "causes": ["取太寬會拉低比活性（混入旁邊雜蛋白），取太窄會犧牲總回收率"],
                "prompt": "合併分餾管前是否已先比對各管的比活性（U/mg）與目標條帶純度？",
            },
            {
                "question_id": "PUR-Q6",
                "phenomenon": "硫酸銨鹽析後沈澱物無法完全回溶或活性喪失。",
                "causes": ["鹽析濃度過高或離心後未以溫和緩衝液充分透析除鹽"],
                "prompt": "鹽析沉澱回溶後，是否先進行透析或脫鹽（Desalting）再測酵素活性？",
            },
        ]
