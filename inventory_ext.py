"""Extra features built ON TOP of the engine (structures.py and engine.py are not edited).

  Step A  add_chemical, restock          - manager keeps the inventory up to date
  Step B  open_borrows, my_chemicals      - who holds what, overdue, a student's own list
  Step C  users_overview, unlock_user, logs
  Step D  install (one lock), undo_latest_possible
  Step E  replace_bottle: retire an old bottle and register its new barcode
"""
import functools
import re
import sqlite3
import threading

from engine import HAZARD_RANK, AppError, Chemical, Conflict, NotFound, _tokens

MAX_ATTEMPTS = 5          # same lockout limit that app.py uses
OVERDUE_HOURS = 24        # a borrow open longer than this is flagged
HAZARDS = set(HAZARD_RANK)


# ===================================================================== Step D: safety
def _locked(lock, fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with lock:
            return fn(*args, **kwargs)
    return wrapper


def install(engine):
    """Flask serves several requests at the same time, but the heap, trees and trie in memory are
    not thread-safe. One re-entrant lock makes every engine operation run one at a time."""
    engine.lock = threading.RLock()
    for name in ("profile", "return_chemical", "undo_last", "critical", "pending_alerts",
                 "acknowledge_next", "search", "catalog", "check_compatibility",
                 "storage_groups", "readiness"):
        setattr(engine, name, _locked(engine.lock, getattr(engine, name)))
    _migrate(engine)                      # Step E: two extra columns on `chemicals` (safe to repeat)
    apply_retirements(engine)             # Step E: retired bottles never come back after a restart
    for name in ("profile", "return_chemical"):
        setattr(engine, name, _retired_notice(engine, getattr(engine, name)))


def undo_latest_possible(engine, manager_id):
    """Undo the latest return that can still be undone safely.
    A return cannot be undone once a restock changed that chemical's weight, and such a return
    would block the whole stack. So stale entries on top are skipped."""
    with engine.lock:
        skipped = 0
        while not engine.undo_stack.is_empty():
            tx = engine.undo_stack.peek()
            if engine.chemicals[tx["barcode_id"]].current_weight == tx["weight_after"]:
                break
            engine.undo_stack.pop()
            skipped += 1
        result = engine.undo_last(manager_id)          # says "Nothing to undo" if the stack is empty
        result["skipped"] = skipped
        return result


# ============================================================ Step A: add and restock
def _number(value, label):
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise AppError(f"{label} must be a number.")
    if x != x or x in (float("inf"), float("-inf")):
        raise AppError(f"{label} must be a number.")
    return x


def _alert_if_low(conn, c):
    """Open an alert row if the chemical is low and has no open alert. Returns the alert or None."""
    if not c.is_low:
        return None
    if conn.execute("SELECT 1 FROM alerts WHERE barcode_id = ? AND is_resolved = 0", (c.barcode_id,)).fetchone():
        return None
    cur = conn.execute("INSERT INTO alerts (barcode_id, weight_percent, hazard) VALUES (?, ?, ?)",
                       (c.barcode_id, c.percent, c.hazard))
    return {"alert_id": cur.lastrowid, "barcode_id": c.barcode_id, "weight_percent": c.percent, "hazard": c.hazard}


def add_chemical(engine, manager_id, barcode, name, hazard, weight, max_capacity, unit, location=""):
    barcode = str(barcode or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{3,20}", barcode):
        raise AppError("Barcode must be 3 to 20 letters, digits, - or _ (for example ACID004).")
    name = str(name or "").strip()
    if not name or len(name) > 60:
        raise AppError("Name is required (up to 60 characters).")
    hazard = str(hazard or "").strip().upper()
    if hazard not in HAZARDS:
        raise AppError("Hazard must be GENERAL, DANGEROUS or HAZARDOUS.")
    unit = str(unit or "").strip().lower()
    if unit not in ("g", "ml"):
        raise AppError("Unit must be g or ml.")
    location = str(location or "").strip()[:40]
    weight, max_capacity = _number(weight, "Amount"), _number(max_capacity, "Capacity")
    if max_capacity <= 0:
        raise AppError("Capacity must be greater than zero.")
    if not 0 <= weight <= max_capacity:
        raise AppError("Amount must be between 0 and the capacity.")

    with engine.lock:
        if barcode in engine.chemicals:
            raise Conflict(f"{barcode} already exists.")
        c = Chemical(barcode, name, hazard, weight, max_capacity, unit, location)
        with engine._conn() as conn:                                          # database first
            conn.execute("INSERT INTO chemicals (barcode_id, name, hazard, current_weight, max_capacity, unit, location) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)", (barcode, name, hazard, weight, max_capacity, unit, location))
            conn.execute("INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?, 'ADD_CHEMICAL', ?, ?)",
                         (manager_id, barcode, f"Added {name} ({hazard}, {weight:g}/{max_capacity:g} {unit})"))
            alert = _alert_if_low(conn, c)
        engine.chemicals[barcode] = c                                         # then every structure, live
        engine.heap.push(barcode, engine._key(c))
        for token in _tokens(c):
            engine.trie.insert(token, barcode)
        engine.by_name.insert((name.lower(), barcode), barcode)
        engine.by_stock.insert((c.current_weight, barcode), barcode)
        engine.graph.add_node(barcode)
        if alert:
            engine.alerts.enqueue(alert)
            engine.open_alert_ids.add(alert["alert_id"])
        return {**engine._row(c), "alert_created": alert is not None}


def restock(engine, manager_id, barcode, amount):
    amount = _number(amount, "Amount to add")
    if amount <= 0:
        raise AppError("Amount to add must be greater than zero.")
    with engine.lock:
        c = engine.get(barcode)
        if c is None:
            raise NotFound("No chemical registered for this barcode.")
        room = round(c.max_capacity - c.current_weight, 3)
        if amount > room:
            raise AppError(f"Only {room:g} {c.unit} of room left (capacity {c.max_capacity:g} {c.unit}).")
        old, new = c.current_weight, round(c.current_weight + amount, 3)
        resolved = []
        with engine._conn() as conn:
            conn.execute("UPDATE chemicals SET current_weight = ? WHERE barcode_id = ?", (new, c.barcode_id))
            conn.execute("INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?, 'RESTOCK', ?, ?)",
                         (manager_id, c.barcode_id, f"Added {amount:g} {c.unit} ({old:g} -> {new:g})"))
            if new >= 0.2 * c.max_capacity:                                   # no longer low: close its alerts
                for r in conn.execute("SELECT alert_id FROM alerts WHERE barcode_id = ? AND is_resolved = 0",
                                      (c.barcode_id,)).fetchall():
                    conn.execute("UPDATE alerts SET is_resolved = 1 WHERE alert_id = ?", (r["alert_id"],))
                    conn.execute("INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?, 'RESOLVE_ALERT', ?, ?)",
                                 (manager_id, c.barcode_id, f"Alert {r['alert_id']} resolved after restock"))
                    resolved.append(r["alert_id"])
        c.current_weight = new
        engine.heap.update(c.barcode_id, engine._key(c))
        engine._reindex_stock(c, old)
        for aid in resolved:
            engine.open_alert_ids.discard(aid)
        return {**engine._row(c), "added": amount, "alerts_closed": len(resolved)}


# ====================================================== Step B: who holds what
_OPEN_BORROWS = """
    SELECT t.transaction_id, t.user_id, u.full_name, t.barcode_id, c.name, c.unit, c.hazard, t.timestamp,
           MAX(0, CAST((julianday('now') - julianday(t.timestamp)) * 24 AS INTEGER)) AS hours_held
    FROM transactions t
    JOIN users u ON u.user_id = t.user_id
    JOIN chemicals c ON c.barcode_id = t.barcode_id
    WHERE t.action = 'BORROW' AND t.result = 'COMPLETED' {who}
      AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.barcode_id = t.barcode_id
                      AND r.user_id = t.user_id AND r.action = 'RETURN' AND r.result = 'COMPLETED'
                      AND r.transaction_id > t.transaction_id)
    ORDER BY t.transaction_id"""


def open_borrows(engine, user_id=None):
    sql = _OPEN_BORROWS.format(who="AND t.user_id = ?" if user_id else "")
    with engine._conn() as conn:
        rows = [dict(r) for r in conn.execute(sql, (user_id,) if user_id else ())]
    for r in rows:
        r["overdue"] = r["hours_held"] >= OVERDUE_HOURS
    return rows


def my_chemicals(engine, user_id):
    with engine._conn() as conn:
        pending = [dict(r) for r in conn.execute(
            "SELECT t.transaction_id, t.barcode_id, c.name, t.timestamp FROM transactions t "
            "JOIN chemicals c ON c.barcode_id = t.barcode_id "
            "WHERE t.user_id = ? AND t.action = 'BORROW' AND t.result = 'PENDING' ORDER BY t.transaction_id",
            (user_id,))]
        history = [dict(r) for r in conn.execute(
            "SELECT t.transaction_id, t.timestamp, t.action, t.barcode_id, c.name, t.weight_before, "
            "t.weight_after, t.result FROM transactions t JOIN chemicals c ON c.barcode_id = t.barcode_id "
            "WHERE t.user_id = ? ORDER BY t.transaction_id DESC LIMIT 15", (user_id,))]
    return {"holding": open_borrows(engine, user_id), "pending": pending, "history": history}


# ========================================================== Step C: accounts and logs
def users_overview(engine):
    with engine._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT user_id, full_name, role, email, is_active, failed_attempts FROM users "
            "ORDER BY role DESC, user_id")]
    for r in rows:
        r["locked"] = r["failed_attempts"] >= MAX_ATTEMPTS
    return rows


