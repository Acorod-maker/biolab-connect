"""單元測試：實驗六 SDS-PAGE／Western blot 卡帶 (TASKS.md -> 3-6)"""

import unittest

from contracts.schemas import ObservationRow, RunMetadata
from experiments.exp06_western_blot.plugin import Exp06WesternBlotPlugin


class TestExp06WesternBlot(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = Exp06WesternBlotPlugin()

    def test_demo_dataset_normalization_and_saturation_retained(self) -> None:
        self.assertTrue(self.plugin.is_implemented)
        meta, rows = self.plugin.load_demo_dataset()
        summary = self.plugin.analyze(rows, meta)

        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.metrics["biological_n"], 6)
        self.assertFalse(summary.metrics["single_membrane_warning"])

        flag_codes = {f.code for f in summary.quality_flags}
        self.assertIn("SIGNAL_SATURATED", flag_codes)

        # Saturated point (Drug-High-2) must be retained in both table and plot
        sat_row = next(r for r in summary.result_table if r["sample_id"] == "Drug-High-2")
        self.assertEqual(sat_row["saturation_flag"], "過曝警示")
        self.assertIsNotNone(sat_row["fold_change"])

    def test_single_membrane_guard_and_unstable_loading_ctrl(self) -> None:
        rows = [
            ObservationRow("R3", "G1", "Ctrl-1", "reference", "Bio-1", "T1", 100.0, "AU", known_conc=100.0, lane_id="L1", extra={"membrane_id": "M1"}),
            ObservationRow("R3", "G1", "Ctrl-2", "reference", "Bio-1", "T2", 105.0, "AU", known_conc=180.0, lane_id="L2", extra={"membrane_id": "M1"}),
            ObservationRow("R3", "G1", "Treat-1", "unknown", "Bio-1", "T3", 210.0, "AU", known_conc=95.0, lane_id="L3", extra={"membrane_id": "M1"}),
        ]
        meta = RunMetadata(
            run_id="R3",
            exp_id="exp06_western_blot",
            course_name="生化實驗",
            group_id="G1",
            method_version="Western Blot (Housekeeping Normalization)",
            conditions={
                "normalization_mode": "Housekeeping 內參蛋白正規化",
                "background_mode": "已於 ImageJ 扣背景 (raw=net)",
                "saturation_bit_depth": "8-bit (上限 255)",
            },
        )
        summary = self.plugin.analyze(rows, meta)
        flag_codes = {f.code for f in summary.quality_flags}
        self.assertIn("SINGLE_MEMBRANE_WARNING", flag_codes)
        self.assertIn("UNSTABLE_LOADING_CONTROL", flag_codes)
        self.assertTrue(summary.metrics["single_membrane_warning"])


if __name__ == "__main__":
    unittest.main()
