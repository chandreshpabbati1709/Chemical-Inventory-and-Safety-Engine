"""Flask routes for the DSA engine. Added to your app with 3 lines (see instructions)."""
import os
import re
from datetime import timedelta
from urllib.parse import quote

from flask import Blueprint, jsonify, redirect, render_template, request, session

import inventory_ext as ext
from engine import AppError, InventoryEngine
from manage_routes import register

bp = Blueprint("inventory", __name__)
engine = None


def init_engine(db_file):
    global engine
    engine = InventoryEngine(db_file)
    ext.install(engine)                       # one lock around every engine operation (thread safety)


@bp.record_once
def _harden(state):
    """Safer session settings, applied when this blueprint is added to your app."""
    app = state.app
    app.config.update(SESSION_COOKIE_HTTPONLY=True,            # page scripts cannot read the login cookie
                      SESSION_COOKIE_SAMESITE="Lax",           # not sent along with requests from other sites
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=12))
    if os.environ.get("LAB_SECRET_KEY"):                       # real secret instead of the one typed in app.py
        app.secret_key = os.environ["LAB_SECRET_KEY"]
    if os.environ.get("LAB_HTTPS") == "1":                     # cookie only travels over https
        app.config["SESSION_COOKIE_SECURE"] = True


def _login_required():
    return "user_id" not in session


def _manager_only():
    return session.get("role") != "MANAGER"


def _fail(err):
    return jsonify(ok=False, error=str(err)), err.status


def _login_then_back(page):
    """Send a logged-out visitor to the login page, remembering where they wanted to go."""
    target = page
    code = request.args.get("code", "")
    if page == "/scan" and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", code):   # only a plain barcode is kept
        target = f"/scan?code={code}"
    return redirect("/?next=" + quote(target, safe=""))


@bp.route("/scan")
def scan_page():
    if _login_required():
        return _login_then_back("/scan")
    return render_template("scan.html")


@bp.route("/api/chemical/<barcode>")
def api_chemical(barcode):
    if _login_required():
        return jsonify(ok=False, error="Please log in first."), 401
    try:
        return jsonify(ok=True, chemical=engine.profile(barcode, session["user_id"], session["role"]))
    except AppError as err:
        return _fail(err)


@bp.route("/api/return", methods=["POST"])
def api_return():
    if _login_required():
        return jsonify(ok=False, error="Please log in first."), 401
    data = request.get_json(silent=True) or {}
    try:
        result = engine.return_chemical(data.get("barcode", ""), session["user_id"], data.get("weight_after"))
        return jsonify(ok=True, **result)
    except AppError as err:
        return _fail(err)


@bp.route("/api/undo", methods=["POST"])
def api_undo():
    if _login_required() or _manager_only():
        return jsonify(ok=False, error="Managers only."), 403
    try:
        return jsonify(ok=True, **ext.undo_latest_possible(engine, session["user_id"]))
    except AppError as err:
        return _fail(err)


@bp.route("/api/alerts")
def api_alerts():
    if _login_required() or _manager_only():
        return jsonify(ok=False, error="Managers only."), 403
    return jsonify(ok=True, critical=engine.critical(), queue=engine.pending_alerts())


@bp.route("/api/alerts/next", methods=["POST"])
def api_alerts_next():
    if _login_required() or _manager_only():
        return jsonify(ok=False, error="Managers only."), 403
    try:
        return jsonify(ok=True, alert=engine.acknowledge_next(session["user_id"]))
    except AppError as err:
        return _fail(err)


# ======================================================================
# Added routes: search (Trie), catalog (AVL), compatibility (Graph), readiness
# ======================================================================
def _number(name):
    raw = request.args.get(name, "").strip()
    if raw == "":
        return None
    try:
        return float(raw)
    except ValueError:
        raise AppError(f"'{name}' must be a number.")


@bp.route("/catalog")
def catalog_page():
    if _login_required():
        return _login_then_back("/catalog")
    return render_template("catalog.html")


@bp.route("/api/search")
def api_search():
    if _login_required():
        return jsonify(ok=False, error="Please log in first."), 401
    try:
        limit = max(1, min(int(request.args.get("limit", 10)), 50))
    except ValueError:
        limit = 10
    return jsonify(ok=True, results=engine.search(request.args.get("prefix", ""), limit))


@bp.route("/api/catalog")
def api_catalog():
    if _login_required():
        return jsonify(ok=False, error="Please log in first."), 401
    try:
        rows = engine.catalog(request.args.get("sort", "name"), _number("min"), _number("max"))
    except AppError as err:
        return _fail(err)
    return jsonify(ok=True, chemicals=rows)


@bp.route("/api/compat", methods=["POST"])
def api_compat():
    if _login_required():
        return jsonify(ok=False, error="Please log in first."), 401
    data = request.get_json(silent=True) or {}
    codes = data.get("barcodes")
    if not isinstance(codes, list):
        return jsonify(ok=False, error="Send a list of barcodes."), 400
    return jsonify(ok=True, **engine.check_compatibility(codes))


@bp.route("/api/storage-groups")
def api_storage_groups():
    if _login_required() or _manager_only():
        return jsonify(ok=False, error="Managers only."), 403
    return jsonify(ok=True, shelves=engine.storage_groups())


@bp.route("/api/readiness", methods=["POST"])
def api_readiness():
    if _login_required() or _manager_only():
        return jsonify(ok=False, error="Managers only."), 403
    data = request.get_json(silent=True) or {}
    try:
        return jsonify(ok=True, **engine.readiness(data.get("groups"), data.get("recipe") or []))
    except AppError as err:
        return _fail(err)


# Manager tools, "My chemicals", accounts and logs live in manage_routes.py
register(bp, lambda: engine)
