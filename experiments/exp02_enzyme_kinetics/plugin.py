"""實驗二：既有量測資料的酵素動力學教學分析。"""

from __future__ import annotations

from typing import Any

from contracts.base_experiment import BaseExperimentPlugin
from contracts.schemas import AnalysisSummary, ObservationRow, RunMetadata

from .analysis import analyze_kinetics


class Exp02EnzymeKineticsPlugin(BaseExperimentPlugin):
    exp_id = "exp02_enzyme_kinetics"
    card_number = 2
    title = "酵素動力學（Michaelis–Menten）"
    category = "蛋白質與酵素"
    is_implemented = True
    one_line_principle = "以已記錄的時間訊號或初速，檢視速度與受質濃度的關係。"
    core_question = "已測範圍是否支持 Michaelis–Menten 教學模型的參數估計？"
    input_summary = "受質濃度、時間訊號或已知初速、單位及重複識別"
    output_summary = "初速明細、訊號時間圖、速度曲線與模型限制"
    method_versions = ["Michaelis-Menten"]
    method_descriptions = {
        "Michaelis-Menten": "非線性教學模型僅描述所提供的資料；擬合成功不代表參數已驗證。"
    }

    def get_template_columns(self) -> list[dict[str, str]]:
        return [
            {"name": "sample_id", "label": "樣本編號", "required": "必填"},
            {"name": "sample_role", "label": "樣本角色（unknown 或 standard）", "required": "必填"},
            {"name": "biological_repeat_id", "label": "生物重複編號", "required": "必填"},
            {"name": "technical_repeat_id", "label": "技術重複編號", "required": "必填"},
            {"name": "substrate_conc", "label": "受質濃度（使用條件中的單位）", "required": "分析時需提供"},
            {"name": "time_min", "label": "觀測時間（分鐘）", "required": "時間序列需提供；已知初速留空"},
            {"name": "value", "label": "訊號或已知初速", "required": "必填"},
            {"name": "unit", "label": "訊號或初速單位", "required": "必填"},
        ]

    def get_condition_fields(self) -> list[dict[str, Any]]:
        return [
            {"name": "input_mode", "label": "資料輸入模式（時間序列需提供觀測時間；已知初速留空）",
             "type": "select", "options": ["時間序列", "已知初速"]},
            {"name": "substrate_unit", "label": "受質濃度單位", "type": "text"},
            {"name": "enzyme_amount", "label": "酵素用量", "type": "number"},
            {"name": "enzyme_amount_unit", "label": "酵素用量單位", "type": "text"},
            {"name": "temperature_c", "label": "反應溫度（°C）", "type": "number"},
            {"name": "ph", "label": "緩衝液 pH", "type": "number"},
            {"name": "interval_start_min", "label": "初速分析區間起點（分鐘，含）", "type": "number"},
            {"name": "interval_end_min", "label": "初速分析區間終點（分鐘，含）", "type": "number"},
        ]

    def get_comparability_keys(self) -> dict[str, list[str]]:
        return {"must_match": ["input_mode", "substrate_unit", "enzyme_amount_unit"],
                "stratify_if_diff": ["enzyme_amount", "temperature_c", "ph"],
                "required_info": ["input_mode", "substrate_unit", "enzyme_amount",
                                  "enzyme_amount_unit", "temperature_c", "ph"]}

    def load_demo_dataset(self) -> tuple[RunMetadata, list[ObservationRow]]:
        meta = RunMetadata(
            "DEMO-KINETICS", self.exp_id, "生物化學實驗", "Synthetic_Group", "Michaelis-Menten",
            conditions={"input_mode": "時間序列", "substrate_unit": "mM", "enzyme_amount": 1.0,
                        "enzyme_amount_unit": "示意單位", "temperature_c": 25.0, "ph": 7.0,
                        "interval_start_min": 0.0, "interval_end_min": 2.0},
            is_synthetic_demo=True,
        )
        rows = []
        for index, concentration in enumerate((0.2, 0.5, 1.0, 2.0, 5.0, 10.0), 1):
            rate = 2.0 * concentration / (1.0 + concentration)
            for time in (0.0, 1.0, 2.0):
                rows.append(ObservationRow(meta.run_id, meta.group_id, f"SYN-{index}", "unknown",
                                           f"B{index}", "T1", 0.1 + rate * time, "訊號",
                                           time_min=time, extra={"substrate_conc": concentration}))
        return meta, rows

    def analyze(self, rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
        return analyze_kinetics(rows, metadata)

    def get_diagnostic_rules(self) -> list[dict[str, Any]]:
        topics = [
            ("資料來源", "是否已確認資料來源？"),
            ("分析區間", "是否已記錄初速分析區間？"),
            ("時間單位", "是否已核對時間單位？"),
            ("訊號單位", "是否已核對訊號或速率單位？"),
            ("受質濃度", "是否已記錄各筆受質濃度？"),
            ("重複識別", "是否已區分生物重複與技術重測？"),
            ("模型適用性", "是否已核對模型適用於這組資料？"),
            ("飽和趨勢", "是否有已量測資料支持飽和趨勢？"),
            ("參數可靠性", "是否已核對參數估計的不確定性？"),
        ]
        return [{"question_id": f"KIN-Q{i}", "phenomenon": f"請核對{topic}。",
                 "causes": [f"{topic}尚待核對"], "prompt": prompt}
                for i, (topic, prompt) in enumerate(topics, 1)]
