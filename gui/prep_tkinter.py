"""
離線桌面配液小工具 (gui/prep_tkinter.py)
對應任務卡：TASKS.md -> 4-1

直接呼叫 `core.prep.calculator`，確保與網頁版 (`/prep`) 算式 100% 同源。
執行方式：`python -m gui.prep_tkinter`
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from contracts.schemas import DilutionPlan, PcrMasterMixPlan
from core.prep.calculator import (
    CONC_UNITS,
    PCR_PRESETS,
    VOLUME_UNITS,
    calculate_dilution,
    calculate_pcr_master_mix,
)


def run_dilution_calculation(
    stock_conc: str,
    stock_conc_unit: str,
    target_conc: str,
    target_conc_unit: str,
    final_volume: str,
    volume_unit: str,
) -> DilutionPlan:
    """GUI 稀釋分頁之純轉接函式，直接呼叫 core.prep.calculator.calculate_dilution。"""
    return calculate_dilution(
        stock_conc=float(stock_conc),
        target_conc=float(target_conc),
        final_volume=float(final_volume),
        conc_unit=target_conc_unit,
        volume_unit=volume_unit,
        stock_conc_unit=stock_conc_unit,
        target_conc_unit=target_conc_unit,
    )


def run_pcr_calculation(
    preset_key: str,
    reaction_count: str,
    per_tube_volume_ul: str,
    template_ul: str,
    overage_factor: str,
) -> PcrMasterMixPlan:
    """GUI PCR 分頁之純轉接函式，直接呼叫 core.prep.calculator.calculate_pcr_master_mix。"""
    return calculate_pcr_master_mix(
        reaction_count=int(reaction_count),
        per_tube_volume_ul=float(per_tube_volume_ul),
        template_ul=float(template_ul),
        overage_factor=float(overage_factor),
        preset=preset_key,
    )


class PrepDesktopApp:
    """BioLab Connect 離線桌面版稀釋與 PCR 配液計算器。"""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("BioLab Connect｜稀釋與 PCR 配液計算器 (離線桌面版)")
        self.root.geometry("680x540")
        self.root.minsize(620, 480)

        self._preset_label_to_key = {label: key for key, label in PCR_PRESETS.items()}

        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text="BioLab Connect｜溶液稀釋與 PCR Master Mix 離線配液工具",
            font=("Microsoft JhengHei", 13, "bold"),
        ).pack(anchor="w", pady=(0, 10))

        notebook = ttk.Notebook(outer)
        notebook.pack(fill="both", expand=True)

        self._build_dilution_tab(notebook)
        self._build_pcr_tab(notebook)

    def _build_dilution_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=16)
        notebook.add(tab, text="1. 一般溶液稀釋 (C1V1 = C2V2)")

        self.c1_var = tk.StringVar(value="10.0")
        self.c1_unit_var = tk.StringVar(value="mg/mL")
        self.c2_var = tk.StringVar(value="2.0")
        self.c2_unit_var = tk.StringVar(value="mg/mL")
        self.v2_var = tk.StringVar(value="5.0")
        self.v2_unit_var = tk.StringVar(value="mL")

        rows = [
            ("儲備母液濃度 C1：", self.c1_var, self.c1_unit_var, CONC_UNITS),
            ("目標工作濃度 C2：", self.c2_var, self.c2_unit_var, CONC_UNITS),
            ("目標終體積 V2：", self.v2_var, self.v2_unit_var, VOLUME_UNITS),
        ]
        for idx, (label, val_var, unit_var, unit_choices) in enumerate(rows):
            ttk.Label(tab, text=label).grid(row=idx, column=0, sticky="w", pady=6, padx=(0, 8))
            entry = ttk.Entry(tab, textvariable=val_var, width=20)
            entry.grid(row=idx, column=1, sticky="ew", pady=6)
            entry.bind("<Return>", lambda _e: self.on_calc_dilution())
            entry.bind("<KP_Enter>", lambda _e: self.on_calc_dilution())
            combo = ttk.Combobox(
                tab,
                textvariable=unit_var,
                values=unit_choices,
                state="readonly",
                width=10,
            )
            combo.grid(row=idx, column=2, sticky="w", padx=(8, 0), pady=6)
            combo.bind("<Return>", lambda _e: self.on_calc_dilution())
            combo.bind("<KP_Enter>", lambda _e: self.on_calc_dilution())

        tab.columnconfigure(1, weight=1)

        ttk.Button(tab, text="計算取用體積", command=self.on_calc_dilution).grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(12, 10)
        )

        self.dil_result_var = tk.StringVar(value="請輸入數值後點擊「計算取用體積」。")
        self.dil_warn_var = tk.StringVar(value="")

        ttk.Label(
            tab,
            textvariable=self.dil_result_var,
            foreground="#087c73",
            font=("Microsoft JhengHei", 11, "bold"),
            justify="left",
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 6))

        ttk.Label(
            tab,
            textvariable=self.dil_warn_var,
            foreground="#b45309",
            wraplength=580,
            justify="left",
        ).grid(row=5, column=0, columnspan=3, sticky="w")

    def _build_pcr_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=14)
        notebook.add(tab, text="2. PCR Master Mix 共用配液")

        form = ttk.Frame(tab)
        form.pack(fill="x")

        preset_labels = list(PCR_PRESETS.values())
        self.pcr_preset_var = tk.StringVar(value=preset_labels[0])
        self.pcr_count_var = tk.StringVar(value="8")
        self.pcr_per_tube_var = tk.StringVar(value="25.0")
        self.pcr_template_var = tk.StringVar(value="2.0")
        self.pcr_overage_var = tk.StringVar(value="1.1")

        ttk.Label(form, text="配方模式：").grid(row=0, column=0, sticky="w", pady=4)
        preset_combo = ttk.Combobox(
            form,
            textvariable=self.pcr_preset_var,
            values=preset_labels,
            state="readonly",
            width=44,
        )
        preset_combo.grid(row=0, column=1, columnspan=3, sticky="ew", pady=4, padx=(6, 0))
        preset_combo.bind("<Return>", lambda _e: self.on_calc_pcr())
        preset_combo.bind("<KP_Enter>", lambda _e: self.on_calc_pcr())

        ttk.Label(form, text="總反應管數（含對照）：").grid(row=1, column=0, sticky="w", pady=4)
        count_entry = ttk.Entry(form, textvariable=self.pcr_count_var, width=12)
        count_entry.grid(row=1, column=1, sticky="w", pady=4, padx=(6, 14))

        ttk.Label(form, text="損耗係數（如 1.1）：").grid(row=1, column=2, sticky="w", pady=4)
        overage_entry = ttk.Entry(form, textvariable=self.pcr_overage_var, width=12)
        overage_entry.grid(row=1, column=3, sticky="w", pady=4, padx=(6, 0))

        ttk.Label(form, text="單管終體積 (µL)：").grid(row=2, column=0, sticky="w", pady=4)
        per_tube_entry = ttk.Entry(form, textvariable=self.pcr_per_tube_var, width=12)
        per_tube_entry.grid(row=2, column=1, sticky="w", pady=4, padx=(6, 14))

        ttk.Label(form, text="單管模板體積 (µL)：").grid(row=2, column=2, sticky="w", pady=4)
        template_entry = ttk.Entry(form, textvariable=self.pcr_template_var, width=12)
        template_entry.grid(row=2, column=3, sticky="w", pady=4, padx=(6, 0))

        for widget in (count_entry, overage_entry, per_tube_entry, template_entry):
            widget.bind("<Return>", lambda _e: self.on_calc_pcr())
            widget.bind("<KP_Enter>", lambda _e: self.on_calc_pcr())

        ttk.Button(form, text="計算 Master Mix", command=self.on_calc_pcr).grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(10, 8)
        )

        columns = ("name", "spec", "per_tube", "total")
        self.pcr_tree = ttk.Treeview(tab, columns=columns, show="headings", height=7)
        self.pcr_tree.heading("name", text="成分名稱")
        self.pcr_tree.heading("spec", text="濃度規格")
        self.pcr_tree.heading("per_tube", text="單管 (µL)")
        self.pcr_tree.heading("total", text="共用總取量 (µL)")
        self.pcr_tree.column("name", width=230, anchor="w")
        self.pcr_tree.column("spec", width=150, anchor="w")
        self.pcr_tree.column("per_tube", width=95, anchor="e")
        self.pcr_tree.column("total", width=130, anchor="e")
        self.pcr_tree.pack(fill="both", expand=True, pady=(4, 8))

        self.pcr_notes_var = tk.StringVar(value="請輸入管數與體積後點擊「計算 Master Mix」。")
        ttk.Label(
            tab,
            textvariable=self.pcr_notes_var,
            foreground="#334155",
            wraplength=610,
            justify="left",
        ).pack(anchor="w")

    def on_calc_dilution(self) -> DilutionPlan | None:
        try:
            plan = run_dilution_calculation(
                stock_conc=self.c1_var.get(),
                stock_conc_unit=self.c1_unit_var.get(),
                target_conc=self.c2_var.get(),
                target_conc_unit=self.c2_unit_var.get(),
                final_volume=self.v2_var.get(),
                volume_unit=self.v2_unit_var.get(),
            )
            self.dil_result_var.set(
                f"取用儲備母液 V1：{plan.take_stock_volume} {plan.volume_unit}\n"
                f"補加溶劑體積：{plan.add_solvent_volume} {plan.volume_unit}"
            )
            self.dil_warn_var.set(f"⚠ {plan.warning}" if plan.warning else "")
            return plan
        except Exception as exc:
            messagebox.showerror("稀釋輸入錯誤", str(exc))
            return None

    def on_calc_pcr(self) -> PcrMasterMixPlan | None:
        try:
            preset_key = self._preset_label_to_key.get(self.pcr_preset_var.get(), "2x_master_mix")
            plan = run_pcr_calculation(
                preset_key=preset_key,
                reaction_count=self.pcr_count_var.get(),
                per_tube_volume_ul=self.pcr_per_tube_var.get(),
                template_ul=self.pcr_template_var.get(),
                overage_factor=self.pcr_overage_var.get(),
            )
            for item_id in self.pcr_tree.get_children():
                self.pcr_tree.delete(item_id)
            for comp in plan.shared_components:
                name = comp["name"] + (" [<1 µL 警示]" if comp.get("low_volume_warning") else "")
                self.pcr_tree.insert(
                    "",
                    "end",
                    values=(
                        name,
                        comp.get("spec_label", "-"),
                        comp["per_tube_ul"],
                        comp["total_ul"],
                    ),
                )
            self.pcr_tree.insert(
                "",
                "end",
                values=(
                    "個別管加入：模板 DNA",
                    "各管分開加 (NTC 補水)",
                    plan.per_tube_template_ul,
                    "不混入 Master Mix",
                ),
            )
            self.pcr_notes_var.set("\n".join(f"• {note}" for note in plan.notes))
            return plan
        except Exception as exc:
            messagebox.showerror("PCR 配液輸入錯誤", str(exc))
            return None


def launch_gui() -> None:
    """啟動離線桌面版稀釋與 PCR 配液計算器視窗。"""
    root = tk.Tk()
    PrepDesktopApp(root)
    root.mainloop()


if __name__ == "__main__":
    launch_gui()
