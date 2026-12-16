"""溶液稀釋與 PCR 配液計算網頁路由 (web/routes_prep.py) — 對應任務卡 4-1"""

from __future__ import annotations

from typing import Any

from flask import Blueprint, render_template, request

from core.prep.calculator import (
    CONC_UNITS,
    PCR_PRESETS,
    VOLUME_UNITS,
    calculate_dilution,
    calculate_pcr_master_mix,
)

bp_prep = Blueprint("prep", __name__)

DEFAULT_DILUTION_FORM: dict[str, str] = {
    "stock_conc": "10.0",
    "stock_conc_unit": "mg/mL",
    "target_conc": "2.0",
    "target_conc_unit": "mg/mL",
    "final_volume": "5.0",
    "volume_unit": "mL",
}

DEFAULT_PCR_FORM: dict[str, str] = {
    "preset": "2x_master_mix",
    "reaction_count": "8",
    "per_tube_volume_ul": "25.0",
    "template_ul": "2.0",
    "overage_factor": "1.1",
}


@bp_prep.route("/prep", methods=["GET", "POST"])
def prep_view():
    dilution_form = dict(DEFAULT_DILUTION_FORM)
    pcr_form = dict(DEFAULT_PCR_FORM)
    dilution_result: dict[str, Any] | None = None
    pcr_result: dict[str, Any] | None = None
    dilution_error: str | None = None
    pcr_error: str | None = None

    if request.method == "POST":
        form_type = request.form.get("form_type", "dilution")
        if form_type == "dilution":
            for key in dilution_form:
                if key in request.form:
                    dilution_form[key] = request.form.get(key, dilution_form[key]).strip()
            try:
                plan = calculate_dilution(
                    stock_conc=float(dilution_form["stock_conc"]),
                    target_conc=float(dilution_form["target_conc"]),
                    final_volume=float(dilution_form["final_volume"]),
                    conc_unit=dilution_form["target_conc_unit"],
                    volume_unit=dilution_form["volume_unit"],
                    stock_conc_unit=dilution_form["stock_conc_unit"],
                    target_conc_unit=dilution_form["target_conc_unit"],
                )
                dilution_result = plan.to_dict()
            except Exception as exc:
                dilution_error = str(exc)
        else:
            for key in pcr_form:
                if key in request.form:
                    pcr_form[key] = request.form.get(key, pcr_form[key]).strip()
            try:
                plan = calculate_pcr_master_mix(
                    reaction_count=int(pcr_form["reaction_count"]),
                    per_tube_volume_ul=float(pcr_form["per_tube_volume_ul"]),
                    template_ul=float(pcr_form["template_ul"]),
                    overage_factor=float(pcr_form["overage_factor"]),
                    preset=pcr_form["preset"],
                )
                pcr_result = plan.to_dict()
            except Exception as exc:
                pcr_error = str(exc)

    error_msg = dilution_error or pcr_error

    return render_template(
        "prep.html",
        conc_units=CONC_UNITS,
        volume_units=VOLUME_UNITS,
        pcr_presets=PCR_PRESETS,
        dilution_form=dilution_form,
        pcr_form=pcr_form,
        dilution_result=dilution_result,
        pcr_result=pcr_result,
        dilution_error=dilution_error,
        pcr_error=pcr_error,
        error_msg=error_msg,
    )
