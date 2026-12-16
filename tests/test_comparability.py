"""單元測試：跨組「四態可比較性檢查」引擎與去識別化摘要 (TASKS.md -> 2-1)"""

from __future__ import annotations

import json
import unittest

from contracts.schemas import RunMetadata
from core.comparability import (
    build_deidentified_comparison_summary,
    check_batch_comparability,
    check_comparability,
    deidentify_run_metadata,
)

BRADFORD_KEYS = {
    "must_match": ["assay_method"],
    "stratify_if_diff": ["wavelength_nm", "standard_protein", "reagent_batch"],
    "required_info": ["wavelength_nm", "standard_protein"],
}

PCR_GEL_KEYS = {
    "must_match": ["gel_id"],
    "stratify_if_diff": ["gel_percent", "calibration_mode", "distance_unit"],
    "required_info": ["gel_id", "gel_percent"],
}


class TestComparabilityFourStates(unittest.TestCase):
    """驗證四態可比較性檢查之所有狀態與優先順序。"""

    def test_comparable_with_value_normalization(self) -> None:
        run_a = RunMetadata(
            run_id="RUN-A",
            exp_id="exp01_bradford",
            course_name="生物化學實驗",
            group_id="Group_01",
            method_version="Bradford",
            conditions={
                "assay_method": "Bradford",
                "wavelength_nm": 595,
                "standard_protein": "BSA",
                "reagent_batch": "LOT-2026A",
            },
        )
        run_b = RunMetadata(
            run_id="RUN-B",
            exp_id="exp01_bradford",
            course_name="生物化學實驗",
            group_id="Group_02",
            method_version=" bradford ",
            conditions={
                "assay_method": "BRADFORD",
                "wavelength_nm": "595.0",
                "standard_protein": " bsa ",
                "reagent_batch": "lot-2026a",
            },
        )
        res = check_comparability(run_a, run_b, BRADFORD_KEYS)
        self.assertEqual(res.state, "comparable")
        self.assertEqual(res.state_label, "可直接比較")
        self.assertTrue(res.allow_merge_fit)
        self.assertEqual(res.diff_fields, [])

    def test_incomparable_blocks_bradford_vs_bca(self) -> None:
        run_bradford = RunMetadata(
            run_id="RUN-BRAD",
            exp_id="exp01_bradford",
            course_name="生物化學實驗",
            group_id="Group_01",
            method_version="Bradford",
            conditions={"assay_method": "Bradford", "wavelength_nm": 595, "standard_protein": "BSA"},
        )
        run_bca = RunMetadata(
            run_id="RUN-BCA",
            exp_id="exp01_bradford",
            course_name="生物化學實驗",
            group_id="Group_02",
            method_version="BCA",
            conditions={"assay_method": "BCA", "wavelength_nm": 562, "standard_protein": "BSA"},
        )
        res = check_comparability(run_bradford, run_bca, BRADFORD_KEYS)
        self.assertEqual(res.state, "incomparable")
        self.assertEqual(res.state_label, "不適合比較")
        self.assertFalse(res.allow_merge_fit)
        diff_keys = {d["field"] for d in res.diff_fields}
        self.assertIn("method_version", diff_keys)
        self.assertIn("assay_method", diff_keys)

    def test_incomparable_blocks_cross_gel_pcr(self) -> None:
        gel1 = RunMetadata(
            run_id="PCR-1",
            exp_id="exp05_pcr_gel",
            course_name="生化",
            group_id="G1",
            method_version="Endpoint PCR + Agarose Gel",
            conditions={"gel_id": "GEL-01", "gel_percent": 1.5, "calibration_mode": "局部兩點內插", "distance_unit": "mm"},
        )
        gel2 = RunMetadata(
            run_id="PCR-2",
            exp_id="exp05_pcr_gel",
            course_name="生化",
            group_id="G2",
            method_version="Endpoint PCR + Agarose Gel",
            conditions={"gel_id": "GEL-02", "gel_percent": 1.5, "calibration_mode": "局部兩點內插", "distance_unit": "mm"},
        )
        res = check_comparability(gel1, gel2, PCR_GEL_KEYS)
        self.assertEqual(res.state, "incomparable")
        self.assertFalse(res.allow_merge_fit)
        self.assertEqual(res.diff_fields[0]["field"], "gel_id")

    def test_incomparable_blocks_different_experiments(self) -> None:
        run_1 = RunMetadata("R1", "exp01_bradford", "生化", "G1", "Bradford", {"wavelength_nm": 595})
        run_2 = RunMetadata("R2", "exp04_elisa", "生化", "G2", "4PL", {"wavelength_nm": 450})
        res = check_comparability(run_1, run_2, BRADFORD_KEYS)
        self.assertEqual(res.state, "incomparable")
        self.assertFalse(res.allow_merge_fit)
        self.assertTrue(any(d["field"] == "exp_id" for d in res.diff_fields))

    def test_insufficient_info_collects_all_missing_fields(self) -> None:
        run_ok = RunMetadata(
            "R1",
            "exp01_bradford",
            "生化",
            "G1",
            "Bradford",
            {"assay_method": "Bradford", "wavelength_nm": 595, "standard_protein": "BSA"},
        )
        run_missing = RunMetadata(
            "R2",
            "exp01_bradford",
            "生化",
            "G2",
            "Bradford",
            {"assay_method": "Bradford", "wavelength_nm": None, "standard_protein": "未填"},
        )
        res = check_comparability(run_ok, run_missing, BRADFORD_KEYS)
        self.assertEqual(res.state, "insufficient_info")
        self.assertEqual(res.state_label, "資訊不足")
        self.assertFalse(res.allow_merge_fit)
        missing_fields = {d["field"] for d in res.diff_fields}
        self.assertEqual(missing_fields, {"wavelength_nm", "standard_protein"})

    def test_stratified_detects_batch_and_standard_differences(self) -> None:
        run_a = RunMetadata(
            "R1",
            "exp01_bradford",
            "生化",
            "G1",
            "Bradford",
            {"assay_method": "Bradford", "wavelength_nm": 595, "standard_protein": "BSA", "reagent_batch": "LOT-A"},
        )
        run_b = RunMetadata(
            "R2",
            "exp01_bradford",
            "生化",
            "G2",
            "Bradford",
            {"assay_method": "Bradford", "wavelength_nm": 595, "standard_protein": "IgG", "reagent_batch": "LOT-B"},
        )
        res = check_comparability(run_a, run_b, BRADFORD_KEYS)
        self.assertEqual(res.state, "stratified")
        self.assertEqual(res.state_label, "需分層比較")
        self.assertFalse(res.allow_merge_fit)
        diff_keys = {d["field"] for d in res.diff_fields}
        self.assertEqual(diff_keys, {"standard_protein", "reagent_batch"})


