"""
溶液稀釋與 PCR 配液純計算核心 (core/prep/calculator.py)
對應任務卡：TASKS.md -> 4-1

⚠️ 網頁版 (`/prep`)、桌面版 (`gui/prep_tkinter.py`) 與實驗五 (`exp05_pcr_gel`)
必須共同呼叫此檔案中的純函式，確保配液邏輯單一來源（Single Source of Truth）。
"""

from __future__ import annotations

import math
from typing import Any

from contracts.schemas import DilutionPlan, PcrMasterMixPlan

# 濃度單位換算表：(維度群組, 換算為基準單位之倍率)
# 質量濃度基準：mg/mL (= g/L)
# 莫耳濃度基準：mM
# 倍率基準：X
# 百分比基準：%
CONC_UNIT_META: dict[str, tuple[str, float]] = {
    "g/mL": ("mass", 1000.0),
    "mg/mL": ("mass", 1.0),
    "g/L": ("mass", 1.0),
    "ug/mL": ("mass", 1e-3),
    "µg/mL": ("mass", 1e-3),
    "mg/L": ("mass", 1e-3),
    "ng/mL": ("mass", 1e-6),
    "M": ("molar", 1000.0),
    "mM": ("molar", 1.0),
    "uM": ("molar", 1e-3),
    "µM": ("molar", 1e-3),
    "nM": ("molar", 1e-6),
    "X": ("fold", 1.0),
    "%": ("percent", 1.0),
    "U/uL": ("activity", 1.0),
    "U/µL": ("activity", 1.0),
}

# 體積單位換算表：換算為 µL 之倍率
VOLUME_UNIT_TO_UL: dict[str, float] = {
    "L": 1_000_000.0,
    "mL": 1_000.0,
    "uL": 1.0,
    "µL": 1.0,
}

# 供 Web 下拉選單與 tkinter Combobox 共用的標準選項
CONC_UNITS: list[str] = [
    "mg/mL",
    "µg/mL",
    "ng/mL",
    "g/L",
    "M",
    "mM",
    "µM",
    "nM",
    "X",
    "%",
]

VOLUME_UNITS: list[str] = ["mL", "µL", "L"]

PCR_PRESETS: dict[str, str] = {
    "2x_master_mix": "標準 2X PCR Master Mix 預混液",
    "separate_reagents": "獨立試劑自配（Buffer / dNTP / Primer / Polymerase）",
}


def _validate_finite(value: float, label: str) -> float:
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{label} 必須為有效數值。")
    return num


def _normalize_unit(unit: str, table: dict[str, Any], kind: str) -> str:
    cleaned = unit.strip()
    if cleaned not in table:
        supported = ", ".join(table.keys())
        raise ValueError(f"不支援的{kind}單位「{unit}」，支援單位：{supported}。")
    return cleaned


def convert_concentration(value: float, from_unit: str, to_unit: str) -> float:
    """在相同維度的濃度單位之間進行換算。"""
    val = _validate_finite(value, "濃度")
    src = _normalize_unit(from_unit, CONC_UNIT_META, "濃度")
    dst = _normalize_unit(to_unit, CONC_UNIT_META, "濃度")
    src_dim, src_factor = CONC_UNIT_META[src]
    dst_dim, dst_factor = CONC_UNIT_META[dst]
    if src_dim != dst_dim:
        raise ValueError(
            f"儲備濃度單位 ({from_unit}) 與目標濃度單位 ({to_unit}) 維度不同，"
            "無法直接換算（例如質量濃度與莫耳濃度需另以分子量換算）。"
        )
    return val * (src_factor / dst_factor)


def volume_to_ul(value: float, volume_unit: str) -> float:
    """將體積換算為 µL，供最小吸取體積檢核使用。"""
    val = _validate_finite(value, "體積")
    unit = _normalize_unit(volume_unit, VOLUME_UNIT_TO_UL, "體積")
    return val * VOLUME_UNIT_TO_UL[unit]


