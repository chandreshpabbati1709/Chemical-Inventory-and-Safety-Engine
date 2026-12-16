import sqlite3
import hashlib

DB_FILE = "test_inventory.db"

def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

def create_database():
    conn = sqlite3.connect(DB_FILE)
    conn.execute("PRAGMA foreign_keys = ON")
    cur = conn.cursor()

    # ---------------- TABLES ----------------
    cur.executescript("""
    DROP TABLE IF EXISTS audit_log;
    DROP TABLE IF EXISTS alerts;
    DROP TABLE IF EXISTS transactions;
    DROP TABLE IF EXISTS chemicals;
    DROP TABLE IF EXISTS login_log;
    DROP TABLE IF EXISTS users;

    CREATE TABLE users (
      user_id TEXT PRIMARY KEY,
      full_name TEXT NOT NULL,
      email TEXT UNIQUE,
      password_hash TEXT NOT NULL,
      role TEXT NOT NULL CHECK (role IN ('ATTENDEE','MANAGER')),
      is_active INTEGER NOT NULL DEFAULT 1,
      failed_attempts INTEGER NOT NULL DEFAULT 0
    );

    CREATE TABLE login_log (
      log_id INTEGER PRIMARY KEY AUTOINCREMENT,
      user_id_tried TEXT NOT NULL,
      success INTEGER NOT NULL,
      attempted_at TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE chemicals (
      barcode_id TEXT PRIMARY KEY,
      name TEXT NOT NULL,
      hazard TEXT NOT NULL CHECK (hazard IN ('GENERAL','DANGEROUS','HAZARDOUS')),
      current_weight REAL NOT NULL CHECK (current_weight >= 0),
      max_capacity REAL NOT NULL CHECK (max_capacity > 0),
      unit TEXT NOT NULL DEFAULT 'g' CHECK (unit IN ('g','ml')),
      location TEXT,
      CHECK (current_weight <= max_capacity)
    );

    CREATE TABLE transactions (
      transaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
      barcode_id TEXT NOT NULL REFERENCES chemicals(barcode_id),
      user_id TEXT NOT NULL REFERENCES users(user_id),
      action TEXT NOT NULL CHECK (action IN ('BORROW','RETURN')),
      weight_before REAL,
      weight_after REAL,
      result TEXT NOT NULL DEFAULT 'COMPLETED'
        CHECK (result IN ('COMPLETED','PENDING','DENIED','UNDONE')),
      reviewed_by TEXT REFERENCES users(user_id),
      timestamp TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE alerts (
      alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
      barcode_id TEXT NOT NULL REFERENCES chemicals(barcode_id),
      weight_percent REAL NOT NULL,
      hazard TEXT NOT NULL CHECK (hazard IN ('GENERAL','DANGEROUS','HAZARDOUS')),
      created_at TEXT DEFAULT CURRENT_TIMESTAMP,
      is_resolved INTEGER NOT NULL DEFAULT 0
    );

    CREATE TABLE audit_log (
      log_id INTEGER PRIMARY KEY AUTOINCREMENT,
      user_id TEXT NOT NULL REFERENCES users(user_id),
      action_type TEXT NOT NULL,
      barcode_id TEXT REFERENCES chemicals(barcode_id),
      details TEXT,
      timestamp TEXT DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # ---------------- USERS ----------------
    # (user_id, full_name, email, password, role, is_active, failed_attempts)
    users = [
        ("M001", "Lab Manager One", "manager@lab.com",  "Manager@123", "MANAGER",  1, 0),
        ("M002", "Lab Manager Two", "manager2@lab.com", "Manager@456", "MANAGER",  1, 0),
        ("S001", "Student One",     "s1@lab.com",       "Student@123", "ATTENDEE", 1, 0),
        ("S002", "Student Two",     "s2@lab.com",       "Student@456", "ATTENDEE", 1, 0),
        ("S003", "Disabled User",   "old@lab.com",      "Old@123",     "ATTENDEE", 0, 0),
        ("S004", "Student Four",    "s4@lab.com",       "Student@789", "ATTENDEE", 1, 0),
        ("S005", "Locked User",     "s5@lab.com",       "Locked@123",  "ATTENDEE", 1, 5),
    ]
    for uid, name, email, pw, role, active, fails in users:
        cur.execute(
            "INSERT INTO users (user_id, full_name, email, password_hash, role, is_active, failed_attempts) "
            "VALUES (?,?,?,?,?,?,?)",
            (uid, name, email, hash_password(pw), role, active, fails),
        )

    # ---------------- CHEMICALS ----------------
    # (barcode, name, hazard, current_weight, max_capacity, unit, location)
    chemicals = [
        ("ACID001", "Hydrochloric Acid",  "HAZARDOUS", 450,  500,  "ml", "Shelf A1"),
        ("ACID002", "Acetic Acid",        "DANGEROUS",  90,  500,  "ml", "Shelf A2"),
        ("ACID003", "Sulfuric Acid",      "HAZARDOUS", 380,  500,  "ml", "Shelf A3"),
        ("BASE001", "Sodium Hydroxide",   "HAZARDOUS", 250,  500,  "g",  "Shelf B1"),
        ("BASE002", "Ammonium Hydroxide", "DANGEROUS", 390,  500,  "ml", "Shelf B2"),
        ("SALT001", "Sodium Chloride",    "GENERAL",   480,  500,  "g",  "Shelf C1"),
        ("SALT002", "Copper Sulfate",     "DANGEROUS",  95, 1000,  "g",  "Shelf C2"),
        ("SALT003", "Potassium Nitrate",  "DANGEROUS", 700, 1000,  "g",  "Shelf C3"),
        ("SOLV001", "Ethanol",            "DANGEROUS", 285, 1000,  "ml", "Shelf D1"),
        ("SOLV002", "Acetone",            "DANGEROUS", 150, 1000,  "ml", "Shelf D2"),
        ("SOLV003", "Distilled Water",    "GENERAL",   900, 1000,  "ml", "Shelf D3"),
        ("OXID001", "Hydrogen Peroxide",  "HAZARDOUS",  40,  500,  "ml", "Shelf E1"),
    ]
    cur.executemany(
        "INSERT INTO chemicals (barcode_id, name, hazard, current_weight, max_capacity, "
        "unit, location) VALUES (?,?,?,?,?,?,?)",
        chemicals,
    )

    # ---------------- TRANSACTIONS ----------------
    # (barcode, user, action, before, after, result, reviewed_by, timestamp)
    transactions = [
        ("ACID002", "S001", "BORROW", 100, None, "COMPLETED", None,   "2026-11-25 09:10:00"),  # 1
        ("ACID002", "S001", "RETURN", 100, 90,   "COMPLETED", None,   "2026-11-25 11:30:00"),  # 2  -> 18%
        ("ACID001", "S002", "BORROW", 450, None, "DENIED",    "M001", "2026-11-25 14:00:00"),  # 3  hazardous, refused
        ("SALT002", "S002", "BORROW", 120, None, "COMPLETED", None,   "2026-11-26 10:00:00"),  # 4
        ("SALT002", "S002", "RETURN", 120, 95,   "COMPLETED", None,   "2026-11-26 12:15:00"),  # 5  -> 9.5%
        ("SOLV002", "S004", "BORROW", 200, None, "COMPLETED", None,   "2026-11-27 09:30:00"),  # 6
        ("SOLV002", "S004", "RETURN", 200, 150,  "COMPLETED", None,   "2026-11-27 11:45:00"),  # 7  -> 15%
        ("OXID001", "M001", "BORROW", 100, None, "COMPLETED", None,   "2026-11-28 13:00:00"),  # 8
        ("OXID001", "M001", "RETURN", 100, 40,   "COMPLETED", None,   "2026-11-28 15:20:00"),  # 9  -> 8%
        ("BASE002", "S002", "BORROW", 400, None, "COMPLETED", None,   "2026-11-29 09:00:00"),  # 10
        ("BASE002", "S002", "RETURN", 400, 39,   "UNDONE",    None,   "2026-11-29 10:30:00"),  # 11 typo (should be 390)
        ("BASE002", "S002", "RETURN", 400, 390,  "COMPLETED", None,   "2026-11-29 10:45:00"),  # 12 corrected
        ("SALT003", "S001", "BORROW", 700, None, "COMPLETED", None,   "2026-11-30 09:00:00"),  # 13 still open
        ("ACID003", "M001", "BORROW", 380, None, "COMPLETED", None,   "2026-11-30 10:00:00"),  # 14 still open
        ("SOLV001", "S001", "BORROW", 300, None, "COMPLETED", None,   "2026-12-01 09:00:00"),  # 15 shared bottle
        ("SOLV001", "S002", "BORROW", 300, None, "COMPLETED", None,   "2026-12-01 09:05:00"),  # 16 shared bottle
        ("SOLV001", "S004", "BORROW", 300, None, "COMPLETED", None,   "2026-12-01 09:10:00"),  # 17 shared bottle
        ("SOLV001", "S001", "RETURN", 300, 285,  "COMPLETED", None,   "2026-12-01 11:00:00"),  # 18 S001 done
        ("BASE001", "S004", "BORROW", 250, None, "PENDING",   None,   "2026-12-01 09:20:00"),  # 19 waiting for manager
    ]
    cur.executemany(
        "INSERT INTO transactions (barcode_id, user_id, action, weight_before, weight_after, "
        "result, reviewed_by, timestamp) VALUES (?,?,?,?,?,?,?,?)",
        transactions,
    )

    # ---------------- ALERTS (oldest first = FIFO order) ----------------
    # (barcode, weight_percent, hazard, created_at, is_resolved)
    alerts = [
        ("ACID002", 18.0, "DANGEROUS", "2026-11-25 11:30:00", 0),
        ("SALT002",  9.5, "DANGEROUS", "2026-11-26 12:15:00", 0),
        ("SOLV002", 15.0, "DANGEROUS", "2026-11-27 11:45:00", 0),
        ("OXID001",  8.0, "HAZARDOUS", "2026-11-28 15:20:00", 0),
        ("BASE002",  7.8, "DANGEROUS", "2026-11-29 10:30:00", 1),  # resolved after the undo
    ]
    cur.executemany(
        "INSERT INTO alerts (barcode_id, weight_percent, hazard, created_at, is_resolved) "
        "VALUES (?,?,?,?,?)",
        alerts,
    )

    # ---------------- AUDIT LOG (manager actions) ----------------
    # (user, action_type, barcode, details, timestamp)
    audit = [
        ("M002", "ADD_CHEMICAL",     "SOLV003", "Added Distilled Water to the inventory",         "2026-11-24 08:00:00"),
        ("M001", "DENY_HAZARDOUS",   "ACID001", "DENY request 3 from S002",                       "2026-11-25 14:05:00"),
        ("M001", "UNDO_TRANSACTION", "BASE002", "Undid transaction 11 (wrong weight 39 entered)", "2026-11-29 10:40:00"),
        ("M001", "RESOLVE_ALERT",    "BASE002", "Alert 5 resolved after undo",                    "2026-11-29 10:40:30"),
    ]
    cur.executemany(
        "INSERT INTO audit_log (user_id, action_type, barcode_id, details, timestamp) "
        "VALUES (?,?,?,?,?)",
        audit,
    )

    # ---------------- LOGIN LOG ----------------
    # (user_id_tried, success, attempted_at)
    login_rows = [
        ("S002", 0, "2026-11-29 08:50:00"),
        ("S002", 1, "2026-11-29 08:51:00"),
        ("M001", 1, "2026-11-30 07:55:00"),
        ("S001", 1, "2026-11-30 08:58:00"),
        ("X999", 0, "2026-11-30 11:00:00"),
    ]
    for minute in range(5):   # five failed tries = how S005 got locked
        login_rows.append(("S005", 0, "2026-11-30 12:0%d:00" % minute))
    cur.executemany(
        "INSERT INTO login_log (user_id_tried, success, attempted_at) VALUES (?,?,?)",
        login_rows,
    )

    conn.commit()
    conn.close()
    print("Database created:", DB_FILE)

if __name__ == "__main__":
    create_database()