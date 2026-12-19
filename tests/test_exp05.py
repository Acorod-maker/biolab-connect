"""單元測試：實驗五 PCR 配液與 DNA 電泳卡帶 (TASKS.md -> 3-5)"""

import unittest

from contracts.schemas import ObservationRow, RunMetadata
from experiments.exp05_pcr_gel.plugin import Exp05PcrGelPlugin


class TestExp05PcrGel(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = Exp05PcrGelPlugin()

    def test_demo_dataset_local_bracketing_and_master_mix(self) -> None:
        self.assertTrue(self.plugin.is_implemented)
        meta, rows = self.plugin.load_demo_dataset()
        summary = self.plugin.analyze(rows, meta)

        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.metrics["calibration_mode"], "local_bracketing")
        self.assertIn("master_mix_plan", summary.metrics)
        self.assertEqual(summary.metrics["master_mix_plan"]["reaction_count"], 8)

        wt_row = next(r for r in summary.result_table if r["sample_id"] == "Sample-WT")
        self.assertIsNotNone(wt_row["estimated_bp"])
        self.assertGreater(wt_row["estimated_bp"], 450)
        self.assertLess(wt_row["estimated_bp"], 550)

        flag_codes = {f.code for f in summary.quality_flags}
        self.assertIn("PRIMER_DIMER_SUSPECTED", flag_codes)

    def test_ntc_contamination_and_no_extrapolation(self) -> None:
        rows = [
            ObservationRow("R2", "G1", "LAD-1000", "marker", "M0", "T1", 20.0, "mm", known_conc=1000.0, lane_id="L1"),
            ObservationRow("R2", "G1", "LAD-500", "marker", "M0", "T1", 28.0, "mm", known_conc=500.0, lane_id="L1"),
            ObservationRow("R2", "G1", "LAD-100", "marker", "M0", "T1", 40.0, "mm", known_conc=100.0, lane_id="L1"),
            ObservationRow("R2", "G1", "NTC", "negative_ctrl", "C0", "T1", 28.0, "mm", lane_id="L2"),
            ObservationRow("R2", "G1", "POS", "positive_ctrl", "C1", "T1", 0.0, "mm", lane_id="L3"),
            ObservationRow("R2", "G1", "TOO-BIG", "unknown", "B1", "T1", 10.0, "mm", lane_id="L4"),
        ]
        meta = RunMetadata(
            run_id="R2",
            exp_id="exp05_pcr_gel",
            course_name="生化實驗",
            group_id="G1",
            method_version="Colony PCR",
            conditions={
                "calibration_mode": "全段線性回歸 (Global Log-Linear)",
                "distance_unit": "mm",
                "reaction_count": 4,
            },
        )
        summary = self.plugin.analyze(rows, meta)
        flag_codes = {f.code for f in summary.quality_flags}
        self.assertIn("NTC_CONTAMINATION", flag_codes)
        self.assertIn("POS_CTRL_FAILED", flag_codes)
        self.assertIn("OUT_OF_LADDER_RANGE", flag_codes)

        too_big = next(r for r in summary.result_table if r["sample_id"] == "TOO-BIG")
        self.assertIsNone(too_big["estimated_bp"])
        self.assertIn("異常", summary.metrics["pos_ctrl_status"])
        self.assertIn("異常", summary.metrics["ntc_status"])

    def test_inline_pcr_prep_api_and_zh_gel_csv(self) -> None:
        from web.app import create_app

        app = create_app()
        client = app.test_client()
        resp = client.post("/api/pcr-prep", json={
            "preset": "2x_master_mix",
            "reaction_count": 8,
            "per_tube_volume_ul": 25,
            "template_ul": 2,
            "overage_factor": 1.1,
        })
        self.assertEqual(resp.status_code, 200)
        plan = resp.get_json()
        self.assertEqual(plan["reaction_count"], 8)
        self.assertTrue(any(c["name"] == "2X PCR Master Mix" for c in plan["shared_components"]))

        page = client.get("/experiment/exp05_pcr_gel").get_data(as_text=True)
        self.assertIn("PCR Master Mix 即時試算", page)
        self.assertIn("Ladder 已知大小 (bp)", page)
        self.assertIn("電泳膠圖與估算設定", page)


if __name__ == "__main__":
    unittest.main()
