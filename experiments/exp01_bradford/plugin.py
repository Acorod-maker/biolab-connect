"""
實驗一：蛋白質定量 (Bradford／BCA) 教學分析卡帶。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from contracts.base_experiment import BaseExperimentPlugin
from contracts.schemas import (
    AnalysisSummary,
    ObservationRow,
    RunMetadata,
)
from core.ingest.parser import load_observations_from_csv

from .analysis import analyze_bradford

FIXTURE_CSV = Path(__file__).resolve().parents[2] / "fixtures" / "bradford_normal.csv"


class Exp01BradfordPlugin(BaseExperimentPlugin):
    exp_id = "exp01_bradford"
    card_number = 1
    title = "蛋白質定量：Bradford／BCA"
    category = "蛋白質與酵素"
    is_implemented = True

    one_line_principle = "以已知蛋白濃度與量測訊號建立對照，估算未知樣本；Bradford 與 BCA 是不同方法。"
    core_question = "未知樣本的訊號在已知標準範圍內時，可估算多少蛋白質？"
    input_summary = "同方法的空白、標準與未知樣本訊號、標準濃度與稀釋紀錄"
    output_summary = "Bradford 線性教學模型、標準曲線、殘差與濃度表；BCA 待驗證"
    method_versions = ["Bradford", "BCA (規格預留)"]
    method_descriptions = {
        "Bradford": "已支援資料範圍內的線性教學分析；不代表方法已完成全面驗證。",
        "BCA (規格預留)": "尚未支援分析，無已驗證模型；不套用 Bradford 模型。",
    }

    def get_template_columns(self) -> list[dict[str, str]]:
        return [
            {"name": "sample_id", "label": "樣本編號", "required": "必填"},
            {"name": "sample_role", "label": "角色 (blank/standard/unknown)", "required": "必填"},
            {"name": "known_conc", "label": "已知標準濃度 (mg/mL)", "required": "標準品必填"},
            {"name": "value", "label": "原始吸光值 (OD)", "required": "必填"},
            {"name": "dilution_factor", "label": "稀釋倍數", "required": "回推原液必填"},
            {"name": "biological_repeat_id", "label": "獨立生物重複 ID", "required": "必填"},
            {"name": "technical_repeat_id", "label": "技術重測 ID", "required": "必填"},
            {"name": "unit", "label": "訊號單位", "required": "必填"},
            {"name": "well_pos", "label": "孔位", "required": "選填"},
        ]

    def get_condition_fields(self) -> list[dict[str, Any]]:
        return [
            {"name": "assay_method", "label": "定量方法", "type": "select", "options": ["Bradford", "BCA"], "default": "Bradford"},
            {"name": "wavelength_nm", "label": "量測波長 (nm)", "type": "number", "default": 595},
            {"name": "standard_protein", "label": "標準蛋白種類", "type": "select", "options": ["BSA", "IgG"], "default": "BSA"},
            {"name": "reagent_batch", "label": "試劑批次號", "type": "text", "default": "LOT-2026A"},
            {"name": "reaction_time_min", "label": "反應時間 (min)", "type": "number", "default": 10},
            {"name": "concentration_unit", "label": "標準濃度單位", "type": "select", "options": ["mg/mL"]},
        ]

    def get_comparability_keys(self) -> dict[str, list[str]]:
        return {
            "must_match": ["assay_method"],
            "stratify_if_diff": ["wavelength_nm", "standard_protein", "reagent_batch"],
            "required_info": ["wavelength_nm", "standard_protein"],
        }

    def load_demo_dataset(self) -> tuple[RunMetadata, list[ObservationRow]]:
        rows = load_observations_from_csv(FIXTURE_CSV)
        meta = RunMetadata(
            run_id="DEMO-BRAD-01",
            exp_id=self.exp_id,
            course_name="生物化學實驗",
            group_id="Group_03",
            method_version="Bradford",
            conditions={
                "assay_method": "Bradford",
                "wavelength_nm": 595,
                "standard_protein": "BSA",
                "reagent_batch": "LOT-2026A",
                "reaction_time_min": 10,
                "concentration_unit": "mg/mL",
            },
            is_synthetic_demo=True,
        )
        return meta, rows

    def analyze(self, rows: list[ObservationRow], metadata: RunMetadata) -> AnalysisSummary:
        return analyze_bradford(rows, metadata)

    def get_diagnostic_rules(self) -> list[dict[str, Any]]:
        topics = [
            ("資料來源", "是否已確認本次數據的來源？", "資料來源待核對"),
            ("空白紀錄", "是否保留同次空白的量測紀錄？", "空白紀錄待核對"),
            ("標準品", "是否已記錄每個標準品的已知濃度？", "標準濃度待核對"),
            ("稀釋紀錄", "是否已記錄未知樣本的稀釋倍數？", "稀釋紀錄待核對"),
            ("重複識別", "是否已區分生物重複與技術重複？", "重複識別待核對"),
            ("偏離點", "是否保留所有偏離趨勢的原始觀測？", "原始觀測待核對"),
            ("方法版本", "是否已確認方法版本與操作紀錄一致？", "方法版本待核對"),
            ("適用範圍", "未知樣本訊號是否落在標準資料支持的範圍內？", "適用範圍待核對"),
        ]
        return [{"question_id": f"BRAD-Q{index}", "phenomenon": f"請核對{topic}。",
                 "causes": [cause], "prompt": prompt}
                for index, (topic, prompt, cause) in enumerate(topics, start=1)]
