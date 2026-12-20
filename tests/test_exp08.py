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

    def test_plate_path_length_and_time_unit_conversion(self) -> None:
        meta, rows = self.plugin.load_demo_dataset()
        meta.conditions["path_length_mode"] = "96 孔盤 (~0.5 cm 光徑，線性上限 ~0.5)"
        meta.conditions["time_unit"] = "hr"
        rows_with_min = [
            ObservationRow(
                r.run_id, r.group_id, r.sample_id, r.sample_role,
                r.biological_repeat_id, r.technical_repeat_id,
                r.value, r.unit, r.known_conc, r.dilution_factor,
                time_min=r.time_min, extra={"time_unit": "min"},
            )
            for r in rows
        ]
        summary = self.plugin.analyze(rows_with_min, meta)
        codes = {f.code for f in summary.quality_flags}
        self.assertIn("PATH_LENGTH_PLATE_NOTE", codes)
        self.assertIn("HIGH_OD_UNDILUTED", codes)
        # Doubling time ~30 min == ~0.5 hr
        self.assertIsNotNone(summary.metrics["doubling_time"])
        self.assertAlmostEqual(summary.metrics["doubling_time"], 0.5, delta=0.1)


if __name__ == "__main__":
    unittest.main()