def unlock_user(engine, manager_id, user_id):
    user_id = str(user_id or "").strip()
    with engine.lock, engine._conn() as conn:
        row = conn.execute("SELECT failed_attempts FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            raise NotFound("No such user.")
        if row["failed_attempts"] < MAX_ATTEMPTS:
            raise AppError(f"{user_id} is not locked.")
        conn.execute("UPDATE users SET failed_attempts = 0 WHERE user_id = ?", (user_id,))
        conn.execute("INSERT INTO audit_log (user_id, action_type, details) VALUES (?, 'UNLOCK_ACCOUNT', ?)",
                     (manager_id, f"Unlocked {user_id}"))
    return {"user_id": user_id}


_LOG_SQL = {
    "audit": "SELECT log_id, timestamp, user_id, action_type, barcode_id, details FROM audit_log ORDER BY log_id DESC LIMIT ?",
    "transactions": "SELECT transaction_id, timestamp, user_id, barcode_id, action, weight_before, weight_after, result, "
                    "reviewed_by FROM transactions ORDER BY transaction_id DESC LIMIT ?",
    "logins": "SELECT log_id, attempted_at, user_id_tried, success FROM login_log ORDER BY log_id DESC LIMIT ?",
}


def logs(engine, kind, limit=50):
    if kind not in _LOG_SQL:
        raise AppError("Log type must be audit, transactions or logins.")
    try:
        limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        limit = 50
    with engine._conn() as conn:
        return [dict(r) for r in conn.execute(_LOG_SQL[kind], (limit,))]


# ================================================= Step E: replace (retire) a bottle
# A retired bottle stays in the `chemicals` table, because old borrows, returns and logs point to it.
# Two extra columns mark it: replaced_by (the new barcode) and retired_at. Only the in-memory
# structures forget it, so it no longer shows up in alerts, search, the catalog or the safety graph.
def _migrate(engine):
    with engine._conn() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(chemicals)")}
        for col in ("replaced_by", "retired_at"):
            if col not in cols:
                try:
                    conn.execute(f"ALTER TABLE chemicals ADD COLUMN {col} TEXT")
                except sqlite3.OperationalError:
                    pass                  # another process added it a moment earlier


def _detach(engine, barcode, successor=None):
    """Remove one barcode from every in-memory structure, using only the structures' own methods
    (plus their stored fields). `successor` inherits the old bottle's incompatibility edges."""
    c = engine.chemicals.get(barcode)
    if c is None:
        return
    # graph: the new bottle is the same chemical, so it has the same dangers
    adj = engine.graph._adj
    if successor:
        engine.graph.add_node(successor)
        for nb, why in list(adj.get(barcode, {}).items()):
            if nb != successor:
                engine.graph.add_edge(successor, nb, why)
    for nb in list(adj.get(barcode, {})):
        adj[nb].pop(barcode, None)
    adj.pop(barcode, None)
    # min-heap has no delete: decrease its key to -infinity (it rises to the root), then extract-min
    if barcode in engine.heap:
        engine.heap.update(barcode, (float("-inf"), 0))
        removed, _ = engine.heap.pop()
        assert removed == barcode
    # trie: clear this barcode from the end node of each of its words
    for token in _tokens(c):
        node = engine.trie.root
        for ch in token:
            node = node.children.get(ch)
            if node is None:
                break
        else:
            node.ids.discard(barcode)
    # both AVL trees: ordinary O(log n) delete
    engine.by_name.delete((c.name.lower(), barcode))
    engine.by_stock.delete((c.current_weight, barcode))
    # undo stack: drop returns of this bottle (stack has no delete: pop all, push back the rest)
    kept = []
    while not engine.undo_stack.is_empty():
        tx = engine.undo_stack.pop()
        if tx["barcode_id"] != barcode:
            kept.append(tx)
    for tx in reversed(kept):
        engine.undo_stack.push(tx)
    # alert queue: lazy removal (pending_alerts and acknowledge_next skip ids not in open_alert_ids)
    for a in engine.alerts.to_list():
        if a["barcode_id"] == barcode:
            engine.open_alert_ids.discard(a["alert_id"])
    del engine.chemicals[barcode]


def apply_retirements(engine):
    """At startup the engine loads every row of `chemicals`. Forget the retired ones again, oldest
    replacement first, so incompatibility edges pass down a chain A -> B -> C."""
    engine.retired = {}
    with engine._conn() as conn:
        rows = conn.execute(
            "SELECT o.barcode_id AS old, o.replaced_by AS new FROM chemicals o "
            "JOIN chemicals n ON n.barcode_id = o.replaced_by "
            "WHERE o.replaced_by IS NOT NULL ORDER BY n.rowid").fetchall()
    for r in rows:
        engine.retired[r["old"]] = r["new"]
        _detach(engine, r["old"], successor=r["new"] if r["new"] in engine.chemicals else None)


def _retired_notice(engine, fn):
    """Scanning an old label gives a helpful message instead of 'not registered'."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        raw = args[0] if args else kwargs.get("barcode")
        code = str(raw or "").strip().upper()
        if code in engine.retired and code not in engine.chemicals:
            new, hops = engine.retired[code], 0
            while new in engine.retired and hops < 50:
                new, hops = engine.retired[new], hops + 1
            raise NotFound(f"This bottle ({code}) was retired. Use the new label {new} instead.")
        return fn(*args, **kwargs)
    return wrapper


def _next_barcode(conn, old):
    base = re.sub(r"-[A-Z]$", "", old)
    for letter in "BCDEFGHIJKLMNOPQRSTUVWXYZ":
        cand = f"{base}-{letter}"
        if len(cand) <= 20 and not conn.execute("SELECT 1 FROM chemicals WHERE barcode_id = ?", (cand,)).fetchone():
            return cand
    raise AppError("Could not make a new barcode automatically. Type one.")


def replace_bottle(engine, manager_id, old_barcode, new_barcode=None, amount=None, location=None):
    """Retire an old bottle and register a new bottle of the same chemical under a new barcode.
    The new bottle copies name, hazard, unit and capacity (and shelf, unless a new one is given)."""
    with engine.lock:
        old = engine.get(old_barcode)
        if old is None:
            code = str(old_barcode or "").strip().upper()
            if code in engine.retired:
                raise Conflict(f"{code} was already retired and replaced by {engine.retired[code]}.")
            raise NotFound("No chemical registered for this barcode.")

        new_barcode = str(new_barcode or "").strip().upper()
        if new_barcode and not re.fullmatch(r"[A-Z0-9_-]{3,20}", new_barcode):
            raise AppError("Barcode must be 3 to 20 letters, digits, - or _ (for example ACID001-B).")
        if new_barcode == old.barcode_id:
            raise AppError("The new barcode must be different from the old one.")
        if amount is None or str(amount).strip() == "":
            amount = old.max_capacity                                # a new bottle is normally full
        amount = _number(amount, "Amount in the new bottle")
        if not 0 <= amount <= old.max_capacity:
            raise AppError(f"Amount must be between 0 and the capacity ({old.max_capacity:g} {old.unit}).")
        location = str(location or "").strip()[:40] or old.location

        with engine._conn() as conn:
            holders = [r["user_id"] for r in conn.execute(
                "SELECT t.user_id FROM transactions t WHERE t.barcode_id = ? AND t.action = 'BORROW' "
                "AND t.result = 'COMPLETED' AND NOT EXISTS (SELECT 1 FROM transactions r "
                "WHERE r.barcode_id = t.barcode_id AND r.user_id = t.user_id AND r.action = 'RETURN' "
                "AND r.result = 'COMPLETED' AND r.transaction_id > t.transaction_id)", (old.barcode_id,))]
            if holders:
                raise Conflict(f"{old.barcode_id} is still held by {', '.join(sorted(set(holders)))}. "
                               "They must return it first.")
            waiting = [r["user_id"] for r in conn.execute(
                "SELECT user_id FROM transactions WHERE barcode_id = ? AND action = 'BORROW' "
                "AND result = 'PENDING'", (old.barcode_id,))]
            if waiting:
                raise Conflict(f"{old.barcode_id} has a request waiting for approval from "
                               f"{', '.join(sorted(set(waiting)))}. Approve or deny it first.")
            if not new_barcode:
                new_barcode = _next_barcode(conn, old.barcode_id)
            if new_barcode in engine.chemicals or conn.execute(
                    "SELECT 1 FROM chemicals WHERE barcode_id = ?", (new_barcode,)).fetchone():
                raise Conflict(f"{new_barcode} is already used (a retired barcode cannot be reused).")

            newc = Chemical(new_barcode, old.name, old.hazard, amount, old.max_capacity, old.unit, location)
            conn.execute("INSERT INTO chemicals (barcode_id, name, hazard, current_weight, max_capacity, unit, location) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (new_barcode, newc.name, newc.hazard, amount, newc.max_capacity, newc.unit, location))
            conn.execute("UPDATE chemicals SET replaced_by = ?, retired_at = datetime('now') WHERE barcode_id = ?",
                         (new_barcode, old.barcode_id))
            closed = [r["alert_id"] for r in conn.execute(
                "SELECT alert_id FROM alerts WHERE barcode_id = ? AND is_resolved = 0", (old.barcode_id,))]
            for aid in closed:
                conn.execute("UPDATE alerts SET is_resolved = 1 WHERE alert_id = ?", (aid,))
                conn.execute("INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?, 'RESOLVE_ALERT', ?, ?)",
                             (manager_id, old.barcode_id, f"Alert {aid} closed: bottle replaced by {new_barcode}"))
            conn.execute("INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?, 'RETIRE_CHEMICAL', ?, ?)",
                         (manager_id, old.barcode_id, f"Retired {old.name}; replaced by {new_barcode}"))
            conn.execute("INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?, 'ADD_CHEMICAL', ?, ?)",
                         (manager_id, new_barcode, f"New bottle of {old.name} replacing {old.barcode_id} "
                                                   f"({amount:g}/{newc.max_capacity:g} {newc.unit})"))
            alert = _alert_if_low(conn, newc)

        # database saved (all or nothing) -> now update memory
        engine.chemicals[new_barcode] = newc
        engine.heap.push(new_barcode, engine._key(newc))
        for token in _tokens(newc):
            engine.trie.insert(token, new_barcode)
        engine.by_name.insert((newc.name.lower(), new_barcode), new_barcode)
        engine.by_stock.insert((newc.current_weight, new_barcode), new_barcode)
        engine.graph.add_node(new_barcode)
        _detach(engine, old.barcode_id, successor=new_barcode)
        engine.retired[old.barcode_id] = new_barcode
        if alert:
            engine.alerts.enqueue(alert)
            engine.open_alert_ids.add(alert["alert_id"])
        return {"old_barcode": old.barcode_id, "new": engine._row(newc),
                "alerts_closed": len(closed), "alert_created": alert is not None}


def replacements(engine, limit=20):
    with engine._conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT barcode_id AS old_barcode, name, replaced_by AS new_barcode, retired_at "
            "FROM chemicals WHERE replaced_by IS NOT NULL ORDER BY retired_at DESC, rowid DESC LIMIT ?",
            (max(1, min(int(limit), 100)),))]
