"""Start the website so PHONES on the same Wi-Fi/hotspot can open it.

    py run_lan.py            normal  (http://)
    py run_lan.py --https    secure  (https://, uses a self-made certificate)

(Use `py app.py` for normal work on this computer only.)
Windows may ask to allow Python through the firewall: choose 'Private networks' and Allow.

For --https install one extra package first:   py -m pip install cryptography
"""
import os
import sys

if "--https" in sys.argv:
    os.environ["LAB_HTTPS"] = "1"          # must be set BEFORE the app loads: marks the login cookie as https-only

from app import app
from make_qrs import lan_ip

if __name__ == "__main__":
    use_https = "--https" in sys.argv
    scheme = "https" if use_https else "http"
    if use_https:
        try:
            import cryptography  # noqa: F401  (Flask needs it to make the certificate)
        except ImportError:
            sys.exit('HTTPS needs one more package. Run:   py -m pip install cryptography')

    if not os.environ.get("LAB_SECRET_KEY"):
        print("\n  Note: LAB_SECRET_KEY is not set, so the secret key typed in app.py is used.")
        print('  Better (PowerShell):  $env:LAB_SECRET_KEY = "any-long-random-text"   then run this again.')
    ip = lan_ip()
    print(f"\n  On this computer :  {scheme}://127.0.0.1:5000")
    print(f"  On your phone    :  {scheme}://{ip}:5000   (phone must be on the same Wi-Fi/hotspot)")
    print(f"  Make QR codes with:  py make_qrs.py {scheme}://{ip}:5000")
    if use_https:
        print("\n  The certificate is self-made, so each browser shows a warning the first time.")
        print("  Chrome: tap 'Advanced' then 'Proceed to ... (unsafe)'. Your own site, so this is expected.")
    print()
    app.run(host="0.0.0.0", port=5000, debug=False,       # debug is OFF on purpose: unsafe on a shared network
            ssl_context="adhoc" if use_https else None)
