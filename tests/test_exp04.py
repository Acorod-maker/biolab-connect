"""單元測試：實驗四 ELISA 卡帶 (TASKS.md -> 3-4)"""

import unittest

from contracts.schemas import ObservationRow, RunMetadata
from experiments.exp04_elisa.plugin import Exp04ElisaPlugin


class TestExp04Elisa(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = Exp04ElisaPlugin()

    def test_demo_dataset_4pl_and_heatmap(self) -> None:
        self.assertTrue(self.plugin.is_implemented)
        meta, rows = self.plugin.load_demo_dataset()
        summary = self.plugin.analyze(rows, meta)

        self.assertEqual(summary.status, "ok")
        self.assertGreater(summary.metrics["r_squared"], 0.98)
        self.assertTrue(summary.metrics["has_plate_heatmap"])
        figures = summary.plotly_payload.get("figures", [])
        heatmap_types = [
            t.get("type", "scatter")
            for fig in figures
            for t in fig.get("traces", [])
        ]
        self.assertIn("heatmap", heatmap_types)
        # Main 4PL figure stays pure scatter/line (no categorical heatmap mixed on log-X axis)
        main_trace_types = [t.get("type", "scatter") for t in summary.plotly_payload["traces"]]
        self.assertNotIn("heatmap", main_trace_types)

        # Out-of-range sample (UNK-High) must NOT be extrapolated
        high_row = next(r for r in summary.result_table if r["sample_id"] == "UNK-High")
        self.assertIsNone(high_row["sample_conc_ng_ml"])
        flag_codes = {f.code for f in summary.quality_flags}
        self.assertIn("OUT_OF_RANGE", flag_codes)

    def test_no_well_pos_does_not_fabricate_heatmap(self) -> None:
        meta, rows = self.plugin.load_demo_dataset()
        no_well_rows = [
            ObservationRow(
                r.run_id, r.group_id, r.sample_id, r.sample_role,
                r.biological_repeat_id, r.technical_repeat_id,
                r.value, r.unit, r.known_conc, r.dilution_factor, well_pos=None,
            )
            for r in rows
        ]
        summary = self.plugin.analyze(no_well_rows, meta)
        self.assertFalse(summary.metrics["has_plate_heatmap"])
        all_types = [t.get("type", "scatter") for t in summary.plotly_payload["traces"]] + [
            t.get("type", "scatter")
            for fig in summary.plotly_payload.get("figures", [])
            for t in fig.get("traces", [])
        ]
        self.assertNotIn("heatmap", all_types)

    def test_competitive_elisa_and_missing_dilution(self) -> None:
        rows = [
            ObservationRow("R1", "G1", "S1", "standard", "B1", "T1", 2.2, "OD", known_conc=1.0),
            ObservationRow("R1", "G1", "S2", "standard", "B2", "T1", 1.6, "OD", known_conc=5.0),
            ObservationRow("R1", "G1", "S3", "standard", "B3", "T1", 0.9, "OD", known_conc=20.0),
            ObservationRow("R1", "G1", "S4", "standard", "B4", "T1", 0.3, "OD", known_conc=100.0),
            ObservationRow("R1", "G1", "UNK-1", "unknown", "Bio1", "T1", 1.25, "OD", dilution_factor=None),
        ]
        meta = RunMetadata(
            run_id="R1",
            exp_id="exp04_elisa",
            course_name="生化實驗",
            group_id="G1",
            method_version="Competitive ELISA (4PL)",
            conditions={
                "assay_type": "Competitive (競爭法，反相關)",
                "curve_model": "4PL (四參數對數曲線)",
                "blank_handling": "儀器已預扣空白",
            },
        )
        summary = self.plugin.analyze(rows, meta)
        self.assertEqual(summary.status, "needs_info")
        self.assertIn("dilution_factor", summary.missing_fields)
        unk = summary.result_table[0]
        self.assertIsNotNone(unk["sample_conc_ng_ml"])
        self.assertIsNone(unk["stock_conc_ng_ml"])


if __name__ == "__main__":
    unittest.main()
