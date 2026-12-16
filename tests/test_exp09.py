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


if __name__ == "__main__":
    unittest.main()
