"""Web routes for the manager tools and the student 'My chemicals' page.
They are added to the same blueprint as the other routes (see the end of inventory_api.py)."""
from flask import jsonify, redirect, render_template, request, session

import inventory_ext as ext
from engine import AppError


def register(bp, get_engine):
    def fail(err):
        return jsonify(ok=False, error=str(err)), err.status

    def gate(manager=False):
        """Returns an error response if the visitor may not use this route, else None."""
        if "user_id" not in session:
            return jsonify(ok=False, error="Please log in first."), 401
        if manager and session.get("role") != "MANAGER":
            return jsonify(ok=False, error="Managers only."), 403
        return None

    # ---------------- pages ----------------
    @bp.route("/manage")
    def manage_page():
        if "user_id" not in session:
            return redirect("/")
        if session.get("role") != "MANAGER":
            return redirect("/scan")
        return render_template("manage.html")

    @bp.route("/my")
    def my_page():
        if "user_id" not in session:
            return redirect("/")
        return render_template("my.html")

    # ---------------- Step A: inventory ----------------
    @bp.route("/api/manage/chemical", methods=["POST"])
    def api_add_chemical():
        bad = gate(True)
        if bad:
            return bad
        d = request.get_json(silent=True) or {}
        try:
            row = ext.add_chemical(get_engine(), session["user_id"], d.get("barcode"), d.get("name"), d.get("hazard"),
                                   d.get("weight"), d.get("max_capacity"), d.get("unit"), d.get("location"))
        except AppError as err:
            return fail(err)
        return jsonify(ok=True, chemical=row)

    @bp.route("/api/manage/restock", methods=["POST"])
    def api_restock():
        bad = gate(True)
        if bad:
            return bad
        d = request.get_json(silent=True) or {}
        try:
            row = ext.restock(get_engine(), session["user_id"], d.get("barcode"), d.get("amount"))
        except AppError as err:
            return fail(err)
        return jsonify(ok=True, chemical=row)

    @bp.route("/api/manage/replace", methods=["POST"])
    def api_replace():
        bad = gate(True)
        if bad:
            return bad
        d = request.get_json(silent=True) or {}
        try:
            row = ext.replace_bottle(get_engine(), session["user_id"], d.get("old_barcode"), d.get("new_barcode"),
                                     d.get("amount"), d.get("location"))
        except AppError as err:
            return fail(err)
        return jsonify(ok=True, **row)

    @bp.route("/api/manage/replacements")
    def api_replacements():
        bad = gate(True)
        if bad:
            return bad
        return jsonify(ok=True, rows=ext.replacements(get_engine()))

    # ---------------- Step B: who holds what ----------------
    @bp.route("/api/holds")
    def api_holds():
        bad = gate(True)
        if bad:
            return bad
        return jsonify(ok=True, holds=ext.open_borrows(get_engine()), overdue_hours=ext.OVERDUE_HOURS)

    @bp.route("/api/my")
    def api_my():
        bad = gate()
        if bad:
            return bad
        return jsonify(ok=True, **ext.my_chemicals(get_engine(), session["user_id"]))

    # ---------------- Step C: accounts and logs ----------------
    @bp.route("/api/users")
    def api_users():
        bad = gate(True)
        if bad:
            return bad
        return jsonify(ok=True, users=ext.users_overview(get_engine()))

    @bp.route("/api/users/unlock", methods=["POST"])
    def api_unlock():
        bad = gate(True)
        if bad:
            return bad
        d = request.get_json(silent=True) or {}
        try:
            return jsonify(ok=True, **ext.unlock_user(get_engine(), session["user_id"], d.get("user_id")))
        except AppError as err:
            return fail(err)

    @bp.route("/api/logs/<kind>")
    def api_logs(kind):
        bad = gate(True)
        if bad:
            return bad
        try:
            return jsonify(ok=True, rows=ext.logs(get_engine(), kind, request.args.get("limit", 50)))
        except AppError as err:
            return fail(err)
