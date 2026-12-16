"""Run:  python test_extras.py
Tests the 4 added parts: AVL tree, Trie, Graph, readiness check (throwaway database)."""
import math
import os
import random
import tempfile

import create_db
from engine import AppError, InventoryEngine
from structures import AVLTree, Graph, Trie


def raises(exc, fn, *a):
    try:
        fn(*a)
    except exc:
        return True
    raise AssertionError(f"expected {exc.__name__}")


# ======================= AVL tree on its own =======================
for seq in ([3, 2, 1], [1, 2, 3], [3, 1, 2], [1, 3, 2]):          # LL, RR, LR, RL rotations
    t = AVLTree()
    for k in seq:
        t.insert(k)
    assert t.root.key == 2 and t.is_balanced(), seq

random.seed(1)
keys = random.sample(range(10000), 1000)
t = AVLTree()
for k in keys:
    t.insert(k, k * 2)
assert [k for k, _ in t.inorder()] == sorted(keys) and len(t) == 1000
assert t.is_balanced() and t.height() <= 1.45 * math.log2(1002)
assert t.find(keys[0]) == keys[0] * 2 and t.find(-1) is None
for k in keys[:500]:
    t.delete(k)
t.delete(-5)                                                        # missing key: harmless
rest = sorted(keys[500:])
assert t.is_balanced() and len(t) == 500 and [k for k, _ in t.inorder()] == rest
assert [k for k, _ in t.range(2000, 5000)] == [k for k in rest if 2000 <= k <= 5000]
for k in rest:
    t.delete(k)
assert len(t) == 0 and t.root is None
s = AVLTree()
for i in range(1, 1024):                                            # sorted input: worst case for a plain BST
    s.insert(i)
assert s.height() == 10 and s.is_balanced()

# ======================= Trie on its own =======================
tr = Trie()
tr.insert("sodium", "a"); tr.insert("sodium", "b"); tr.insert("sodalime", "c"); tr.insert("acid", "d")
assert tr.starts_with("sod") == {"a", "b", "c"} and tr.starts_with("sodi") == {"a", "b"}
assert tr.starts_with("x") == set() and tr.starts_with("sodiumx") == set()

# ======================= Graph on its own =======================
g = Graph()
for n in "ABCDE":
    g.add_node(n)
g.add_edge("A", "B", "r1"); g.add_edge("B", "C", "r2"); g.add_edge("A", "C", "r3")
assert g.are_adjacent("B", "A") and not g.are_adjacent("A", "D")
assert g.conflicts(["A", "B", "C", "A", "D"]) == [("A", "B", "r1"), ("A", "C", "r3"), ("B", "C", "r2")]
col = g.greedy_coloring()
assert all(col[a] != col[b] for a, b, _ in g.edges()) and col["A"] != col["B"] != col["C"]
assert max(col.values()) == 2                                       # a triangle needs 3 colours
raises(ValueError, g.add_edge, "A", "A")

# ======================= Engine: the 4 features on your seed data =======================
DB = os.path.join(tempfile.mkdtemp(), "t.db")
create_db.DB_FILE = DB
create_db.create_database()
e = InventoryEngine(DB)

# --- Trie search
names = lambda rows: [r["name"] for r in rows]
assert names(e.search("sod")) == ["Sodium Chloride", "Sodium Hydroxide"]
assert names(e.search("SOD")) == ["Sodium Chloride", "Sodium Hydroxide"]          # case-insensitive
assert names(e.search("acid")) == ["Acetic Acid", "Hydrochloric Acid", "Sulfuric Acid"]  # word inside names
assert names(e.search("SOLV")) == ["Acetone", "Distilled Water", "Ethanol"]       # barcode prefix
assert e.search("") == [] and e.search("   ") == [] and e.search("zzz") == []
assert len(e.search("s", limit=3)) == 3

