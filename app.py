from flask import Flask, render_template, request, session, jsonify
import sqlite3
import hashlib

app = Flask(__name__)
app.secret_key = "change-this-to-any-random-text"

DB_FILE = "test_inventory.db"
MAX_ATTEMPTS = 5
GENERIC_ERROR = "Invalid details. Please check and try again."

# ---------------- HELPERS ----------------

def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

def log_attempt(conn, user_id_tried, success):
    conn.execute(
        "INSERT INTO login_log (user_id_tried, success) VALUES (?,?)",
        (user_id_tried, success),
    )

def is_manager():
    return session.get("role") == "MANAGER"

# ---------------- PAGES ----------------

@app.route("/")
def home():
    return render_template("login.html")

# ---------------- LOGIN / SESSION ----------------

@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    mode = data.get("mode")
    email = str(data.get("email", "")).strip().lower()
    remember = bool(data.get("remember"))

    if mode not in ("ATTENDEE", "MANAGER"):
        return jsonify(ok=False, error=GENERIC_ERROR), 400

    conn = get_db()

    if mode == "MANAGER":
        full_name = str(data.get("full_name", "")).strip().lower()
        secret = str(data.get("access_code", ""))
        user = conn.execute(
            "SELECT * FROM users WHERE LOWER(email) = ? AND role = 'MANAGER'",
            (email,),
        ).fetchone()
        details_ok = user is not None and user["full_name"].strip().lower() == full_name
        tried = user["user_id"] if user else email
    else:
        entry = str(data.get("entry_number", "")).strip().upper()
        secret = str(data.get("password", ""))
        user = conn.execute(
            "SELECT * FROM users WHERE user_id = ? AND role = 'ATTENDEE'",
            (entry,),
        ).fetchone()
        details_ok = user is not None and (user["email"] or "").lower() == email
        tried = entry

    if user is None or not user["is_active"]:
        log_attempt(conn, tried, 0)
        conn.commit()
        conn.close()
        return jsonify(ok=False, error=GENERIC_ERROR), 401

    if user["failed_attempts"] >= MAX_ATTEMPTS:
        log_attempt(conn, tried, 0)
        conn.commit()
        conn.close()
        return jsonify(ok=False, error="Account locked. Contact the Lab Manager."), 403

    if not details_ok or user["password_hash"] != hash_password(secret):
        conn.execute(
            "UPDATE users SET failed_attempts = failed_attempts + 1 WHERE user_id = ?",
            (user["user_id"],),
        )
        log_attempt(conn, tried, 0)
        conn.commit()
        conn.close()
        return jsonify(ok=False, error=GENERIC_ERROR), 401

    conn.execute(
        "UPDATE users SET failed_attempts = 0 WHERE user_id = ?", (user["user_id"],)
    )
    log_attempt(conn, tried, 1)
    conn.commit()
    conn.close()

    session.clear()
    session.permanent = remember
    session["user_id"] = user["user_id"]
    session["full_name"] = user["full_name"]
    session["email"] = user["email"]
    session["role"] = user["role"]

    return jsonify(
        ok=True,
        user_id=user["user_id"],
        full_name=user["full_name"],
        email=user["email"],
        role=user["role"],
    )

@app.route("/api/me")
def api_me():
    if "user_id" not in session:
        return jsonify(ok=False)
    return jsonify(
        ok=True,
        user_id=session["user_id"],
        full_name=session["full_name"],
        email=session["email"],
        role=session["role"],
    )

@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify(ok=True)

# ---------------- BORROW ----------------

