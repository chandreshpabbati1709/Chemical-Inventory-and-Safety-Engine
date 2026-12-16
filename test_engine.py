"""Run:  python test_engine.py
Builds a THROWAWAY database with create_db.py (your real test_inventory.db is never touched)."""
import os
import sqlite3
import tempfile

import create_db
from engine import AppError, Conflict, InventoryEngine, NotAllowed, NotFound
from structures import MinHeap, Queue, Stack


def raises(exc, fn, *a):
    try:
        fn(*a)
    except exc:
        return True
    raise AssertionError(f"expected {exc.__name__}")


# ---------------- structures on their own ----------------
s = Stack(); s.push(1); s.push(2)
assert s.pop() == 2 and s.peek() == 1
q = Queue(); [q.enqueue(x) for x in "abc"]
assert q.dequeue() == "a" and q.to_list() == ["b", "c"]
h = MinHeap(); [h.push(k, v) for k, v in [("a", 5), ("b", 1), ("c", 3)]]
h.update("a", 0)
assert [h.pop()[0] for _ in range(3)] == ["a", "b", "c"]

# ---------------- engine on a throwaway copy of your seed data ----------------
DB = os.path.join(tempfile.mkdtemp(), "t.db")
create_db.DB_FILE = DB
create_db.create_database()
e = InventoryEngine(DB)

# loading
assert len(e.chemicals) == 12
assert [c["barcode_id"] for c in e.critical()] == ["OXID001", "SALT002", "SOLV002", "ACID002"]   # 8, 9.5, 15, 18 %
assert [a["barcode_id"] for a in e.pending_alerts()] == ["ACID002", "SALT002", "SOLV002", "OXID001"]  # oldest first
assert e.undo_stack.peek()["transaction_id"] == 18        # latest completed RETURN in the seed data

# QR lookup (hash map)
p = e.profile("acid001", "S001", "ATTENDEE")
assert p["name"] == "Hydrochloric Acid" and p["needs_approval"] is True
assert e.profile("ACID001", "M001", "MANAGER")["needs_approval"] is False
assert e.profile("SALT003", "S001", "ATTENDEE")["holding"] is True
raises(NotFound, e.profile, "NOPE", "S001", "ATTENDEE")

# return: validation
raises(Conflict, e.return_chemical, "SALT003", "S002", 600)        # S002 never borrowed it
raises(AppError, e.return_chemical, "SALT003", "S001", 9999)       # more than recorded
raises(AppError, e.return_chemical, "SALT003", "S001", -1)
raises(AppError, e.return_chemical, "SALT003", "S001", "abc")
raises(AppError, e.return_chemical, "SALT003", "S001", "nan")
assert e.get("SALT003").current_weight == 700                       # nothing changed by bad input

# return: normal
r = e.return_chemical("SALT003", "S001", 650)
assert r["used"] == 50 and not r["low"] and not r["alert_created"]
assert e.get("SALT003").current_weight == 650
raises(Conflict, e.return_chemical, "SALT003", "S001", 600)        # already returned

# shared bottle: later returners must be <= the CURRENT weight
e.return_chemical("SOLV001", "S002", 250)
raises(AppError, e.return_chemical, "SOLV001", "S004", 260)
e.return_chemical("SOLV001", "S004", 240)
assert e.get("SOLV001").current_weight == 240

# crossing 20% creates ONE alert; hazard breaks the tie at equal percent
n = len(e.pending_alerts())
r = e.return_chemical("ACID003", "M001", 90)                        # 90/500 = 18%
assert r["low"] and r["alert_created"] and len(e.pending_alerts()) == n + 1
crit = [c["barcode_id"] for c in e.critical()]
assert crit.index("ACID003") < crit.index("ACID002")                # both 18%, ACID003 is hazardous

# undo (LIFO): the most recent return is ACID003 (M001)
assert e.undo_stack.peek()["barcode_id"] == "ACID003"
u = e.undo_last("M001")
assert u["barcode_id"] == "ACID003" and e.get("ACID003").current_weight == 380
assert e.profile("ACID003", "M001", "MANAGER")["holding"] is True   # M001 holds it again
assert "ACID003" not in [a["barcode_id"] for a in e.pending_alerts()]   # its alert was closed
assert "ACID003" not in [c["barcode_id"] for c in e.critical()]

# alerts queue: FIFO, and the alert closed by undo is skipped (lazy deletion)
order = [e.acknowledge_next("M001")["barcode_id"] for _ in range(4)]
assert order == ["ACID002", "SALT002", "SOLV002", "OXID001"]
raises(AppError, e.acknowledge_next, "M001")

# undo refuses when the weight changed behind its back
top = e.undo_stack.peek()
e.chemicals[top["barcode_id"]].current_weight += 1
raises(Conflict, e.undo_last, "M001")
e.chemicals[top["barcode_id"]].current_weight -= 1

# undo everything: stack empties, then "Nothing to undo"
while not e.undo_stack.is_empty():
    e.undo_last("M001")
raises(AppError, e.undo_last, "M001")

# everything was saved to the database, and a restart rebuilds the same state
e2 = InventoryEngine(DB)
assert {k: c.current_weight for k, c in e2.chemicals.items()} == {k: c.current_weight for k, c in e.chemicals.items()}
assert len(e2.undo_stack) == len(e.undo_stack) == 0
conn = sqlite3.connect(DB)
assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action_type = 'UNDO_TRANSACTION'").fetchone()[0] >= 2
assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
print("ALL TESTS PASSED")
