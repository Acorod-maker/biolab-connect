"""單元測試：稀釋與 PCR 配液計算器（Web + tkinter 共用核心）(TASKS.md -> 4-1)"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

from flask import Flask

from core.prep.calculator import (
    calculate_dilution,
    calculate_pcr_master_mix,
    convert_concentration,
)
from gui.prep_tkinter import run_dilution_calculation, run_pcr_calculation

try:
    from web.routes_prep import bp_prep
except ModuleNotFoundError:
    # 允許在尚未安裝全部選用套件（如 openpyxl）的環境下仍可單獨驗證 routes_prep
    _routes_path = Path(__file__).resolve().parent.parent / "web" / "routes_prep.py"
    _spec = importlib.util.spec_from_file_location("routes_prep_standalone", _routes_path)
    assert _spec is not None and _spec.loader is not None
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    bp_prep = _mod.bp_prep


class TestPrepCalculatorCore(unittest.TestCase):
    """核心算式 (core/prep/calculator.py) 測試。"""

    def test_basic_dilution_same_unit(self) -> None:
        plan = calculate_dilution(10.0, 2.0, 5.0, conc_unit="mg/mL", volume_unit="mL")
        self.assertEqual(plan.take_stock_volume, 1.0)
        self.assertEqual(plan.add_solvent_volume, 4.0)
        self.assertEqual(plan.volume_unit, "mL")
        self.assertIsNone(plan.warning)

    def test_cross_unit_dilution_conversion(self) -> None:
        # 10 mM = 10000 uM; C2 = 50 uM; V2 = 10 mL -> V1 = 0.05 mL = 50 uL (no <1 uL warning)
        plan = calculate_dilution(
            stock_conc=10.0,
            target_conc=50.0,
            final_volume=10.0,
            volume_unit="mL",
            stock_conc_unit="mM",
            target_conc_unit="µM",
        )
        self.assertEqual(plan.take_stock_volume, 0.05)
        self.assertEqual(plan.add_solvent_volume, 9.95)
        self.assertEqual(plan.conc_unit, "mM → µM")
        self.assertIsNone(plan.warning)

    def test_low_pipette_volume_warning(self) -> None:
        # 100 mM -> 10 uM in 100 uL => V1 = 0.01 uL (< 1 uL)
        plan = calculate_dilution(
            stock_conc=100.0,
            target_conc=10.0,
            final_volume=100.0,
            volume_unit="µL",
            stock_conc_unit="mM",
            target_conc_unit="µM",
        )
        self.assertAlmostEqual(plan.take_stock_volume, 0.01, places=4)
        self.assertIsNotNone(plan.warning)
        self.assertIn("中間稀釋", plan.warning)

    def test_zero_target_conc_blank_warning(self) -> None:
        plan = calculate_dilution(10.0, 0.0, 5.0)
        self.assertEqual(plan.take_stock_volume, 0.0)
        self.assertEqual(plan.add_solvent_volume, 5.0)
        self.assertIsNotNone(plan.warning)
        self.assertIn("Blank", plan.warning)

    def test_dilution_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            calculate_dilution(2.0, 5.0, 10.0)  # C2 > C1
        with self.assertRaises(ValueError):
            calculate_dilution(0.0, 1.0, 10.0)  # C1 <= 0
        with self.assertRaises(ValueError):
            calculate_dilution(10.0, 2.0, -5.0)  # V2 <= 0
        with self.assertRaises(ValueError):
            # Incompatible dimensions: mg/mL vs mM
            calculate_dilution(10.0, 2.0, 5.0, stock_conc_unit="mg/mL", target_conc_unit="mM")
        with self.assertRaises(ValueError):
            convert_concentration(1.0, "mg/mL", "M")

    def test_pcr_default_2x_master_mix(self) -> None:
        plan = calculate_pcr_master_mix(
            reaction_count=8,
            per_tube_volume_ul=25.0,
            template_ul=2.0,
            overage_factor=1.1,
        )
        self.assertEqual(plan.reaction_count, 8)
        self.assertEqual(plan.per_tube_template_ul, 2.0)
        by_name = {c["name"]: c for c in plan.shared_components}
        self.assertEqual(by_name["2X PCR Master Mix"]["per_tube_ul"], 12.5)
        self.assertEqual(by_name["2X PCR Master Mix"]["total_ul"], 110.0)
        self.assertEqual(by_name["Nuclease-free Water"]["per_tube_ul"], 8.5)
        self.assertEqual(by_name["Nuclease-free Water"]["total_ul"], 74.8)
        # Shared components per tube + template == per_tube_volume_ul
        shared_sum = sum(c["per_tube_ul"] for c in plan.shared_components)
        self.assertAlmostEqual(shared_sum + plan.per_tube_template_ul, 25.0, places=3)

    def test_pcr_separate_reagents_and_low_vol_warning(self) -> None:
        # 2 reactions * 1.1 = 2.2 => Polymerase 0.125 * 2.2 = 0.28 uL (< 1 uL)
        plan = calculate_pcr_master_mix(
            reaction_count=2,
            per_tube_volume_ul=25.0,
            template_ul=2.0,
            overage_factor=1.1,
            preset="separate_reagents",
        )
        poly = next(c for c in plan.shared_components if "Polymerase" in c["name"])
        self.assertTrue(poly["low_volume_warning"])
        self.assertTrue(any("移液精度警示" in n for n in plan.notes))
        shared_sum = sum(c["per_tube_ul"] for c in plan.shared_components)
        self.assertAlmostEqual(shared_sum + plan.per_tube_template_ul, 25.0, places=3)

    def test_pcr_custom_components(self) -> None:
        plan = calculate_pcr_master_mix(
            reaction_count=5,
            per_tube_volume_ul=20.0,
            template_ul=1.0,
            overage_factor=1.2,
            custom_components=[
                {"name": "5X Buffer", "stock_conc": 5.0, "target_conc": 1.0, "unit": "X"},
                {"name": "Primer Mix", "per_tube_ul": 2.0},
            ],
        )
        by_name = {c["name"]: c for c in plan.shared_components}
        self.assertEqual(by_name["5X Buffer"]["per_tube_ul"], 4.0)
        self.assertEqual(by_name["5X Buffer"]["total_ul"], 24.0)
        self.assertEqual(by_name["Primer Mix"]["per_tube_ul"], 2.0)
        self.assertEqual(by_name["Nuclease-free Water"]["per_tube_ul"], 13.0)

    def test_pcr_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            calculate_pcr_master_mix(0)
        with self.assertRaises(ValueError):
            calculate_pcr_master_mix(4, overage_factor=0.9)
        with self.assertRaises(ValueError):
            calculate_pcr_master_mix(4, per_tube_volume_ul=10.0, template_ul=10.0)


class TestWebAndGuiSingleSourceConsistency(unittest.TestCase):
    """驗證 Web (/prep) 與 tkinter GUI 呼叫同一核心函式且結果完全一致。"""

    def setUp(self) -> None:
        app = Flask(
            __name__,
            template_folder="../web/templates",
            static_folder="../web/static",
        )
        app.register_blueprint(bp_prep)
        # 提供 base.html 使用到的 home.index 路由端點
        app.add_url_rule("/", endpoint="home.index", view_func=lambda: "home")
        app.testing = True
        self.client = app.test_client()

    def test_web_and_gui_dilution_identical(self) -> None:
        core_plan = calculate_dilution(
            stock_conc=20.0,
            target_conc=500.0,
            final_volume=10.0,
            volume_unit="mL",
            stock_conc_unit="mM",
            target_conc_unit="µM",
        )
        gui_plan = run_dilution_calculation("20.0", "mM", "500.0", "µM", "10.0", "mL")
        self.assertEqual(core_plan.to_dict(), gui_plan.to_dict())

        resp = self.client.post(
            "/prep",
            data={
                "form_type": "dilution",
                "stock_conc": "20.0",
                "stock_conc_unit": "mM",
                "target_conc": "500.0",
                "target_conc_unit": "µM",
                "final_volume": "10.0",
                "volume_unit": "mL",
            },
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn(f"{core_plan.take_stock_volume} {core_plan.volume_unit}", html)
        self.assertIn(f"{core_plan.add_solvent_volume} {core_plan.volume_unit}", html)

    def test_web_and_gui_pcr_identical(self) -> None:
        core_plan = calculate_pcr_master_mix(
            reaction_count=10,
            per_tube_volume_ul=50.0,
            template_ul=4.0,
            overage_factor=1.1,
            preset="separate_reagents",
        )
        gui_plan = run_pcr_calculation("separate_reagents", "10", "50.0", "4.0", "1.1")
        self.assertEqual(core_plan.to_dict(), gui_plan.to_dict())

        resp = self.client.post(
            "/prep",
            data={
                "form_type": "pcr",
                "preset": "separate_reagents",
                "reaction_count": "10",
                "per_tube_volume_ul": "50.0",
                "template_ul": "4.0",
                "overage_factor": "1.1",
            },
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("10X Reaction Buffer", html)
        for comp in core_plan.shared_components:
            self.assertIn(str(comp["total_ul"]), html)

    def test_web_get_renders_page(self) -> None:
        resp = self.client.get("/prep")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("溶液稀釋與 PCR Master Mix 配液計算器", html)


if __name__ == "__main__":
    unittest.main()