# --- AVL catalog
assert names(e.catalog("name")) == sorted(names(e.catalog("name")), key=str.lower) and len(e.catalog()) == 12
assert [r["barcode_id"] for r in e.catalog("stock")][:3] == ["OXID001", "ACID002", "SALT002"]   # 40, 90, 95
w = [r["current_weight"] for r in e.catalog("stock")]
assert w == sorted(w)
assert [r["barcode_id"] for r in e.catalog(min_weight=90, max_weight=285)] == \
       ["ACID002", "SALT002", "SOLV002", "BASE001", "SOLV001"]                    # inclusive range
assert e.catalog(min_weight=2000) == [] and len(e.catalog(max_weight=100)) == 3

# stock tree stays in sync after a return and after an undo
e.return_chemical("SALT003", "S001", 650)
assert [r["barcode_id"] for r in e.catalog(min_weight=600, max_weight=660)] == ["SALT003"]
assert e.catalog(min_weight=690, max_weight=710) == []                            # old key is gone
assert len(e.catalog("stock")) == 12 and e.by_stock.is_balanced()
e.undo_last("M001")
assert [r["barcode_id"] for r in e.catalog(min_weight=690, max_weight=710)] == ["SALT003"]
assert e.catalog(min_weight=600, max_weight=660) == [] and len(e.by_stock) == 12

# --- Graph: compatibility
r = e.check_compatibility(["acid001", "BASE001", "salt001", "NOPE"])
assert not r["safe"] and len(r["conflicts"]) == 1 and r["unknown"] == ["NOPE"]
assert (r["conflicts"][0]["a"], r["conflicts"][0]["b"]) == ("ACID001", "BASE001")
assert e.check_compatibility(["SALT001", "SOLV003"])["safe"] is True
assert e.check_compatibility(["OXID001", "SOLV001", "SOLV002"])["conflicts"].__len__() == 2

# profile warns about what the user already holds (S004 holds ethanol SOLV001)
p = e.profile("OXID001", "S004", "ATTENDEE")
assert [x["barcode_id"] for x in p["conflicts"]] == ["SOLV001"]
assert e.profile("SOLV003", "S004", "ATTENDEE")["conflicts"] == []                # water: no conflict
assert e.profile("SOLV001", "S004", "ATTENDEE")["conflicts"] == []                # not in conflict with itself

# --- Graph colouring: shelves
shelves = e.storage_groups()
placed = {c["barcode_id"]: s["shelf"] for s in shelves for c in s["chemicals"]}
assert len(placed) == 12
for a, b, _ in e.graph.edges():
    assert placed[a] != placed[b], (a, b)                                          # conflicts never share a shelf
assert len(shelves) <= max(e.graph.degree(n) for n in e.graph.nodes()) + 1

# --- Readiness (hash aggregation)
res = e.readiness(15, [{"barcode": "ACID002", "amount": 5}, {"barcode": "acid002", "amount": 3},   # same chemical twice: 8 per group
                       {"barcode": "SALT001", "amount": 10}, {"barcode": "SOLV002", "amount": 5},
                       {"barcode": "NOPE", "amount": 1}])
by = {l["barcode_id"]: l for l in res["lines"]}
assert by["ACID002"]["needed"] == 120 and by["ACID002"]["short"] == 30            # only 90 ml in stock
assert by["SALT001"]["short"] == 0 and by["SOLV002"]["short"] == 0
assert [s["barcode_id"] for s in res["shortfalls"]] == ["ACID002"]
assert res["unknown"] == ["NOPE"] and res["ready"] is False and res["conflicts"] == []
assert e.readiness(2, [{"barcode": "SALT001", "amount": 10}])["ready"] is True
assert len(e.readiness(1, [{"barcode": "ACID003", "amount": 1}, {"barcode": "SOLV002", "amount": 1}])["conflicts"]) == 1
for bad_groups in (0, -3, "abc", None):
    raises(AppError, e.readiness, bad_groups, [{"barcode": "SALT001", "amount": 1}])
raises(AppError, e.readiness, 2, [])
raises(AppError, e.readiness, 2, [{"barcode": "SALT001", "amount": -1}])
raises(AppError, e.readiness, 2, [{"barcode": "SALT001", "amount": "x"}])
raises(AppError, e.readiness, 2, [{"barcode": "SALT001", "amount": 0}])

print("ALL EXTRA TESTS PASSED")
