"""實驗三：既有 pH／溫度量測資料的描述統計。"""

from __future__ import annotations

from typing import Any

from contracts.base_experiment import BaseExperimentPlugin
from contracts.schemas import AnalysisSummary, ObservationRow, RunMetadata

from .analysis import analyze_activity


class Exp03PhTempPlugin(BaseExperimentPlugin):
    exp_id = "exp03_ph_temp"
    card_number = 3
    title = "pH／溫度對酵素活性的影響"
    category = "蛋白質與酵素"
    is_implemented = True
    one_line_principle = "描述已記錄的 pH 或溫度與量測結果之間的關係。"
    core_question = "已測試條件中的觀測結果如何不同？"
    input_summary = "pH 或溫度、已記錄的量測值、單位及重複識別"
    output_summary = "原始觀測、各條件生物重複平均與 SD、可追溯的相對活性"
    method_versions = ["pH 活性測試", "溫度活性測試"]
    method_descriptions = {
        "pH 活性測試": "僅描述已提供的 pH 條件與量測值，不推定普遍最適條件。",
        "溫度活性測試": "須區分反應當下溫度與預先保溫後剩餘活性。",
    }

    def get_template_columns(self) -> list[dict[str, str]]:
        return [
            {"name": "sample_id", "label": "樣本編號", "required": "必填"},
            {"name": "sample_role", "label": "角色（unknown、standard 或 reference）", "required": "必填"},
            {"name": "biological_repeat_id", "label": "生物重複編號", "required": "必填"},
            {"name": "technical_repeat_id", "label": "技術重複編號", "required": "必填"},
            {"name": "condition_val", "label": "pH 或溫度數值", "required": "分析時需提供"},
            {"name": "value", "label": "已記錄的量測值", "required": "必填"},
            {"name": "unit", "label": "量測值單位", "required": "必填"},
        ]

    def get_condition_fields(self) -> list[dict[str, Any]]:
        return [
            {"name": "assay_mode", "label": "量測模式", "type": "select",
             "options": ["反應當下溫度", "預先保溫後剩餘活性"]},
            {"name": "condition_unit", "label": "條件單位", "type": "select", "options": ["pH", "°C"]},
            {"name": "measurement_type", "label": "量測資料類型", "type": "select",
             "options": ["原始量測訊號", "已提供的活性數值", "已提供的相對活性", "初速", "終點訊號"]},
            {"name": "buffer_system", "label": "緩衝液種類", "type": "text"},
            {"name": "assay_time", "label": "量測時間（分鐘）", "type": "number"},
            {"name": "reference_id", "label": "參考組樣本編號", "type": "text"},
        ]

    def get_comparability_keys(self) -> dict[str, list[str]]:
        return {"must_match": ["assay_mode", "condition_unit", "measurement_type"],
                "stratify_if_diff": ["buffer_system", "assay_time", "reference_id"],
                "required_info": ["assay_mode", "condition_unit", "measurement_type", "buffer_system", "assay_time"]}

    def load_demo_dataset(self) -> tuple[RunMetadata, list[ObservationRow]]:
        meta = RunMetadata(
            "DEMO-PH-TEMP", self.exp_id, "生物化學實驗", "Synthetic_Group", "pH 活性測試",
            conditions={"assay_mode": "反應當下溫度", "condition_unit": "pH",
                        "measurement_type": "已提供的活性數值", "buffer_system": "合成示意",
                        "assay_time": 10.0, "reference_id": "REF"},
            is_synthetic_demo=True,
        )
        rows = []
        for condition, base in ((6.0, 40.0), (7.0, 80.0), (8.0, 60.0)):
            for bio, offset in (("B1", -2.0), ("B2", 2.0)):
                for tech, adjustment in (("T1", -1.0), ("T2", 1.0)):
                    sample = "REF" if condition == 7.0 else f"SYN-{condition:g}"
                    rows.append(ObservationRow(meta.run_id, meta.group_id, sample, "unknown", bio, tech,
                                               base + offset + adjustment, "示意活性單位",
                                               extra={"condition_val": condition}))
        return meta, rows

    def analyze(self, rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
        return analyze_activity(rows, metadata)

    def get_diagnostic_rules(self) -> list[dict[str, Any]]:
        questions = [
            ("資料來源", "是否已確認 pH 或溫度資料來源？"),
            ("緩衝液", "是否已記錄緩衝液種類？"),
            ("量測模式", "是否已確認量測模式？"),
            ("剩餘活性", "是否已確認這是預先保溫後的剩餘活性？"),
            ("參考組", "是否已記錄相對活性的參考組來源？"),
            ("量測時間", "是否已記錄量測時間？"),
            ("重複識別", "是否已區分生物重複與技術重測？"),
            ("其他條件", "是否已確認其他條件一致？"),
            ("最高觀察值", "是否已確認最高觀察值僅適用於這次資料？"),
        ]
        return [{"question_id": f"PHT-Q{i}", "phenomenon": f"請核對{topic}。",
                 "causes": [f"{topic}尚待核對"], "prompt": prompt}
                for i, (topic, prompt) in enumerate(questions, 1)]
