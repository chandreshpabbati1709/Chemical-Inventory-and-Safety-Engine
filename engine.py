"""DSA engine for the chemical lab, built on YOUR test_inventory.db schema.

Hash map (dict)   barcode -> Chemical            O(1) QR lookup and stock update
MinHeap           barcode -> % remaining          most depleted chemical first
Queue             open alerts, oldest first       manager handles them in order (FIFO)
Stack             completed returns               undo the most recent one (LIFO)
Graph             incompatible chemical pairs     safety warnings + storage groups (colouring)
Trie              names / barcodes by prefix      autocomplete search
AVL tree (x2)     catalog by name, stock by weight  sorted catalog and range queries
Hash aggregation  recipe x groups vs stock        lab readiness check

Only this module changes the `chemicals` table, so the in-memory copies stay in sync.
(Borrow and approval in app.py do not change chemical weights.)
"""
import re
import sqlite3
from dataclasses import dataclass

from structures import AVLTree, Graph, MinHeap, Queue, Stack, Trie

HAZARD_RANK = {"GENERAL": 0, "DANGEROUS": 1, "HAZARDOUS": 2}

# Incompatible pairs for the lab's chemicals (barcode, barcode, why).
# EDUCATIONAL starter list for this project: check every pair against the real
# Safety Data Sheets / your institute's compatibility chart before relying on it.
INCOMPATIBLE = [
    ("ACID001", "BASE001", "Acid + strong base: violent exothermic neutralisation, can splatter"),
    ("ACID001", "BASE002", "Hydrochloric acid + ammonia: dense irritating fumes"),
    ("ACID002", "BASE001", "Acid + strong base: violent exothermic neutralisation, can splatter"),
    ("ACID002", "BASE002", "Acid + ammonia solution: exothermic reaction"),
    ("ACID003", "BASE001", "Concentrated sulfuric acid + strong base: violent exothermic neutralisation"),
    ("ACID003", "BASE002", "Concentrated sulfuric acid + ammonia solution: violent exothermic reaction"),
    ("ACID001", "OXID001", "Hydrochloric acid + hydrogen peroxide can release chlorine gas"),
    ("ACID002", "OXID001", "Acetic acid + hydrogen peroxide forms peracetic acid (explosion risk)"),
    ("ACID003", "SOLV002", "Concentrated sulfuric acid + acetone: violent exothermic reaction"),
    ("ACID003", "SALT003", "Sulfuric acid + nitrate salt releases nitric acid fumes"),
    ("OXID001", "SOLV001", "Hydrogen peroxide + ethanol: fire / explosion risk"),
    ("OXID001", "SOLV002", "Hydrogen peroxide + acetone: can form explosive peroxides"),
    ("SALT003", "SOLV001", "Nitrate oxidiser + flammable solvent: fire risk"),
    ("SALT003", "SOLV002", "Nitrate oxidiser + flammable solvent: fire risk"),
]


def _tokens(c):
    """Words we can search by: the barcode plus every word of the chemical's name."""
    return {c.barcode_id.lower(), *re.findall(r"[a-z0-9]+", c.name.lower())}


class AppError(Exception):
    status = 400


class NotFound(AppError):
    status = 404


class NotAllowed(AppError):
    status = 403


class Conflict(AppError):
    status = 409


@dataclass
class Chemical:
    barcode_id: str
    name: str
    hazard: str
    current_weight: float
    max_capacity: float
    unit: str
    location: str

    @property
    def percent(self):
        return round(100 * self.current_weight / self.max_capacity, 1)

    @property
    def is_low(self):
        return self.current_weight < 0.2 * self.max_capacity      # strictly below 20%


