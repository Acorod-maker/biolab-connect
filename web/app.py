"""Flask 應用程式進入點 (web/app.py)"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask

from scripts.seed_db import seed_database
from web.routes_api import bp_api
from web.routes_compare import bp_compare
from web.routes_home import bp_home
from web.routes_practice import bp_practice
from web.routes_prep import bp_prep
from web.routes_workspace import bp_workspace

ROOT_DIR = Path(__file__).resolve().parent.parent


def create_app() -> Flask:
    load_dotenv(ROOT_DIR / ".env")
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.secret_key = os.getenv("FLASK_SECRET_KEY", "biolab-connect-group9-dev")

    # 確保本機 SQLite 示範資料庫存在
    db_path = ROOT_DIR / os.getenv("SQLITE_DB_PATH", "instance/biolab.db")
    if not db_path.exists():
        seed_database(db_path)

    app.register_blueprint(bp_home)
    app.register_blueprint(bp_workspace)
    app.register_blueprint(bp_prep)
    app.register_blueprint(bp_practice)
    app.register_blueprint(bp_compare)
    app.register_blueprint(bp_api)
    return app


if __name__ == "__main__":
    flask_app = create_app()
    flask_app.run(host="127.0.0.1", port=5000, debug=True)
