import sqlite3

conn = sqlite3.connect("test_inventory.db")
conn.row_factory = sqlite3.Row

def show(title, sql):
    print("\n==", title, "==")
    for row in conn.execute(sql):
        print(tuple(row))

print("Row counts")
for table in ["users", "login_log", "chemicals", "transactions", "alerts", "audit_log"]:
    count = conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
    print("  " + table + ":", count)

problems = conn.execute("PRAGMA foreign_key_check").fetchall()
print("Foreign key problems:", len(problems))

show("Users",
     "SELECT user_id, full_name, role, is_active, failed_attempts FROM users")

show("Chemicals below 20% (most depleted first)",
     "SELECT barcode_id, name, hazard, "
     "ROUND(current_weight * 100.0 / max_capacity, 1) AS pct "
     "FROM chemicals WHERE current_weight * 100.0 / max_capacity < 20 ORDER BY pct")

show("Open alerts (oldest first)",
     "SELECT alert_id, barcode_id, weight_percent, hazard "
     "FROM alerts WHERE is_resolved = 0 ORDER BY alert_id")

show("Open borrows (not yet returned)",
     "SELECT t.user_id, t.barcode_id, t.timestamp FROM transactions t "
     "WHERE t.action = 'BORROW' AND t.result = 'COMPLETED' AND NOT EXISTS ("
     "SELECT 1 FROM transactions r WHERE r.barcode_id = t.barcode_id "
     "AND r.user_id = t.user_id AND r.action = 'RETURN' AND r.result = 'COMPLETED' "
     "AND r.transaction_id > t.transaction_id) ORDER BY t.transaction_id")

show("Pending approvals",
     "SELECT transaction_id, barcode_id, user_id, timestamp "
     "FROM transactions WHERE result = 'PENDING'")

show("Barcodes starting with ACID",
     "SELECT barcode_id, name FROM chemicals WHERE barcode_id LIKE 'ACID%' ORDER BY barcode_id")

conn.close()