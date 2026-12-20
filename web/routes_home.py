"""首頁實驗目錄路由 (web/routes_home.py) — 對應任務卡 1-1"""

from __future__ import annotations

import sqlite3

from flask import Blueprint, Response, render_template

from experiments.registry import get_experiment, list_all_experiments
from web.db import get_run, list_recent_runs
from web.routes_workspace import _csrf, _database_error

bp_home = Blueprint("home", __name__)
bp_home.register_error_handler(sqlite3.Error, _database_error)

_FAVICON_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'>"
    "<rect width='32' height='32' rx='7' fill='#087c73'/>"
    "<text x='7' y='23' font-family='system-ui,sans-serif' font-size='18' font-weight='800' fill='#fff'>B</text>"
    "<text x='20' y='14' font-family='system-ui,sans-serif' font-size='11' font-weight='800' fill='#fff'>+</text>"
    "</svg>"
)


@bp_home.get("/favicon.ico")
def favicon():
    return Response(_FAVICON_SVG, mimetype="image/svg+xml")


@bp_home.get("/")
def index():
    cards = [p.to_card_dict() for p in list_all_experiments()]
    grouped = {
        "蛋白質與酵素": [c for c in cards if c["category"] == "蛋白質與酵素"],
        "分子檢測": [c for c in cards if c["category"] == "分子檢測"],
        "培養與分離": [c for c in cards if c["category"] == "培養與分離"],
    }
    recent_runs = []
    for item in list_recent_runs(limit=6):
        stored = get_run(item["run_id"])
        if stored is None:
            continue
        plugin = get_experiment(item["exp_id"])
        recent_runs.append({"meta": stored.metadata, "title": plugin.title if plugin else item["exp_id"],
                            "available": plugin is not None, "has_source_file": stored.source_file is not None})
    return render_template("home.html", grouped_cards=grouped, recent_runs=recent_runs, csrf_token=_csrf())