def calculate_dilution(
    stock_conc: float,
    target_conc: float,
    final_volume: float,
    conc_unit: str = "mg/mL",
    volume_unit: str = "mL",
    *,
    stock_conc_unit: str | None = None,
    target_conc_unit: str | None = None,
    min_pipette_ul: float = 1.0,
) -> DilutionPlan:
    """
    依據 C1 * V1 = C2 * V2 計算取用母液體積與補加溶劑體積。

    支援：
    - 同維度跨單位自動換算（例如儲備 10 mM 稀釋成 50 µM）。
    - 最小吸取體積警示（預設 < 1.0 µL 時建議先做中間稀釋）。
    - 目標濃度為 0 時視為純溶劑（Blank / 對照）並附提示。
    """
    c1 = _validate_finite(stock_conc, "儲備母液濃度 C1")
    c2 = _validate_finite(target_conc, "目標濃度 C2")
    v2 = _validate_finite(final_volume, "終體積 V2")
    min_ul = _validate_finite(min_pipette_ul, "最小吸取下限")

    if c1 <= 0:
        raise ValueError("儲備母液濃度 C1 必須大於 0。")
    if c2 < 0:
        raise ValueError("目標濃度 C2 不可小於 0。")
    if v2 <= 0:
        raise ValueError("終體積 V2 必須大於 0。")
    if min_ul <= 0:
        raise ValueError("最小吸取體積下限必須大於 0。")

    vol_unit = _normalize_unit(volume_unit, VOLUME_UNIT_TO_UL, "體積")
    src_unit = _normalize_unit(stock_conc_unit or conc_unit, CONC_UNIT_META, "濃度")
    dst_unit = _normalize_unit(target_conc_unit or conc_unit, CONC_UNIT_META, "濃度")

    c1_in_dst = convert_concentration(c1, src_unit, dst_unit)
    if c2 > c1_in_dst + 1e-12:
        raise ValueError(
            f"目標濃度 ({c2:g} {dst_unit}) 不可高於儲備母液濃度 ({c1:g} {src_unit})。"
        )

    v1_raw = (c2 * v2) / c1_in_dst
    v1 = round(v1_raw, 4)
    solvent = round(max(0.0, v2 - v1_raw), 4)

    warnings: list[str] = []
    v1_ul = volume_to_ul(v1_raw, vol_unit)
    solvent_ul = volume_to_ul(max(0.0, v2 - v1_raw), vol_unit)

    if c2 == 0:
        warnings.append("目標濃度為 0，屬於純溶劑空白對照（Blank），不需加入儲備母液。")
    elif 0 < v1_ul < min_ul:
        suggested_fold = 10 if v1_ul * 10 >= min_ul else 100
        warnings.append(
            f"取用母液體積僅約 {v1_ul:.3f} µL（低於 {min_ul:g} µL 常見微量移液器準確下限），"
            f"建議先將母液做 {suggested_fold}× 中間稀釋後再配製，以降低移液誤差。"
        )
    if 0 < solvent_ul < min_ul:
        warnings.append(
            f"補加溶劑體積僅約 {solvent_ul:.3f} µL（低於 {min_ul:g} µL），移液誤差可能偏高。"
        )

    display_conc_unit = dst_unit if src_unit == dst_unit else f"{src_unit} → {dst_unit}"

    return DilutionPlan(
        stock_conc=c1,
        target_conc=c2,
        final_volume=v2,
        conc_unit=display_conc_unit,
        volume_unit=vol_unit,
        take_stock_volume=v1,
        add_solvent_volume=solvent,
        warning="；".join(warnings) if warnings else None,
    )


def _build_default_reagent_specs(preset: str) -> list[dict[str, Any]]:
    if preset == "2x_master_mix":
        return [
            {
                "name": "2X PCR Master Mix",
                "stock_conc": 2.0,
                "target_conc": 1.0,
                "unit": "X",
            },
            {
                "name": "Forward Primer (10 µM → 0.4 µM)",
                "stock_conc": 10.0,
                "target_conc": 0.4,
                "unit": "µM",
            },
            {
                "name": "Reverse Primer (10 µM → 0.4 µM)",
                "stock_conc": 10.0,
                "target_conc": 0.4,
                "unit": "µM",
            },
        ]
    if preset == "separate_reagents":
        return [
            {
                "name": "10X Reaction Buffer",
                "stock_conc": 10.0,
                "target_conc": 1.0,
                "unit": "X",
            },
            {
                "name": "dNTP Mix (10 mM → 0.2 mM)",
                "stock_conc": 10.0,
                "target_conc": 0.2,
                "unit": "mM",
            },
            {
                "name": "Forward Primer (10 µM → 0.4 µM)",
                "stock_conc": 10.0,
                "target_conc": 0.4,
                "unit": "µM",
            },
            {
                "name": "Reverse Primer (10 µM → 0.4 µM)",
                "stock_conc": 10.0,
                "target_conc": 0.4,
                "unit": "µM",
            },
            {
                "name": "DNA Polymerase (5 U/µL → 0.025 U/µL)",
                "stock_conc": 5.0,
                "target_conc": 0.025,
                "unit": "U/µL",
            },
        ]
    supported = ", ".join(PCR_PRESETS.keys())
    raise ValueError(f"不支援的 PCR 配方模式「{preset}」，支援模式：{supported}。")