class InventoryEngine:
    def __init__(self, db_file):
        self.db_file = db_file
        with self._conn() as conn:
            rows = conn.execute("SELECT barcode_id, name, hazard, current_weight, max_capacity, "
                                "unit, location FROM chemicals").fetchall()
            alerts = conn.execute("SELECT alert_id, barcode_id, weight_percent, hazard FROM alerts "
                                  "WHERE is_resolved = 0 ORDER BY alert_id").fetchall()
            returns = conn.execute("SELECT transaction_id, barcode_id, user_id, weight_before, weight_after "
                                   "FROM transactions WHERE action = 'RETURN' AND result = 'COMPLETED' "
                                   "ORDER BY transaction_id").fetchall()

        self.chemicals = {r["barcode_id"]: Chemical(**dict(r)) for r in rows}      # 1) hash map

        self.heap = MinHeap()                                                       # 2) min-heap
        for c in self.chemicals.values():
            self.heap.push(c.barcode_id, self._key(c))

        self.alerts = Queue()                                                       # 3) FIFO queue
        self.open_alert_ids = set()
        for a in alerts:
            self.alerts.enqueue(dict(a))
            self.open_alert_ids.add(a["alert_id"])

        self.undo_stack = Stack()                                                   # 4) stack
        for t in returns:
            self.undo_stack.push(dict(t))

        self.trie = Trie()                                                          # 5) autocomplete
        self.by_name = AVLTree()                                                    # 6) sorted catalog
        self.by_stock = AVLTree()                                                   #    range by weight
        self.graph = Graph()                                                        # 7) incompatibility
        for c in self.chemicals.values():
            for token in _tokens(c):
                self.trie.insert(token, c.barcode_id)
            self.by_name.insert((c.name.lower(), c.barcode_id), c.barcode_id)
            self.by_stock.insert((c.current_weight, c.barcode_id), c.barcode_id)
            self.graph.add_node(c.barcode_id)
        for a, b, why in INCOMPATIBLE:
            if a in self.chemicals and b in self.chemicals:
                self.graph.add_edge(a, b, why)

    # ------------------------------------------------------------ helpers
    def _conn(self):
        conn = sqlite3.connect(self.db_file)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @staticmethod
    def _key(c):
        return (c.current_weight / c.max_capacity * 100, -HAZARD_RANK[c.hazard])

    def get(self, barcode):
        return self.chemicals.get(str(barcode).strip().upper())

    def _reindex_stock(self, c, old_weight):
        """The stock tree is keyed by weight, so a weight change = delete old key + insert new."""
        self.by_stock.delete((old_weight, c.barcode_id))
        self.by_stock.insert((c.current_weight, c.barcode_id), c.barcode_id)

    def _held(self, conn, user_id):
        """Barcodes this user has borrowed and not yet returned."""
        rows = conn.execute(
            "SELECT DISTINCT t.barcode_id FROM transactions t WHERE t.user_id = ? "
            "AND t.action = 'BORROW' AND t.result = 'COMPLETED' AND NOT EXISTS ("
            "SELECT 1 FROM transactions r WHERE r.barcode_id = t.barcode_id "
            "AND r.user_id = t.user_id AND r.action = 'RETURN' AND r.result = 'COMPLETED' "
            "AND r.transaction_id > t.transaction_id)", (user_id,)).fetchall()
        return [r["barcode_id"] for r in rows]

    def _holding(self, conn, barcode, user_id):
        """Same rule as /api/borrow: a completed BORROW with no later completed RETURN."""
        return conn.execute(
            "SELECT 1 FROM transactions t WHERE t.barcode_id = ? AND t.user_id = ? "
            "AND t.action = 'BORROW' AND t.result = 'COMPLETED' AND NOT EXISTS ("
            "SELECT 1 FROM transactions r WHERE r.barcode_id = t.barcode_id "
            "AND r.user_id = t.user_id AND r.action = 'RETURN' AND r.result = 'COMPLETED' "
            "AND r.transaction_id > t.transaction_id)", (barcode, user_id)).fetchone() is not None

    # ------------------------------------------------------- QR lookup
    def profile(self, barcode, user_id, role):
        c = self.get(barcode)
        if c is None:                                                  # hash-map lookup, O(1)
            raise NotFound("No chemical registered for this barcode.")
        with self._conn() as conn:
            holding = self._holding(conn, c.barcode_id, user_id)
            held = self._held(conn, user_id)
            pending = conn.execute(
                "SELECT 1 FROM transactions WHERE barcode_id = ? AND user_id = ? "
                "AND action = 'BORROW' AND result = 'PENDING'", (c.barcode_id, user_id)).fetchone() is not None
        return {
            "barcode_id": c.barcode_id, "name": c.name, "hazard": c.hazard,
            "current_weight": c.current_weight, "max_capacity": c.max_capacity,
            "unit": c.unit, "location": c.location, "percent": c.percent, "low": c.is_low,
            "holding": holding, "pending": pending,
            "needs_approval": c.hazard == "HAZARDOUS" and role != "MANAGER",
            "conflicts": [{"barcode_id": h, "name": self.chemicals[h].name,
                           "reason": self.graph.reason(c.barcode_id, h)}
                          for h in held if h != c.barcode_id and self.graph.are_adjacent(c.barcode_id, h)],
        }

    # ------------------------------------------------------- RETURN
    def return_chemical(self, barcode, user_id, weight_after):
        c = self.get(barcode)
        if c is None:
            raise NotFound("No chemical registered for this barcode.")
        try:
            weight_after = float(weight_after)
        except (TypeError, ValueError):
            raise AppError("Enter the weight as a number.")
        if weight_after != weight_after or weight_after < 0:           # NaN or negative
            raise AppError("Weight cannot be negative.")
        if weight_after > c.current_weight:
            raise AppError(f"Weight after use ({weight_after:g} {c.unit}) cannot be more than the "
                           f"recorded {c.current_weight:g} {c.unit}.")

        before = c.current_weight
        new_alert = None
        with self._conn() as conn:
            if not self._holding(conn, c.barcode_id, user_id):
                raise Conflict("You have not borrowed this chemical, so there is nothing to return.")
            cur = conn.execute(
                "INSERT INTO transactions (barcode_id, user_id, action, weight_before, weight_after, result) "
                "VALUES (?, ?, 'RETURN', ?, ?, 'COMPLETED')", (c.barcode_id, user_id, before, weight_after))
            tx_id = cur.lastrowid
            conn.execute("UPDATE chemicals SET current_weight = ? WHERE barcode_id = ?",
                         (weight_after, c.barcode_id))
            c_low = weight_after < 0.2 * c.max_capacity
            if c_low and not conn.execute("SELECT 1 FROM alerts WHERE barcode_id = ? AND is_resolved = 0",
                                          (c.barcode_id,)).fetchone():
                pct = round(100 * weight_after / c.max_capacity, 1)
                cur = conn.execute("INSERT INTO alerts (barcode_id, weight_percent, hazard) VALUES (?, ?, ?)",
                                   (c.barcode_id, pct, c.hazard))
                new_alert = {"alert_id": cur.lastrowid, "barcode_id": c.barcode_id,
                             "weight_percent": pct, "hazard": c.hazard}
        # database saved (all or nothing) -> now update memory
        c.current_weight = weight_after
        self.heap.update(c.barcode_id, self._key(c))
        self._reindex_stock(c, before)
        self.undo_stack.push({"transaction_id": tx_id, "barcode_id": c.barcode_id, "user_id": user_id,
                              "weight_before": before, "weight_after": weight_after})
        if new_alert:
            self.alerts.enqueue(new_alert)
            self.open_alert_ids.add(new_alert["alert_id"])
        return {"transaction_id": tx_id, "used": round(before - weight_after, 3),
                "low": c.is_low, "alert_created": new_alert is not None}

    # --------------------------------------------------------- UNDO
    def undo_last(self, manager_id):
        if self.undo_stack.is_empty():
            raise AppError("Nothing to undo.")
        tx = self.undo_stack.peek()
        c = self.chemicals[tx["barcode_id"]]
        if c.current_weight != tx["weight_after"]:
            raise Conflict("The recorded weight changed after that return, so it cannot be undone safely.")

        restored = tx["weight_before"]
        resolved_alerts = []
        with self._conn() as conn:
            conn.execute("UPDATE transactions SET result = 'UNDONE' WHERE transaction_id = ?",
                         (tx["transaction_id"],))
            conn.execute("UPDATE chemicals SET current_weight = ? WHERE barcode_id = ?", (restored, c.barcode_id))
            conn.execute("INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?, 'UNDO_TRANSACTION', ?, ?)",
                         (manager_id, c.barcode_id,
                          f"Undid transaction {tx['transaction_id']} ({tx['weight_after']:g} restored to {restored:g})"))
            if restored >= 0.2 * c.max_capacity:                       # no longer low: close its alerts
                for r in conn.execute("SELECT alert_id FROM alerts WHERE barcode_id = ? AND is_resolved = 0",
                                      (c.barcode_id,)).fetchall():
                    resolved_alerts.append(r["alert_id"])
                    conn.execute("UPDATE alerts SET is_resolved = 1 WHERE alert_id = ?", (r["alert_id"],))
                    conn.execute("INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?, 'RESOLVE_ALERT', ?, ?)",
                                 (manager_id, c.barcode_id, f"Alert {r['alert_id']} resolved after undo"))
        self.undo_stack.pop()
        old = c.current_weight
        c.current_weight = restored
        self.heap.update(c.barcode_id, self._key(c))
        self._reindex_stock(c, old)
        for aid in resolved_alerts:                                    # lazy removal from the queue
            self.open_alert_ids.discard(aid)
        return {"undone": tx["transaction_id"], "barcode_id": c.barcode_id, "restored_weight": restored}

    # ------------------------------------------------------- ALERTS
    def critical(self):
        """Chemicals under 20%, most depleted first (pops a COPY of the heap)."""
        h, out = self.heap.copy(), []
        while len(h):
            barcode, _ = h.pop()
            c = self.chemicals[barcode]
            if not c.is_low:
                break
            out.append({"barcode_id": c.barcode_id, "name": c.name, "hazard": c.hazard,
                        "percent": c.percent, "unit": c.unit, "current_weight": c.current_weight})
        return out

    def pending_alerts(self):
        """Open alerts, oldest first."""
        out = []
        for a in self.alerts.to_list():
            if a["alert_id"] in self.open_alert_ids:
                c = self.chemicals[a["barcode_id"]]
                out.append({**a, "name": c.name})
        return out

    def acknowledge_next(self, manager_id):
        while len(self.alerts):
            a = self.alerts.dequeue()
            if a["alert_id"] not in self.open_alert_ids:               # skip alerts closed by an undo
                continue
            with self._conn() as conn:
                conn.execute("UPDATE alerts SET is_resolved = 1 WHERE alert_id = ?", (a["alert_id"],))
                conn.execute("INSERT INTO audit_log (user_id, action_type, barcode_id, details) VALUES (?, 'RESOLVE_ALERT', ?, ?)",
                             (manager_id, a["barcode_id"], f"Alert {a['alert_id']} acknowledged"))
            self.open_alert_ids.discard(a["alert_id"])
            return {**a, "name": self.chemicals[a["barcode_id"]].name}
        raise AppError("No pending alerts.")

    # ===================================================== AUTOCOMPLETE (Trie)
    def _row(self, c):
        return {"barcode_id": c.barcode_id, "name": c.name, "hazard": c.hazard,
                "current_weight": c.current_weight, "max_capacity": c.max_capacity,
                "unit": c.unit, "percent": c.percent, "location": c.location}

    def search(self, prefix, limit=10):
        prefix = str(prefix or "").strip().lower()
        if not prefix:
            return []
        ids = self.trie.starts_with(prefix)                           # O(L + matches)
        rows = sorted((self.chemicals[i] for i in ids), key=lambda c: (c.name.lower(), c.barcode_id))
        return [self._row(c) for c in rows[:limit]]

    # ============================================= SORTED CATALOG (AVL trees)
    def catalog(self, sort="name", min_weight=None, max_weight=None):
        if min_weight is not None or max_weight is not None:          # range query, O(log n + m)
            lo = (float("-inf") if min_weight is None else float(min_weight), "")
            hi = (float("inf") if max_weight is None else float(max_weight), "\uffff")
            pairs = self.by_stock.range(lo, hi)
        elif sort == "stock":
            pairs = self.by_stock.inorder()                           # ascending by weight
        else:
            pairs = self.by_name.inorder()                            # alphabetical
        return [self._row(self.chemicals[barcode]) for _, barcode in pairs]

    # ======================================= INCOMPATIBILITY (Graph)
    def check_compatibility(self, barcodes):
        codes, unknown = [], []
        for b in barcodes:
            b = str(b).strip().upper()
            (codes if b in self.chemicals else unknown).append(b)
        found = [{"a": a, "a_name": self.chemicals[a].name, "b": b, "b_name": self.chemicals[b].name,
                  "reason": why} for a, b, why in self.graph.conflicts(codes)]
        return {"safe": not found, "conflicts": found, "unknown": unknown}

    def storage_groups(self):
        """Colour the graph: chemicals with the same colour may share a shelf safely."""
        colour = self.graph.greedy_coloring()
        groups = {}
        for barcode, col in colour.items():
            groups.setdefault(col, []).append(barcode)
        return [{"shelf": col + 1,
                 "chemicals": [{"barcode_id": b, "name": self.chemicals[b].name} for b in sorted(members)]}
                for col, members in sorted(groups.items())]

    # =========================================== LAB READINESS (hash aggregation)
    def readiness(self, groups, recipe):
        try:
            groups = int(groups)
        except (TypeError, ValueError):
            raise AppError("Number of groups must be a whole number.")
        if groups < 1:
            raise AppError("Number of groups must be at least 1.")
        if not recipe:
            raise AppError("Add at least one chemical to the recipe.")

        per_group, unknown = {}, []                                   # hash map: barcode -> amount per group
        for item in recipe:
            barcode = str(item.get("barcode", "")).strip().upper()
            try:
                amount = float(item.get("amount"))
            except (TypeError, ValueError):
                raise AppError(f"Amount for {barcode or 'a row'} must be a number.")
            if amount != amount or amount <= 0:
                raise AppError(f"Amount for {barcode or 'a row'} must be greater than zero.")
            if barcode not in self.chemicals:
                unknown.append(barcode)
                continue
            per_group[barcode] = per_group.get(barcode, 0) + amount   # same chemical twice: add up

        shortfalls, lines = [], []
        for barcode, amount in per_group.items():                     # O(M): one pass, O(1) per lookup
            c = self.chemicals[barcode]
            needed = round(amount * groups, 3)
            short = round(max(0.0, needed - c.current_weight), 3)
            lines.append({"barcode_id": barcode, "name": c.name, "unit": c.unit, "needed": needed,
                          "available": c.current_weight, "short": short})
            if short > 0:
                shortfalls.append(lines[-1])
        return {"groups": groups, "ready": not shortfalls and not unknown, "lines": lines,
                "shortfalls": shortfalls, "unknown": unknown,
                "conflicts": self.check_compatibility(list(per_group))["conflicts"]}
