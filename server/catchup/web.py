"""The web API the add-on talks to, and the add-on itself as a zip Kodi can install."""
import io
import json
import os
import re
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler

from .text import DAY

ADDON = "script.catchup.guide"
ROOT = os.environ.get("ADDON_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "addon")


def addon_version():
    with open(os.path.join(ROOT, ADDON, "addon.xml"), encoding="utf-8") as f:
        return re.search(r'<addon [^>]*version="([\d.]+)"', f.read())[1]


def entry(name, mode):
    """A fixed date keeps the zip identical every time, as Kodi fetches it in several pieces."""
    i = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
    i.external_attr = mode << 16
    return i


def byte_range(header, size):
    """(first, last) for a Range header, None to send everything, or False if it can't be met."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not m or not (m[1] or m[2]):
        return None
    if m[1]:
        a, b = int(m[1]), min(int(m[2]) if m[2] else size - 1, size - 1)
    else:
        a, b = max(0, size - int(m[2])), size - 1
    return (a, b) if a <= b else False


def fill_in(xml, host, config):
    """Put this server's address and start-up choices into the add-on's default settings."""
    if re.fullmatch(r"[\w.\-]+(:\d+)?", host or ""):
        xml = xml.replace("192.168.1.10:9985", host)
    for name, on in (("autostart", config.open_on_start), ("closekodi", config.close_kodi)):
        xml = re.sub(r'(<setting id="%s".*?<default>)\w+' % name, r"\g<1>" + str(on).lower(), xml, flags=re.S)
    return xml


def addon_zip(host, config):
    """The Kodi add-on, ready to use with this server."""
    root, buf = os.path.join(ROOT, ADDON), io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d, dirs, files in sorted(os.walk(root)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            z.writestr(entry(os.path.relpath(d, ROOT) + "/", 0o40755), b"")
            for f in sorted(files):
                if f.startswith("."):       # leftovers from macOS
                    continue
                full = os.path.join(d, f)
                with open(full, "rb") as src:
                    body = src.read()
                if f == "settings.xml":
                    body = fill_in(body.decode(), host, config).encode()
                z.writestr(entry(os.path.relpath(full, ROOT), 0o100644), body, zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def handler(guide):
    version = addon_version()
    zip_name = "%s-%s.zip" % (ADDON, version)

    class H(BaseHTTPRequestHandler):
        def send(self, obj, code=200, kind="application/json"):
            body = obj if isinstance(obj, bytes) else json.dumps(obj, separators=(",", ":")).encode()
            part, size = None, len(body)
            if kind == "application/zip":   # Kodi can crash if it can't ask for part of a zip
                part = byte_range(self.headers.get("Range"), size)
                if part:
                    code, body = 206, body[part[0]:part[1] + 1]
                elif part is False:
                    code, body = 416, b""
            self.send_response(code)
            if kind == "application/zip":
                self.send_header("Accept-Ranges", "bytes")
                if part:
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (part[0], part[1], size))
                elif part is False:
                    self.send_header("Content-Range", "bytes */%d" % size)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def route(self, post):
            u = urllib.parse.urlparse(self.path)
            q = dict(urllib.parse.parse_qsl(u.query))
            try:
                if u.path == "/api/guide" and not post:
                    now = int(time.time())
                    a, b = int(q.get("start", now - 7200)), int(q.get("end", now + 14400))
                    grid = guide.grid(a, min(b, a + 2 * DAY))
                    grid["features"]["version"] = version
                    return self.send(grid)
                if u.path == "/api/resolve" and not post:
                    return self.send(guide.resolve_watch(int(q["watch"])) if "watch" in q else guide.resolve(int(q["id"])))
                if u.path == "/api/search" and not post:
                    return self.send(guide.search(q.get("words", "")))
                if u.path == "/api/pictures" and not post:
                    return self.send(guide.pictures(q["titles"].split("\n")))
                if u.path == "/api/timers" and not post:
                    return self.send(guide.timers())
                if u.path == "/api/space" and not post:
                    return self.send(guide.space())
                if u.path == "/api/timers/cancel" and post:
                    return self.send(guide.cancel_timer(q["uuid"], q.get("series") == "1"))
                if u.path == "/api/timers/once" and post:
                    return self.send(guide.series_once(q["uuid"]))
                if u.path == "/api/watchlist/told" and post:
                    return self.send(guide.told(int(q["id"])))
                if u.path == "/api/watchlist" and not post:
                    return self.send(guide.watchlist())
                if u.path == "/api/watchlist/add" and post:
                    return self.send(guide.add_to_watchlist(int(q["id"])))
                if u.path == "/api/watchlist/remove" and post:
                    return self.send(guide.remove_from_watchlist(int(q["id"])))
                if u.path == "/api/record" and post:
                    return self.send(guide.record(int(q["id"]), q.get("series") == "1", q.get("anyway") == "1"))
                if u.path == "/api/cancel" and post:
                    return self.send(guide.cancel(int(q["id"]), q.get("series") == "1"))
                if u.path in ("/addon", "/addon/") and not post:    # Kodi can browse this as a source
                    return self.send(('<html><body><a href="%s">%s</a></body></html>' 
                                      % (zip_name, zip_name)).encode(), kind="text/html")
                if u.path == "/addon/" + zip_name and not post:
                    return self.send(addon_zip(self.headers.get("Host"), guide.config), kind="application/zip")
                if u.path in ("/", "/api/status") and not post:
                    n = guide.store.q("SELECT COUNT(*) programmes, MIN(start) oldest, MAX(stop) newest FROM events")[0]
                    return self.send({"version": version, "settings": guide.config.summary(), "sources": guide.status, **n})
                self.send({"error": "not found"}, 404)
            except (KeyError, ValueError):
                self.send({"error": "bad request"}, 400)

        def do_GET(self):
            self.route(False)

        do_HEAD = do_GET

        def do_POST(self):
            self.route(True)

        def log_message(self, *a):
            pass
    return H
