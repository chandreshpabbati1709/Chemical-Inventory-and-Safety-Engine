"""Tests for 'Replace bottle' (Step E). Uses a throwaway database: your real one is never touched.
Run:  py test_replace.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import create_db                                                    # your own script, builds a fresh DB
import inventory_ext as ext
from engine import AppError, Conflict, InventoryEngine, NotFound

tmp = tempfile.mkdtemp()
DB = os.path.join(tmp, "t.db")
create_db.DB_FILE = DB
create_db.create_database()


def fresh():
    e = InventoryEngine(DB)
    ext.install(e)
    return e


def raises(exc, fn, *a, **k):
    try:
        fn(*a, **k)
    except exc as err:
        return str(err)
    raise AssertionError(f"expected {exc.__name__}")


def consistent(e):
    """Every structure agrees on which chemicals exist."""
    ids = set(e.chemicals)
    assert len(e.heap) == len(ids), (len(e.heap), len(ids))
    assert len(e.by_name) == len(ids) and len(e.by_stock) == len(ids)
    assert {b for _, b in e.by_name.inorder()} == ids
    assert {b for _, b in e.by_stock.inorder()} == ids
    assert set(e.graph.nodes()) == ids
    assert e.by_name.is_balanced() and e.by_stock.is_balanced()
    keys = [e.heap.pop() for _ in range(len(e.heap.copy()))] if False else None
    h = e.heap.copy()
    last = None
    while len(h):
        b, k = h.pop()
        assert b in ids
        assert last is None or last <= k
        last = k


e = fresh()
consistent(e)
assert e.graph.are_adjacent("ACID002", "BASE001")
assert any(a["barcode_id"] == "ACID002" for a in e.pending_alerts())

# ---- 1. replace a low bottle (ACID002, 18%, open alert), new barcode generated automatically
r = ext.replace_bottle(e, "M002", "acid002")
assert r["old_barcode"] == "ACID002" and r["new"]["barcode_id"] == "ACID002-B", r
assert r["new"]["current_weight"] == 500 and r["new"]["percent"] == 100 and r["alerts_closed"] == 1
assert not r["alert_created"]
assert "ACID002" not in e.chemicals and "ACID002-B" in e.chemicals
assert all(x["barcode_id"] != "ACID002" for x in e.critical())
assert all(a["barcode_id"] != "ACID002" for a in e.pending_alerts())
assert [x["barcode_id"] for x in e.search("acetic")] == ["ACID002-B"]
assert [x["barcode_id"] for x in e.search("acid002")] == ["ACID002-B"] or e.search("acid002") == []
assert "ACID002" not in [x["barcode_id"] for x in e.catalog()]
assert "ACID002-B" in [x["barcode_id"] for x in e.catalog()]
assert e.graph.are_adjacent("ACID002-B", "BASE001") and e.graph.are_adjacent("ACID002-B", "OXID001")
assert not e.graph.are_adjacent("ACID002", "BASE001")
assert all("ACID002" not in [c["barcode_id"] for c in g["chemicals"]] for g in e.storage_groups())
assert "retired" in raises(NotFound, e.profile, "ACID002", "S001", "ATTENDEE") and \
       "ACID002-B" in raises(NotFound, e.profile, "ACID002", "S001", "ATTENDEE")
assert e.profile("ACID002-B", "S001", "ATTENDEE")["name"] == "Acetic Acid"
assert all(t["barcode_id"] != "ACID002" for t in e.undo_stack._items)
consistent(e)
print("PASS replace a low bottle: every structure updated, old alert closed")

# ---- 2. database rows
with e._conn() as c:
    old = c.execute("SELECT replaced_by, retired_at FROM chemicals WHERE barcode_id='ACID002'").fetchone()
    assert old["replaced_by"] == "ACID002-B" and old["retired_at"]
    assert c.execute("SELECT COUNT(*) FROM alerts WHERE barcode_id='ACID002' AND is_resolved=0").fetchone()[0] == 0
    acts = [r["action_type"] for r in c.execute("SELECT action_type FROM audit_log ORDER BY log_id DESC LIMIT 4")]
    assert "RETIRE_CHEMICAL" in acts and "ADD_CHEMICAL" in acts and "RESOLVE_ALERT" in acts, acts
    assert c.execute("SELECT COUNT(*) FROM transactions WHERE barcode_id='ACID002'").fetchone()[0] == 2  # history kept
assert ext.replacements(e)[0]["new_barcode"] == "ACID002-B"
print("PASS database: old row kept with history, link saved, audit entries written")

# ---- 3. refused cases
assert "held by S001" in raises(Conflict, ext.replace_bottle, e, "M002", "SALT003")
assert "held by M001" in raises(Conflict, ext.replace_bottle, e, "M002", "ACID003")
assert "S002, S004" in raises(Conflict, ext.replace_bottle, e, "M002", "SOLV001")
assert "waiting for approval" in raises(Conflict, ext.replace_bottle, e, "M002", "BASE001")
assert "already retired" in raises(Conflict, ext.replace_bottle, e, "M002", "ACID002")
raises(NotFound, ext.replace_bottle, e, "M002", "NOPE999")
raises(Conflict, ext.replace_bottle, e, "M002", "SALT001", "ACID001")             # barcode in use
raises(Conflict, ext.replace_bottle, e, "M002", "SALT001", "ACID002")             # retired barcode reuse
raises(AppError, ext.replace_bottle, e, "M002", "SALT001", "SALT001")             # same barcode
raises(AppError, ext.replace_bottle, e, "M002", "SALT001", "bad code!")
raises(AppError, ext.replace_bottle, e, "M002", "SALT001", "SALT001-B", 99999)    # over capacity
raises(AppError, ext.replace_bottle, e, "M002", "SALT001", "SALT001-B", -5)
raises(AppError, ext.replace_bottle, e, "M002", "SALT001", "SALT001-B", "abc")
assert "SALT001" in e.chemicals and "SALT001-B" not in e.chemicals                  # nothing half-done
consistent(e)
print("PASS refused cases: held, pending, reused, invalid, over capacity (nothing half-done)")

# ---- 4. a nearly empty new bottle raises an alert; manual barcode, amount and shelf
r = ext.replace_bottle(e, "M002", "SALT002", "salt002-x", "50", "Shelf Z9")
assert r["new"]["barcode_id"] == "SALT002-X" and r["new"]["location"] == "Shelf Z9"
assert r["alerts_closed"] == 1 and r["alert_created"]
assert [a["barcode_id"] for a in e.pending_alerts()].count("SALT002-X") == 1
assert all(a["barcode_id"] != "SALT002" for a in e.pending_alerts())
crit = [x["barcode_id"] for x in e.critical()]
assert crit[0] == "SALT002-X" and crit[1] == "OXID001", crit        # 5% is more depleted than 8%
consistent(e)
print("PASS new bottle below 20%: new alert created, old alert gone")

# ---- 5. chain A -> B -> C keeps the conflicts, and the queue order still works
r = ext.replace_bottle(e, "M002", "ACID002-B")
assert r["new"]["barcode_id"] == "ACID002-C"
assert e.graph.are_adjacent("ACID002-C", "BASE002") and "ACID002-B" not in e.chemicals
assert "ACID002-C" in raises(NotFound, e.profile, "ACID002", "S001", "ATTENDEE")      # follows the chain
consistent(e)
print("PASS chain of replacements: conflicts passed down, old labels point to the newest")

# ---- 6. undo, alerts and acknowledge still work
res = ext.undo_latest_possible(e, "M002")
assert res["barcode_id"] in e.chemicals
while True:
    try:
        e.acknowledge_next("M002")
    except AppError:
        break
consistent(e)
print("PASS undo and acknowledge still work after replacements")

# ---- 7. restart: retired bottles stay retired, new ones keep their conflicts
e2 = fresh()
assert "ACID002" not in e2.chemicals and "ACID002-B" not in e2.chemicals and "ACID002-C" in e2.chemicals
assert "SALT002" not in e2.chemicals and "SALT002-X" in e2.chemicals
assert e2.graph.are_adjacent("ACID002-C", "BASE001") and e2.graph.are_adjacent("ACID002-C", "OXID001")
assert [x["barcode_id"] for x in e2.search("acetic")] == ["ACID002-C"]
assert e2.retired["ACID002"] == "ACID002-B" and e2.retired["ACID002-B"] == "ACID002-C"
assert "ACID002-C" in raises(NotFound, e2.profile, "ACID002-B", "S001", "ATTENDEE")
assert all(t["barcode_id"] in e2.chemicals for t in e2.undo_stack._items)
assert [a["barcode_id"] for a in e2.pending_alerts()].count("SALT002-X") in (0, 1)
assert all(a["barcode_id"] in e2.chemicals for a in e2.pending_alerts())
for _ in range(3):
    ext.install(e2)                                       # installing twice is harmless
consistent(e2)
e2.critical()
ext.undo_latest_possible(e2, "M002")
print("PASS restart: retired bottles stay gone, new ones keep their conflicts and place in search")

# ---- 8. web routes
from flask import Flask, Blueprint
import manage_routes

app = Flask(__name__, template_folder=os.path.join(HERE, "templates"))
app.secret_key = "test"
bp = Blueprint("t", __name__)
manage_routes.register(bp, lambda: e2)
app.register_blueprint(bp)
cl = app.test_client()
r = cl.post("/api/manage/replace", json={"old_barcode": "SALT001"})
assert r.status_code == 401
with cl.session_transaction() as s:
    s["user_id"], s["role"] = "S001", "ATTENDEE"
assert cl.post("/api/manage/replace", json={"old_barcode": "SALT001"}).status_code == 403
assert cl.get("/api/manage/replacements").status_code == 403
with cl.session_transaction() as s:
    s["user_id"], s["role"] = "M002", "MANAGER"
r = cl.post("/api/manage/replace", json={"old_barcode": "SALT001", "new_barcode": "SALT001-B", "amount": "", "location": ""})
j = r.get_json()
assert r.status_code == 200 and j["ok"] and j["new"]["current_weight"] == 500, j
r = cl.post("/api/manage/replace", json={"old_barcode": "SALT003"})
assert r.status_code == 409 and not r.get_json()["ok"]
r = cl.post("/api/manage/replace", json={"old_barcode": "ZZZ999"})
assert r.status_code == 404
r = cl.get("/api/manage/replacements").get_json()
assert r["ok"] and any(x["new_barcode"] == "SALT001-B" for x in r["rows"])
page = cl.get("/manage")
assert page.status_code == 200 and b"Replace a bottle" in page.data
print("PASS web routes: login and manager checks, success, conflict, not found, page renders")

print("ALL REPLACE-BOTTLE TESTS PASSED")
