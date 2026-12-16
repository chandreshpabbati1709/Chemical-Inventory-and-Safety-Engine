"""Adds two things to templates/login.html WITHOUT changing any of your own code:
   1. After login, buttons 'Scan chemicals' and 'Catalog & tools' appear (bottom-right).
   2. If someone scanned a QR while logged out, they log in and land on that chemical's scan page.

Run once from your project folder:   py patch_login.py
Your original is saved as templates/login.html.bak (copy it back to undo)."""
import pathlib
import shutil
import sys

PATH = pathlib.Path("templates/login.html")
ANCHOR = '<script src="https://cdn.tailwindcss.com"></script>'
MARK = "QR-LINK-PATCH"

BLOCK = r'''<!-- QR-LINK-PATCH start -->
<script>
(function () {
  // Only plain internal pages are allowed as a "go here after login" target.
  var NEXT_OK = /^\/(scan(\?code=[A-Za-z0-9_-]{1,40})?|catalog)$/;
  var next = new URLSearchParams(location.search).get("next");
  if (next && !NEXT_OK.test(next)) next = null;

  function showNav(show) {
    function draw() {
      var el = document.getElementById("qr-nav");
      if (!el) {
        var link = "background:#9e1b20;color:#fff;padding:10px 16px;border-radius:999px;font:600 14px/1.2 system-ui,sans-serif;text-decoration:none;box-shadow:0 2px 8px rgba(0,0,0,.25);";
        el = document.createElement("div");
        el.id = "qr-nav";
        el.setAttribute("style", "position:fixed;right:16px;bottom:16px;z-index:99999;display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end;");
        el.innerHTML = '<a href="/scan" style="' + link + '">Scan chemicals</a><a href="/catalog" style="' + link + '">Catalog &amp; tools</a>';
        document.body.appendChild(el);
      }
      el.style.display = show ? "flex" : "none";
    }
    if (document.body) draw(); else document.addEventListener("DOMContentLoaded", draw);
  }

  var realFetch = window.fetch;
  window.fetch = function (input) {
    var url = typeof input === "string" ? input : (input && input.url) || "";
    return realFetch.apply(this, arguments).then(function (res) {
      try {
        if (url.indexOf("/api/logout") !== -1) {
          showNav(false);
        } else if (url.indexOf("/api/login") !== -1 || url.indexOf("/api/me") !== -1) {
          res.clone().json().then(function (d) {
            if (d && d.ok) { if (next) location.replace(next); else showNav(true); }
            else if (url.indexOf("/api/me") !== -1) showNav(false);
          }).catch(function () {});
        }
      } catch (e) {}
      return res;
    });
  };
})();
</script>
<!-- QR-LINK-PATCH end -->'''

if not PATH.exists():
    sys.exit("Cannot find templates/login.html. Run this from your project folder.")
with open(PATH, "r", encoding="utf-8", newline="") as f:      # newline="" keeps your original line endings
    text = f.read()
if MARK in text:
    sys.exit("login.html is already patched. Nothing to do.")
if text.count(ANCHOR) != 1:
    sys.exit("Could not find the Tailwind <script> line in login.html, so nothing was changed.\n"
             "Tell your helper; the patch can be pasted by hand instead.")
nl = "\r\n" if "\r\n" in text else "\n"
shutil.copy(PATH, PATH.with_name("login.html.bak"))
with open(PATH, "w", encoding="utf-8", newline="") as f:
    f.write(text.replace(ANCHOR, ANCHOR + nl + BLOCK.replace("\n", nl)))
print("login.html patched. Backup saved as templates/login.html.bak")
