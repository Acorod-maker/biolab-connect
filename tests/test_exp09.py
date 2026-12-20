"""單元測試：實驗九 蛋白質純化與分餾卡帶 (TASKS.md -> 3-9)"""

import unittest

from contracts.schemas import ObservationRow, RunMetadata
from experiments.exp09_purification.plugin import Exp09PurificationPlugin


class TestExp09Purification(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = Exp09PurificationPlugin()

    def test_demo_dataset_purification_table(self) -> None:
        self.assertTrue(self.plugin.is_implemented)
        meta, rows = self.plugin.load_demo_dataset()
        summary = self.plugin.analyze(rows, meta)

        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.metrics["step_count"], 4)
        self.assertGreater(summary.metrics["final_purification_fold"], 10.0)
        self.assertLess(summary.metrics["final_yield_pct"], 100.0)

    def test_recovery_over_100_warning(self) -> None:
        rows = [
            ObservationRow("R9", "G1", "Crude Extract", "reference", "B1", "T1", 10.0, "U/mL", known_conc=10.0, extra={"volume_ml": 50.0}),
            ObservationRow("R9", "G1", "Step-2", "unknown", "B1", "T1", 30.0, "U/mL", known_conc=5.0, extra={"volume_ml": 20.0}),
        ]
        meta = RunMetadata(
            run_id="R9",
            exp_id="exp09_purification",
            course_name="生化實驗",
            group_id="G1",
            method_version="Standard Purification Table",
            conditions={"baseline_step": "Crude Extract"},
        )
        summary = self.plugin.analyze(rows, meta)
        codes = {f.code for f in summary.quality_flags}
        self.assertIn("RECOVERY_OVER_100", codes)

    def test_missing_volume_does_not_fabricate_yield(self) -> None:
        rows = [
            ObservationRow("R10", "G1", "Crude Extract", "reference", "B1", "T1", 12.0, "U/mL", known_conc=6.0, extra={"volume_ml": 100.0}),
            ObservationRow("R10", "G1", "Ion-Exchange", "unknown", "B1", "T1", 40.0, "U/mL", known_conc=2.0, extra={}),
        ]
        meta = RunMetadata(
            run_id="R10",
            exp_id="exp09_purification",
            course_name="生化實驗",
            group_id="G1",
            method_version="Standard Purification Table",
            conditions={"baseline_step": "Crude Extract"},
        )
        summary = self.plugin.analyze(rows, meta)
        self.assertEqual(summary.status, "needs_info")
        self.assertIn("volume_ml", summary.missing_fields)
        step2 = summary.result_table[1]
        self.assertIsNone(step2["體積 (mL)"])
        self.assertIsNone(step2["總蛋白 (mg)"])
        self.assertIsNone(step2["總活性 (U)"])
        self.assertIsNone(step2["累計回收率 (%)"])
        # Specific activity (40 / 2 = 20 U/mg) and fold (20 / 2 = 10x) remain valid without volume
        self.assertEqual(step2["比活性 (U/mg)"], 20.0)
        self.assertEqual(step2["純化倍數"], 10.0)


if __name__ == "__main__":
    unittest.main()