@app.route("/api/borrow", methods=["POST"])
def api_borrow():
    if "user_id" not in session:
        return jsonify(ok=False, error="Please log in first."), 401

    data = request.get_json(silent=True) or {}
    barcode = str(data.get("barcode", "")).strip().upper()
    uid = session["user_id"]

    conn = get_db()
    chem = conn.execute(
        "SELECT * FROM chemicals WHERE barcode_id = ?", (barcode,)
    ).fetchone()
    if chem is None:
        conn.close()
        return jsonify(ok=False, error="Chemical not found."), 404

    # A retired bottle (replaced by a new barcode) can no longer be borrowed.
    if "replaced_by" in chem.keys() and chem["replaced_by"]:
        conn.close()
        return jsonify(ok=False, error="This bottle was retired. Use the new label " + chem["replaced_by"] + " instead."), 409

    # Already waiting for approval?
    waiting = conn.execute(
        "SELECT 1 FROM transactions WHERE barcode_id = ? AND user_id = ? "
        "AND action = 'BORROW' AND result = 'PENDING'",
        (barcode, uid),
    ).fetchone()
    if waiting:
        conn.close()
        return jsonify(ok=False, error="You already have a pending request for this chemical."), 409

    # Already holding it (borrowed and not yet returned)?
    holding = conn.execute(
        "SELECT 1 FROM transactions t WHERE t.barcode_id = ? AND t.user_id = ? "
        "AND t.action = 'BORROW' AND t.result = 'COMPLETED' AND NOT EXISTS ("
        "SELECT 1 FROM transactions r WHERE r.barcode_id = t.barcode_id "
        "AND r.user_id = t.user_id AND r.action = 'RETURN' AND r.result = 'COMPLETED' "
        "AND r.transaction_id > t.transaction_id)",
        (barcode, uid),
    ).fetchone()
    if holding:
        conn.close()
        return jsonify(ok=False, error="You have already borrowed this chemical. Return it first."), 409

    needs_approval = chem["hazard"] == "HAZARDOUS" and not is_manager()
    result = "PENDING" if needs_approval else "COMPLETED"

    conn.execute(
        "INSERT INTO transactions (barcode_id, user_id, action, weight_before, result) "
        "VALUES (?,?,?,?,?)",
        (barcode, uid, "BORROW", chem["current_weight"], result),
    )
    conn.commit()
    conn.close()

    if needs_approval:
        return jsonify(ok=True, pending=True,
                       message="Hazardous chemical. Request sent to the Lab Manager for approval.")
    return jsonify(ok=True, pending=False, message="Borrowed " + chem["name"] + ".")

# ---------------- MANAGER APPROVALS ----------------

@app.route("/api/pending")
def api_pending():
    if not is_manager():
        return jsonify(ok=False, error="Managers only."), 403

    conn = get_db()
    rows = conn.execute(
        "SELECT t.transaction_id, t.barcode_id, c.name, t.user_id, u.full_name, t.timestamp "
        "FROM transactions t "
        "JOIN chemicals c ON c.barcode_id = t.barcode_id "
        "JOIN users u ON u.user_id = t.user_id "
        "WHERE t.result = 'PENDING' ORDER BY t.transaction_id"
    ).fetchall()
    conn.close()
    return jsonify(ok=True, pending=[dict(r) for r in rows])

@app.route("/api/review/<int:tid>", methods=["POST"])
def api_review(tid):
    if not is_manager():
        return jsonify(ok=False, error="Managers only."), 403

    data = request.get_json(silent=True) or {}
    decision = data.get("decision")
    if decision not in ("APPROVE", "DENY"):
        return jsonify(ok=False, error="Decision must be APPROVE or DENY."), 400

    new_result = "COMPLETED" if decision == "APPROVE" else "DENIED"

    conn = get_db()
    row = conn.execute(
        "SELECT * FROM transactions WHERE transaction_id = ? AND result = 'PENDING'",
        (tid,),
    ).fetchone()
    if row is None:
        conn.close()
        return jsonify(ok=False, error="Request not found or already reviewed."), 404

    conn.execute(
        "UPDATE transactions SET result = ?, reviewed_by = ? "
        "WHERE transaction_id = ? AND result = 'PENDING'",
        (new_result, session["user_id"], tid),
    )
    conn.execute(
        "INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?,?,?,?)",
        (session["user_id"],
         "APPROVE_HAZARDOUS" if decision == "APPROVE" else "DENY_HAZARDOUS",
         row["barcode_id"],
         decision + " request " + str(tid) + " from " + row["user_id"]),
    )
    conn.commit()
    conn.close()
    return jsonify(ok=True, result=new_result)

from inventory_api import bp as inventory_bp, init_engine
init_engine(DB_FILE)
app.register_blueprint(inventory_bp)

if __name__ == "__main__":
    app.run(debug=True)