class TestDeidentifiedSummaryAndBatch(unittest.TestCase):
    """驗證去識別化摘要不會外洩組別／個人識別資訊，並支援多組批次比對。"""

    def test_deidentified_summary_strips_identifiers(self) -> None:
        run_a = RunMetadata(
            run_id="SECRET-RUN-991",
            exp_id="exp01_bradford",
            course_name="114-2 週四生化實驗甲班",
            group_id="B14B02020_王奕翔",
            method_version="Bradford",
            conditions={
                "assay_method": "Bradford",
                "wavelength_nm": 595,
                "standard_protein": "BSA",
                "reagent_batch": "LOT-A",
                "operator_name": "王小明",
                "student_id": "B14B99999",
            },
        )
        run_b = RunMetadata(
            run_id="SECRET-RUN-992",
            exp_id="exp01_bradford",
            course_name="114-2 週四生化實驗甲班",
            group_id="Group_09_Sensitive",
            method_version="Bradford",
            conditions={
                "assay_method": "Bradford",
                "wavelength_nm": 595,
                "standard_protein": "IgG",
                "reagent_batch": "LOT-A",
            },
        )

        profile = deidentify_run_metadata(run_a, alias="匿名版本 A")
        self.assertNotIn("operator_name", profile["conditions"])
        self.assertNotIn("student_id", profile["conditions"])

        summary = build_deidentified_comparison_summary(run_a, run_b, BRADFORD_KEYS)
        serialized = json.dumps(summary, ensure_ascii=False)
        self.assertTrue(summary["is_deidentified"])
        self.assertEqual(summary["state"], "stratified")
        self.assertFalse(summary["allow_merge_fit"])
        for forbidden in ("SECRET-RUN-991", "SECRET-RUN-992", "B14B02020_王奕翔", "Group_09_Sensitive", "王小明", "B14B99999"):
            self.assertNotIn(forbidden, serialized)

    def test_batch_comparability_picks_strictest_state(self) -> None:
        r1 = RunMetadata("R1", "exp01_bradford", "生化", "G1", "Bradford", {"assay_method": "Bradford", "wavelength_nm": 595, "standard_protein": "BSA", "reagent_batch": "L1"})
        r2 = RunMetadata("R2", "exp01_bradford", "生化", "G2", "Bradford", {"assay_method": "Bradford", "wavelength_nm": 595, "standard_protein": "IgG", "reagent_batch": "L1"})
        r3 = RunMetadata("R3", "exp01_bradford", "生化", "G3", "BCA", {"assay_method": "BCA", "wavelength_nm": 562, "standard_protein": "BSA", "reagent_batch": "L1"})

        batch = check_batch_comparability([r1, r2, r3], BRADFORD_KEYS, deidentify=True)
        self.assertEqual(batch["run_count"], 3)
        self.assertEqual(batch["pair_count"], 3)
        self.assertEqual(batch["overall_state"], "incomparable")
        self.assertFalse(batch["allow_merge_fit"])

        with self.assertRaises(ValueError):
            check_batch_comparability([r1], BRADFORD_KEYS)


if __name__ == "__main__":
    unittest.main()
