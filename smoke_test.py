"""One-command check of the whole website (no browser needed).

Run from your project folder:   python smoke_test.py

It builds a THROWAWAY database with create_db.py and drives your real app.py with it,
so your own test_inventory.db is never changed."""
import os
import sys
import tempfile

PROJECT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROJECT)
import create_db                      # noqa: E402

work = tempfile.mkdtemp()
os.chdir(work)                         # app.py uses the relative name "test_inventory.db"
create_db.DB_FILE = "test_inventory.db"
create_db.create_database()

import app as A                        # noqa: E402  (your real app.py, with the 3 added lines)

passed = failed = 0


def check(label, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {label}")
    else:
        failed += 1
        print(f"  FAIL  {label}  {extra}")


def login_student(c):
    return c.post("/api/login", json={"mode": "ATTENDEE", "entry_number": "S001",
                                      "email": "s1@lab.com", "password": "Student@123"})


def login_manager(c):
    return c.post("/api/login", json={"mode": "MANAGER", "full_name": "Lab Manager Two",
                                      "email": "manager2@lab.com", "access_code": "Manager@456"})


c = A.app.test_client()
print("\n1. Pages")
check("login page loads at /", c.get("/").status_code == 200)
check("/scan redirects when logged out", c.get("/scan").status_code == 302)
r = c.get("/scan?code=ACID001")
check("QR link while logged out -> login, remembering the chemical",
      r.status_code == 302 and "next=%2Fscan%3Fcode%3DACID001" in r.headers["Location"], r.headers.get("Location", ""))
r = c.get("/scan?code=%3Cscript%3Ealert(1)%3C/script%3E")
check("unsafe code is dropped from the redirect", r.status_code == 302 and "script" not in r.headers["Location"], r.headers.get("Location", ""))
check("/catalog while logged out -> login, remembering the page", "next=%2Fcatalog" in c.get("/catalog").headers["Location"])

print("\n2. Login")
check("wrong password is refused", c.post("/api/login", json={"mode": "ATTENDEE", "entry_number": "S001",
      "email": "s1@lab.com", "password": "nope"}).status_code == 401)
check("student login works", login_student(c).get_json().get("ok") is True)
check("/scan opens when logged in", c.get("/scan").status_code == 200)
check("QR link opens the scan page when logged in", c.get("/scan?code=ACID001").status_code == 200)
check("scan page can read the chemical from the link", b"extractCode" in c.get("/scan?code=ACID001").data)
check("/api/me knows the user", c.get("/api/me").get_json().get("user_id") == "S001")

print("\n3. Scan lookup (hash map)")
r = c.get("/api/chemical/salt003")
check("lookup works, lowercase barcode too", r.status_code == 200 and r.get_json()["chemical"]["name"] == "Potassium Nitrate")
check("unknown barcode gives 404", c.get("/api/chemical/NOPE").status_code == 404)

print("\n4. Borrow and return")
check("cannot return what you never borrowed",
      c.post("/api/return", json={"barcode": "SALT001", "weight_after": 400}).status_code == 409)
check("cannot return more than recorded",
      c.post("/api/return", json={"barcode": "SALT003", "weight_after": 9999}).status_code == 400)
check("cannot return a negative weight",
      c.post("/api/return", json={"barcode": "SALT003", "weight_after": -5}).status_code == 400)
r = c.post("/api/return", json={"barcode": "SALT003", "weight_after": 650})
check("valid return works (700 -> 650)", r.status_code == 200 and r.get_json()["used"] == 50)
check("borrow a general chemical", c.post("/api/borrow", json={"barcode": "SOLV003"}).get_json().get("ok") is True)
r = c.post("/api/return", json={"barcode": "SOLV003", "weight_after": 100})
check("dropping below 20% creates an alert", r.get_json().get("alert_created") is True)
check("hazardous borrow goes to pending",
      c.post("/api/borrow", json={"barcode": "ACID001"}).get_json().get("pending") is True)

print("\n5. Manager-only protection")
check("student cannot see alerts", c.get("/api/alerts").status_code == 403)
check("student cannot undo", c.post("/api/undo").status_code == 403)
c.post("/api/logout")
check("logged out: lookup refused", c.get("/api/chemical/SALT003").status_code == 401)

print("\n6. Manager tools (heap, queue, stack)")
check("manager login works", login_manager(c).get_json().get("ok") is True)
a = c.get("/api/alerts").get_json()
crit = [x["barcode_id"] for x in a["critical"]]
check("heap: most depleted first", crit[:3] == ["OXID001", "SALT002", "SOLV003"], str(crit))
queue = [x["barcode_id"] for x in a["queue"]]
check("queue: oldest alert first, new one last", queue[0] == "ACID002" and queue[-1] == "SOLV003", str(queue))
check("manager sees pending approvals", len(c.get("/api/pending").get_json()["pending"]) >= 1)
r = c.post("/api/undo")
check("stack: undo reverses the latest return (SOLV003)", r.get_json().get("barcode_id") == "SOLV003", str(r.get_json()))
queue = [x["barcode_id"] for x in c.get("/api/alerts").get_json()["queue"]]
check("undo closed that alert", "SOLV003" not in queue, str(queue))
r = c.post("/api/alerts/next")
check("acknowledge takes the oldest alert", r.get_json()["alert"]["barcode_id"] == "ACID002")

print("\n7. Search (Trie), catalog (AVL), safety graph, readiness")
s4 = A.app.test_client()
check("student S004 login", s4.post("/api/login", json={"mode": "ATTENDEE", "entry_number": "S004",
      "email": "s4@lab.com", "password": "Student@789"}).get_json().get("ok") is True)
check("/catalog opens when logged in", s4.get("/catalog").status_code == 200)
check("/catalog redirects when logged out", A.app.test_client().get("/catalog").status_code == 302)
r = s4.get("/api/search?prefix=sod").get_json()
check("trie: 'sod' finds the 2 sodium chemicals", [x["name"] for x in r["results"]] == ["Sodium Chloride", "Sodium Hydroxide"], str(r))
check("trie: empty prefix gives nothing", s4.get("/api/search?prefix=").get_json()["results"] == [])
r = s4.get("/api/catalog?sort=name").get_json()
check("avl: catalog is A to Z", r["chemicals"][0]["name"] == "Acetic Acid" and len(r["chemicals"]) == 12)
r = s4.get("/api/catalog?min=90&max=285").get_json()
check("avl: range 90-285 gives 5 chemicals", len(r["chemicals"]) == 5, str(len(r["chemicals"])))
check("avl: bad number is refused", s4.get("/api/catalog?min=abc").status_code == 400)
r = s4.post("/api/compat", json={"barcodes": ["ACID001", "BASE001"]}).get_json()
check("graph: acid + base is flagged", r["safe"] is False and len(r["conflicts"]) == 1)
check("graph: salt + water is safe", s4.post("/api/compat", json={"barcodes": ["SALT001", "SOLV003"]}).get_json()["safe"] is True)
check("graph: bad request is refused", s4.post("/api/compat", json={"barcodes": "ACID001"}).status_code == 400)
r = s4.get("/api/chemical/OXID001").get_json()["chemical"]
check("scan warns: S004 holds ethanol, oxidiser conflicts", [x["barcode_id"] for x in r["conflicts"]] == ["SOLV001"], str(r["conflicts"]))
check("student cannot use readiness", s4.post("/api/readiness", json={"groups": 2, "recipe": []}).status_code == 403)
check("student cannot see storage shelves", s4.get("/api/storage-groups").status_code == 403)
r = c.post("/api/readiness", json={"groups": 15, "recipe": [{"barcode": "ACID002", "amount": 8}, {"barcode": "SALT001", "amount": 10}]}).get_json()
check("readiness: 15 groups short on acetic acid", r["ready"] is False and r["shortfalls"][0]["barcode_id"] == "ACID002" and r["shortfalls"][0]["short"] == 30, str(r))
check("readiness: bad group count refused", c.post("/api/readiness", json={"groups": 0, "recipe": [{"barcode": "SALT001", "amount": 1}]}).status_code == 400)
sh = c.get("/api/storage-groups").get_json()["shelves"]
check("shelves: conflicting chemicals are on different shelves", len(sh) >= 2 and sum(len(x["chemicals"]) for x in sh) == 12)

print("\n8. Manager tools, My chemicals, accounts, logs, hardening")
anon = A.app.test_client()
check("/my redirects when logged out", anon.get("/my").status_code == 302)
check("/api/my refuses when logged out", anon.get("/api/my").status_code == 401)
check("student sees /my page", s4.get("/my").status_code == 200)
r = s4.get("/api/my").get_json()
check("student's own list: holds ethanol, awaits hazardous request", [x["barcode_id"] for x in r["holding"]] == ["SOLV001"]
      and [x["barcode_id"] for x in r["pending"]] == ["BASE001"], str(r["holding"])[:120])
check("student is sent away from /manage", s4.get("/manage").status_code == 302 and "/scan" in s4.get("/manage").headers["Location"])
for label, call in (("holds", lambda: s4.get("/api/holds")), ("users", lambda: s4.get("/api/users")),
                    ("logs", lambda: s4.get("/api/logs/audit")),
                    ("restock", lambda: s4.post("/api/manage/restock", json={"barcode": "SALT001", "amount": 5})),
                    ("add chemical", lambda: s4.post("/api/manage/chemical", json={})),
                    ("unlock", lambda: s4.post("/api/users/unlock", json={"user_id": "S005"}))):
    check(f"student cannot use manager route: {label}", call().status_code == 403)

check("manager opens /manage", c.get("/manage").status_code == 200)
r = c.post("/api/manage/restock", json={"barcode": "SALT002", "amount": 200}).get_json()
check("restock above 20% closes the low-stock alert", r["ok"] and r["chemical"]["current_weight"] == 295 and r["chemical"]["alerts_closed"] == 1, str(r))
check("restock beyond capacity is refused", c.post("/api/manage/restock", json={"barcode": "ACID002", "amount": 99999}).status_code == 400)
check("restock of unknown barcode is 404", c.post("/api/manage/restock", json={"barcode": "NOPE", "amount": 1}).status_code == 404)
new_chem = {"barcode": "zinc001", "name": "Zinc Chloride", "hazard": "DANGEROUS", "unit": "g", "weight": 20, "max_capacity": 500, "location": "Shelf F1"}
r = c.post("/api/manage/chemical", json=new_chem).get_json()
check("manager adds a chemical (low, so an alert too)", r["ok"] and r["chemical"]["barcode_id"] == "ZINC001" and r["chemical"]["alert_created"] is True, str(r))
check("duplicate barcode is refused", c.post("/api/manage/chemical", json=new_chem).status_code == 409)
check("bad hazard is refused", c.post("/api/manage/chemical", json={**new_chem, "barcode": "ZINC002", "hazard": "TOXIC"}).status_code == 400)
check("new chemical is searchable at once (trie)", [x["name"] for x in s4.get("/api/search?prefix=zin").get_json()["results"]] == ["Zinc Chloride"])
check("new chemical is in the sorted catalog (AVL)", s4.get("/api/catalog?sort=name").get_json()["chemicals"][-1]["barcode_id"] == "ZINC001")
check("new chemical shows in the alert list (heap)", "ZINC001" in [x["barcode_id"] for x in c.get("/api/alerts").get_json()["critical"]])
holds = c.get("/api/holds").get_json()["holds"]
check("who-holds-what lists open borrows", {(h["user_id"], h["barcode_id"]) for h in holds} >= {("S004", "SOLV001"), ("M001", "ACID003")}, str(len(holds)))
users = {u["user_id"]: u for u in c.get("/api/users").get_json()["users"]}
check("accounts list shows S005 locked", users["S005"]["locked"] is True)
s5 = A.app.test_client()
s5_login = {"mode": "ATTENDEE", "entry_number": "S005", "email": "s5@lab.com", "password": "Locked@123"}
check("locked student cannot log in", s5.post("/api/login", json=s5_login).status_code == 403)
check("manager unlocks S005", c.post("/api/users/unlock", json={"user_id": "S005"}).get_json().get("ok") is True)
check("unlocked student can now log in", s5.post("/api/login", json=s5_login).get_json().get("ok") is True)
check("unlocking a healthy account is refused", c.post("/api/users/unlock", json={"user_id": "S001"}).status_code == 400)
rows = c.get("/api/logs/audit?limit=5").get_json()["rows"]
check("audit log shows the unlock", rows[0]["action_type"] == "UNLOCK_ACCOUNT", str(rows[0]))
check("audit log shows restock and add", {"RESTOCK", "ADD_CHEMICAL"} <= {x["action_type"] for x in c.get("/api/logs/audit?limit=50").get_json()["rows"]})
check("transaction and login logs load", all(c.get(f"/api/logs/{k}").status_code == 200 for k in ("transactions", "logins")))
check("unknown log type is refused", c.get("/api/logs/passwords").status_code == 400)
cookie = A.app.test_client().post("/api/login", json={"mode": "ATTENDEE", "entry_number": "S001", "email": "s1@lab.com", "password": "Student@123"}).headers.get("Set-Cookie", "")
check("login cookie is HttpOnly and SameSite=Lax", "HttpOnly" in cookie and "SameSite=Lax" in cookie, cookie[:120])

print(f"\nRESULT: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
