"""單元測試：實驗八 微生物生長曲線 OD600 卡帶 (TASKS.md -> 3-8)"""

import unittest

from contracts.schemas import ObservationRow, RunMetadata
from experiments.exp08_growth_curve.plugin import Exp08GrowthCurvePlugin


class TestExp08GrowthCurve(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = Exp08GrowthCurvePlugin()

    def test_demo_dataset_growth_rate_and_high_od_flag(self) -> None:
        self.assertTrue(self.plugin.is_implemented)
        meta, rows = self.plugin.load_demo_dataset()
        summary = self.plugin.analyze(rows, meta)

        self.assertEqual(summary.status, "ok")
        self.assertGreater(summary.metrics["growth_rate_mu"], 0.0)
        self.assertIsNotNone(summary.metrics["doubling_time"])
        self.assertGreater(summary.metrics["r_squared"], 0.95)

        codes = {f.code for f in summary.quality_flags}
        self.assertIn("HIGH_OD_UNDILUTED", codes)

    def test_manual_window_mode(self) -> None:
        meta, rows = self.plugin.load_demo_dataset()
        meta.conditions["exp_phase_mode"] = "手動指定時間區間"
        meta.conditions["exp_start_time"] = 60
        meta.conditions["exp_end_time"] = 180
        summary = self.plugin.analyze(rows, meta)
        self.assertEqual(summary.metrics["exp_window"], [60.0, 180.0])


if __name__ == "__main__":
    unittest.main()
