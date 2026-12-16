"""Run:  python test_ext.py      (throwaway database; your real one is never touched)
Tests the manager tools, who-holds-what, account unlock, logs and thread safety."""
import os
import tempfile
import threading

import create_db
import inventory_ext as ext
from engine import AppError, Conflict, InventoryEngine, NotFound


def raises(exc, fn, *a):
    try:
        fn(*a)
    except exc:
        return True
    raise AssertionError(f"expected {exc.__name__}")


def fresh():
    db = os.path.join(tempfile.mkdtemp(), "t.db")
    create_db.DB_FILE = db
    create_db.create_database()
    e = InventoryEngine(db)
    ext.install(e)
    return e, db


# ------------------------- Step A: add chemical -------------------------
e, db = fresh()
r = ext.add_chemical(e, "M001", "zinc001", "Zinc Chloride", "dangerous", 20, 500, "g", "Shelf F1")
assert r["barcode_id"] == "ZINC001" and r["alert_created"] is True            # 4% of capacity: low
assert [x["name"] for x in e.search("zin")] == ["Zinc Chloride"]              # trie
assert [x["barcode_id"] for x in e.catalog(min_weight=15, max_weight=25)] == ["ZINC001"]   # AVL by stock
assert e.catalog("name")[-1]["barcode_id"] == "ZINC001" and len(e.catalog()) == 13         # AVL by name (Z is last)
assert e.critical()[0]["barcode_id"] == "ZINC001"                             # heap: 4% is the lowest
assert e.pending_alerts()[-1]["barcode_id"] == "ZINC001"                      # queue
assert e.by_name.is_balanced() and e.by_stock.is_balanced()
assert e.profile("ZINC001", "S001", "ATTENDEE")["name"] == "Zinc Chloride"
for args in (("ab", "X", "GENERAL", 1, 2, "g"), ("OKAY1", "", "GENERAL", 1, 2, "g"), ("OKAY1", "X", "TOXIC", 1, 2, "g"),
             ("OKAY1", "X", "GENERAL", 1, 2, "kg"), ("OKAY1", "X", "GENERAL", "abc", 2, "g"),
             ("OKAY1", "X", "GENERAL", 5, 2, "g"), ("OKAY1", "X", "GENERAL", 1, 0, "g"),
             ("OKAY1", "X", "GENERAL", -1, 5, "g"), ("OKAY1", "X", "GENERAL", "nan", 5, "g"),
             ("BAD CODE", "X", "GENERAL", 1, 2, "g")):
    raises(AppError, ext.add_chemical, e, "M001", *args)
raises(Conflict, ext.add_chemical, e, "M001", "ACID001", "Dup", "GENERAL", 1, 2, "g")
assert len(e.chemicals) == 13                                                  # nothing half-added by bad input
e2 = InventoryEngine(db)                                                       # survives a restart
assert "ZINC001" in e2.chemicals and e2.search("zin")[0]["name"] == "Zinc Chloride"

# ------------------------- Step A: restock -------------------------
r = ext.restock(e, "M001", "acid002", 20)                                      # 90 -> 110 ml = 22%: alert closes
assert r["current_weight"] == 110 and r["alerts_closed"] == 1
assert "ACID002" not in [a["barcode_id"] for a in e.pending_alerts()]
assert "ACID002" not in [c["barcode_id"] for c in e.critical()]
assert [x["barcode_id"] for x in e.catalog(min_weight=109, max_weight=111)] == ["ACID002"]
r = ext.restock(e, "M001", "SALT002", 5)                                       # 95 -> 100 = 10%: still low, alert stays
assert r["alerts_closed"] == 0 and "SALT002" in [a["barcode_id"] for a in e.pending_alerts()]
raises(AppError, ext.restock, e, "M001", "SALT001", 99999)                     # more than the container holds
raises(AppError, ext.restock, e, "M001", "SALT001", -5)
raises(AppError, ext.restock, e, "M001", "SALT001", "abc")
raises(NotFound, ext.restock, e, "M001", "NOPE", 5)
assert e.by_stock.is_balanced() and len(e.by_stock) == 13
assert any("RESTOCK" in l["action_type"] for l in ext.logs(e, "audit"))

