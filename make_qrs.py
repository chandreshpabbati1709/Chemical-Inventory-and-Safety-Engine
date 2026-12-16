"""Make QR codes that OPEN THE WEBSITE when scanned with a phone camera.

Each QR holds a link such as  http://192.168.1.23:5000/scan?code=ACID001

Usage:
    py make_qrs.py                              (uses this computer's Wi-Fi address)
    py make_qrs.py http://192.168.1.23:5000     (or type the address yourself)
    py make_qrs.py https://lab.example.com      (once the site is hosted online)

Install first:   pip install "qrcode[pil]"
"""
import pathlib
import socket
import sqlite3
import sys

import qrcode
from PIL import Image, ImageDraw

DB_FILE = "test_inventory.db"


def lan_ip():
    """This computer's address on the local Wi-Fi/network (what a phone must type)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))          # nothing is sent; this just picks the right network card
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    base = (sys.argv[1] if len(sys.argv) > 1 else f"http://{lan_ip()}:5000").rstrip("/")
    if "127.0.0.1" in base or "localhost" in base:
        print("WARNING: 127.0.0.1 only works on THIS computer. A phone cannot open it.")
        print("         Connect to Wi-Fi, or pass your address:  py make_qrs.py http://192.168.x.x:5000\n")

    conn = sqlite3.connect(DB_FILE)
    rows = conn.execute("SELECT barcode_id, name FROM chemicals ORDER BY barcode_id").fetchall()
    conn.close()

    out = pathlib.Path("qr_codes")
    out.mkdir(exist_ok=True)
    link = lambda code: f"{base}/scan?code={code}"
    for code, _ in rows:
        qrcode.make(link(code)).save(out / f"{code}.png")

    cw, ch, cols, size = 260, 300, 4, 220
    sheet = Image.new("RGB", (cols * cw, -(-len(rows) // cols) * ch), "white")
    d = ImageDraw.Draw(sheet)
    for i, (code, name) in enumerate(rows):
        x, y = (i % cols) * cw, (i // cols) * ch
        sheet.paste(qrcode.make(link(code)).convert("RGB").resize((size, size)), (x + (cw - size) // 2, y + 10))
        d.text((x + 20, y + size + 20), f"{code}  {name[:26]}", fill="black")
    sheet.save(out / "all_labels.png")
    print(f"{len(rows)} QR codes saved in {out}/")
    print(f"Each one opens:  {link('ACID001')}   (example)")
    print("Open qr_codes/all_labels.png on a screen, or print it, and scan with your phone camera.")