def calculate_pcr_master_mix(
    reaction_count: int,
    per_tube_volume_ul: float = 25.0,
    template_ul: float = 2.0,
    overage_factor: float = 1.1,
    *,
    preset: str = "2x_master_mix",
    custom_components: list[dict[str, Any]] | None = None,
    min_pipette_ul: float = 1.0,
) -> PcrMasterMixPlan:
    """
    計算 PCR 共用 Master Mix 與個別管模板添加量。

    - 預設 (`preset="2x_master_mix"`) 相容 `exp05_pcr_gel`：
      2X Master Mix (1X)、Forward/Reverse Primer (10 µM → 0.4 µM)、Nuclease-free Water。
    - 支援 `preset="separate_reagents"`（10X Buffer、dNTP、F/R Primer、DNA Polymerase）。
    - 支援 `custom_components` 自訂成分：每項可填 `per_tube_ul`，或填
      `stock_conc` + `target_conc`（自動以 `calculate_dilution` 依 C1V1=C2V2 計算單管用量）。
    """
    if not isinstance(reaction_count, int) or isinstance(reaction_count, bool) or reaction_count < 1:
        raise ValueError("反應管數必須為大於等於 1 的整數。")

    per_tube = _validate_finite(per_tube_volume_ul, "單管反應總體積")
    tpl_ul = _validate_finite(template_ul, "單管模板體積")
    overage = _validate_finite(overage_factor, "配液損耗係數")
    min_ul = _validate_finite(min_pipette_ul, "最小吸取下限")

    if per_tube <= 0:
        raise ValueError("單管反應總體積必須大於 0 µL。")
    if tpl_ul < 0:
        raise ValueError("單管模板體積不可小於 0 µL。")
    if tpl_ul >= per_tube:
        raise ValueError("單管模板體積必須小於單管反應總體積。")
    if overage < 1.0:
        raise ValueError("配液損耗係數不可小於 1.0（建議 1.1，即多配 10%）。")

    eff_n = round(reaction_count * overage, 4)
    specs = custom_components if custom_components is not None else _build_default_reagent_specs(preset)

    shared: list[dict[str, Any]] = []
    non_water_per_tube_sum = 0.0
    low_vol_names: list[str] = []

    for item in specs:
        name = str(item.get("name", "")).strip()
        if not name:
            raise ValueError("自訂成分名稱不可為空白。")

        if "per_tube_ul" in item and item["per_tube_ul"] is not None:
            comp_per_tube = _validate_finite(item["per_tube_ul"], f"{name} 單管體積")
            if comp_per_tube < 0:
                raise ValueError(f"{name} 單管體積不可為負數。")
            spec_label = "自訂體積"
        elif "stock_conc" in item and "target_conc" in item:
            unit = str(item.get("unit", "X"))
            dil = calculate_dilution(
                stock_conc=float(item["stock_conc"]),
                target_conc=float(item["target_conc"]),
                final_volume=per_tube,
                conc_unit=unit,
                volume_unit="µL",
                min_pipette_ul=min_ul,
            )
            comp_per_tube = dil.take_stock_volume
            spec_label = f"{float(item['stock_conc']):g} → {float(item['target_conc']):g} {unit}"
        else:
            raise ValueError(f"成分「{name}」需提供 per_tube_ul 或 stock_conc/target_conc。")

        non_water_per_tube_sum += comp_per_tube
        total_ul = round(comp_per_tube * eff_n, 2)
        low_vol = 0 < total_ul < min_ul
        if low_vol:
            low_vol_names.append(f"{name} ({total_ul} µL)")

        shared.append(
            {
                "name": name,
                "spec_label": spec_label,
                "per_tube_ul": round(comp_per_tube, 3),
                "total_ul": total_ul,
                "low_volume_warning": low_vol,
            }
        )

    water_per_tube = round(per_tube - non_water_per_tube_sum - tpl_ul, 3)
    if water_per_tube < -1e-9:
        raise ValueError(
            f"各試劑 ({non_water_per_tube_sum:.2f} µL) 與模板 ({tpl_ul:.2f} µL) 總和已超過"
            f"單管終體積 ({per_tube:.2f} µL)，請調大單管體積或降低試劑用量。"
        )
    water_per_tube = max(0.0, water_per_tube)
    water_total = round(water_per_tube * eff_n, 2)

    shared.append(
        {
            "name": "Nuclease-free Water",
            "spec_label": "補至單管終體積",
            "per_tube_ul": water_per_tube,
            "total_ul": water_total,
            "low_volume_warning": 0 < water_total < min_ul,
        }
    )

    aliquot_per_tube = round(per_tube - tpl_ul, 2)
    total_master_mix_ul = round(sum(c["total_ul"] for c in shared), 2)
    extra_pct = round((overage - 1.0) * 100, 1)

    notes = [
        f"共用 Master Mix 總配製當量：{reaction_count} 管 × {overage:g} = {round(eff_n, 2):g} 管（含 {extra_pct:g}% 移液損耗），預混液總體積約 {total_master_mix_ul} µL。",
        f"分裝方式：每管先分裝 {aliquot_per_tube} µL 共用 Master Mix，再於各管個別加入 {round(tpl_ul, 2)} µL 模板 DNA（NTC 管請以等量無核酸酶水取代模板），單管最終體積 {round(per_tube, 2)} µL。",
        "請記得納入陽性對照與無模板對照（NTC）管數。",
    ]
    if low_vol_names:
        notes.append(
            f"移液精度警示：{', '.join(low_vol_names)} 總吸取量低於 {min_ul:g} µL，"
            "建議先做中間稀釋或增加預混管數以減少取樣誤差。"
        )

    return PcrMasterMixPlan(
        reaction_count=reaction_count,
        overage_factor=overage,
        per_tube_volume_ul=per_tube,
        shared_components=shared,
        per_tube_template_ul=tpl_ul,
        notes=notes,
    )