# ------------------------- Step D: undo skips returns blocked by a restock -------------------------
assert e.undo_stack.peek()["barcode_id"] == "SOLV001"                          # latest completed return (285 ml)
ext.restock(e, "M001", "SOLV001", 100)                                         # 285 -> 385, so that return is now stale
raises(Conflict, e.undo_last, "M001")                                          # plain undo would be stuck forever
u = ext.undo_latest_possible(e, "M001")
assert u["skipped"] == 1 and u["barcode_id"] == "BASE002" and e.get("BASE002").current_weight == 400

# ------------------------- Step B: who holds what -------------------------
e, db = fresh()
b = ext.open_borrows(e)
assert sorted((x["user_id"], x["barcode_id"]) for x in b) == [("M001", "ACID003"), ("S001", "SALT003"),
                                                              ("S002", "SOLV001"), ("S004", "SOLV001")]
assert all(not x["overdue"] or x["hours_held"] >= ext.OVERDUE_HOURS for x in b)
with e._conn() as conn:
    conn.execute("INSERT INTO transactions (barcode_id, user_id, action, weight_before, result, timestamp) "
                 "VALUES ('ACID002', 'S002', 'BORROW', 90, 'COMPLETED', '2020-01-01 00:00:00')")   # very old
    conn.execute("INSERT INTO transactions (barcode_id, user_id, action, weight_before, result) "
                 "VALUES ('SALT001', 'S002', 'BORROW', 480, 'COMPLETED')")                       # just now
b = {(x["user_id"], x["barcode_id"]): x for x in ext.open_borrows(e)}
assert b[("S002", "ACID002")]["overdue"] is True and b[("S002", "ACID002")]["hours_held"] > 1000
assert b[("S002", "SALT001")]["overdue"] is False and b[("S002", "SALT001")]["hours_held"] == 0
m = ext.my_chemicals(e, "S004")
assert [x["barcode_id"] for x in m["holding"]] == ["SOLV001"]
assert [x["barcode_id"] for x in m["pending"]] == ["BASE001"]                  # waiting for approval
assert m["history"][0]["transaction_id"] > m["history"][-1]["transaction_id"] and len(m["history"]) <= 15
assert ext.my_chemicals(e, "S003") == {"holding": [], "pending": [], "history": []}
e.return_chemical("SALT003", "S001", 650)                                      # returning removes it from the list
assert "SALT003" not in [x["barcode_id"] for x in ext.open_borrows(e, "S001")]

# ------------------------- Step C: accounts and logs -------------------------
users = {u["user_id"]: u for u in ext.users_overview(e)}
assert users["S005"]["locked"] is True and users["S001"]["locked"] is False and len(users) == 7
raises(AppError, ext.unlock_user, e, "M001", "S001")                           # not locked
raises(NotFound, ext.unlock_user, e, "M001", "NOPE")
ext.unlock_user(e, "M001", "S005")
assert {u["user_id"]: u for u in ext.users_overview(e)}["S005"]["locked"] is False
assert ext.logs(e, "audit", 5)[0]["action_type"] == "UNLOCK_ACCOUNT"
assert len(ext.logs(e, "audit", 2)) == 2 and len(ext.logs(e, "logins", 999)) <= 200
assert ext.logs(e, "transactions", "abc") and ext.logs(e, "logins")[0]["user_id_tried"] == "S005"
raises(AppError, ext.logs, e, "passwords")

# ------------------------- Step D: thread safety -------------------------
e, db = fresh()
errors = []


def writer(k):
    try:
        for i in range(10):
            ext.add_chemical(e, "M001", f"T{k}X{i:02d}", f"Test Salt {k}-{i}", "GENERAL", 100 + i, 500, "g")
    except Exception as err:
        errors.append(repr(err))


def reader():
    try:
        for _ in range(150):
            e.catalog("name"); e.search("test"); e.critical(); e.catalog(min_weight=50, max_weight=300)
    except Exception as err:
        errors.append(repr(err))


threads = [threading.Thread(target=writer, args=(k,)) for k in range(8)] + [threading.Thread(target=reader) for _ in range(4)]
[t.start() for t in threads]
[t.join() for t in threads]
assert not errors, errors[:3]
assert len(e.chemicals) == 12 + 80 and len(e.by_name) == 92 and len(e.by_stock) == 92 and len(e.heap) == 92
assert e.by_name.is_balanced() and e.by_stock.is_balanced()
assert len(e.search("test", limit=50)) == 50 and len(e.catalog("name")) == 92
assert len(InventoryEngine(db).chemicals) == 92                                 # all saved to the database

print("ALL EXT TESTS PASSED")
