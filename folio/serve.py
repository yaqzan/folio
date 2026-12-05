"""The server: web/, cover images and a small JSON API over the SQLite database.

Access (owner, 2026-12-05; see .claude/docs/access.md): anyone can read; a save needs a tailnet
peer, judged on the TCP socket address only, never a header. The public tunnel lands on loopback,
so it is always read only. Binds loopback plus this machine's Tailscale IPv4, never 0.0.0.0.

Every board load and every save attempt is logged to the `visit` table with the browser's own
device id, the visitor's IP, country and browser. The IP and country headers Cloudflare adds are
used for that log only, never to decide access.
"""

from __future__ import annotations

import ipaddress
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import COVER_DIR, HOST, PORT, WEB_DIR, __version__, store

TAILNET = ipaddress.ip_network("100.64.0.0/10")
COVER_RE = re.compile(r"^/cover/(\d+)$")
DEVICE_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
MAX_BODY = 1_000_000
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TAILSCALE = shutil.which("tailscale") or ("C:/Program Files/Tailscale/tailscale.exe" if sys.platform == "win32" else "tailscale")


def authorised(remote_addr: str) -> bool:
    try:
        return ipaddress.ip_address(remote_addr) in TAILNET
    except ValueError:
        return False


def _tailscale(*args: str) -> str:
    try:
        return subprocess.run([TAILSCALE, *args], capture_output=True, text=True, timeout=10,
                              creationflags=NO_WINDOW).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def tailscale_ip() -> str:
    ip = os.environ.get("FOLIO_TAILSCALE_IP", "").strip()
    if ip:
        return ip
    lines = _tailscale("ip", "-4").strip().splitlines()
    return lines[0].strip() if lines else ""


def tailnet_url(ip: str) -> str:
    try:
        host = (json.loads(_tailscale("status", "--json") or "{}").get("Self", {}).get("DNSName") or "").rstrip(".")
    except ValueError:
        host = ""
    return f"http://{host or ip}:{PORT}"


class Server(ThreadingHTTPServer):
    # A page load asks for ~120 covers at once; the default backlog of 5 refused connections.
    request_queue_size = 128


class Handler(BaseHTTPRequestHandler):
    server_version = f"Folio/{__version__}"

    def log_message(self, fmt, *args):  # quiet: saves print a line, visits go to the database
        pass

    # -- helpers -------------------------------------------------------------------------------
    def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

    def _authed(self) -> bool:
        return authorised(self.client_address[0])

    def _who(self) -> dict:
        """For the visit log only. Through the tunnel the socket is loopback, so the visitor's own
        address is the one Cloudflare passes along."""
        peer = self.client_address[0]
        ip = (self.headers.get("CF-Connecting-IP") or peer) if peer == "127.0.0.1" else peer
        device = self.headers.get("X-Folio-Device") or ""
        return {"device": device if DEVICE_RE.match(device) else "", "ip": ip[:64],
                "country": (self.headers.get("CF-IPCountry") or "")[:8],
                "ua": self.headers.get("User-Agent") or ""}

    def _log(self, c, status: int, note: str = "") -> None:
        try:
            store.log_visit(c, method=self.command, status=status, rev=store.rev(c), note=note, **self._who())
        except Exception as e:  # the log must never break the page
            print(f"{store.now()} visit log failed: {e}", flush=True)

    # -- reads ---------------------------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/health":
            with closing(store.connect()) as c:
                n = c.execute("SELECT COUNT(*) FROM book").fetchone()[0]
                return self._json(200, {"ok": True, "version": __version__, "books": n,
                                        "rev": store.rev(c), "authed": self._authed()})
        if path == "/api/board":
            with closing(store.connect()) as c:
                b = store.board(c)
                if self.command == "GET":
                    self._log(c, 200)
            b["authed"] = self._authed()
            return self._json(200, b)
        m = COVER_RE.match(path)
        if m:
            return self._cover(int(m.group(1)))
        if path.startswith("/api/"):
            return self._json(404, {"error": "not found"})
        return self._static(path)

    def _cover(self, book_id: int):
        with closing(store.connect()) as c:
            row = c.execute("SELECT cover_file FROM book WHERE id=?", (book_id,)).fetchone()
        f = COVER_DIR / row["cover_file"] if row and row["cover_file"] else None
        if not f or not f.is_file():
            return self._send(404, b"", "text/plain")
        # The URL carries the file's hash (?v=), so it can be cached for good.
        self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "image/jpeg",
                   "public, max-age=31536000, immutable")

    def _static(self, path: str):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        f = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in f.parents or not f.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._send(200, f.read_bytes(), ctype, "no-cache")

    # -- writes --------------------------------------------------------------------------------
    def do_PUT(self):
        if urlsplit(self.path).path != "/api/board":
            return self._json(404, {"error": "not found"})
        with closing(store.connect()) as c:
            if not self._authed():
                self._log(c, 403)
                return self._json(403, {"error": "read only"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_BODY:
                    raise ValueError("bad length")
                body = json.loads(self.rfile.read(n))
                base, lay = int(body["rev"]), body["layout"]
            except (ValueError, KeyError, TypeError):
                self._log(c, 400, "bad body")
                return self._json(400, {"error": "expected {rev, layout}"})
            who = self._who()
            before = store.layout(c)
            try:
                new_rev = store.save_layout(c, base, lay)
            except store.Conflict:
                self._log(c, 409)
                return self._json(409, {"error": "board changed elsewhere", "rev": store.rev(c)})
            except store.Invalid as e:
                self._log(c, 400, str(e))
                return self._json(400, {"error": str(e)})
            self._log(c, 200, store.describe_change(c, before, store.layout(c)))
        print(f"{store.now()} saved rev {new_rev} from {who['ip']} device {who['device'] or '-'}", flush=True)
        return self._json(200, {"rev": new_rev})

    def do_POST(self):
        self._json(405, {"error": "method not allowed"})

    do_DELETE = do_PATCH = do_POST


def serve() -> None:
    store.ensure_state()
    store.connect().close()  # create the schema before the first request
    hosts = [HOST]
    ts = tailscale_ip()
    if ts and ts != HOST:
        hosts.append(ts)
    servers = []
    for h in hosts:
        try:
            servers.append(Server((h, PORT), Handler))
            print(f"Folio on http://{h}:{PORT}" + ("   <- changes are made here" if h == ts else "   (read only)"), flush=True)
        except OSError as e:
            print(f"  could not bind {h}:{PORT}: {e}", flush=True)
    if not servers:
        raise SystemExit("no address could be bound")
    if ts and len(servers) > 1:
        print(f"  tailnet: {tailnet_url(ts)}", flush=True)
    else:
        print("  Tailscale not detected: the site is read only for everyone.", flush=True)
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    servers[0].serve_forever()
