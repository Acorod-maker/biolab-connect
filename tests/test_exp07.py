"""單元測試：實驗七 qPCR 相對表現量卡帶 (TASKS.md -> 3-7)"""

import unittest

from contracts.schemas import ObservationRow, RunMetadata
from experiments.exp07_qpcr.plugin import Exp07QpcrPlugin


class TestExp07Qpcr(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = Exp07QpcrPlugin()

    def test_demo_dataset_ddcq(self) -> None:
        self.assertTrue(self.plugin.is_implemented)
        meta, rows = self.plugin.load_demo_dataset()
        summary = self.plugin.analyze(rows, meta)

        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.metrics["biological_n"], 4)
        treat_row = next(r for r in summary.result_table if r["組別"] == "Treat")
        self.assertGreater(treat_row["相對表現倍數"], 3.0)

    def test_cq_zero_forbidden_and_ntc_warning(self) -> None:
        rows = [
            ObservationRow("R7", "G1", "Ctrl-1", "reference", "B1", "T1", 18.0, "Cq", extra={"gene_name": "GAPDH", "group_name": "Control"}),
            ObservationRow("R7", "G1", "Ctrl-1", "unknown", "B1", "T1", 24.0, "Cq", extra={"gene_name": "Target", "group_name": "Control"}),
            ObservationRow("R7", "G1", "Treat-1", "unknown", "B2", "T1", 0.0, "Cq", extra={"gene_name": "Target", "group_name": "Treat"}),
            ObservationRow("R7", "G1", "NTC-1", "negative_ctrl", "C0", "T1", 31.5, "Cq", extra={"gene_name": "Target", "group_name": "NTC"}),
        ]
        meta = RunMetadata(
            run_id="R7",
            exp_id="exp07_qpcr",
            course_name="生化實驗",
            group_id="G1",
            method_version="2^(-ΔΔCq) 經典法",
            conditions={"reference_gene": "GAPDH", "calibrator_group": "Control"},
        )
        summary = self.plugin.analyze(rows, meta)
        self.assertEqual(summary.status, "error")
        codes = {f.code for f in summary.quality_flags}
        self.assertIn("CQ_ZERO_FORBIDDEN", codes)
        self.assertIn("NTC_AMPLIFICATION", codes)


if __name__ == "__main__":
    unittest.main()
