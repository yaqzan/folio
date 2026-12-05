"""The server: web/, cover images and a small JSON API over the SQLite database, on 127.0.0.1.

Open by the owner's choice (2026-12-05): anyone with the link can move books. Nothing can be lost:
`store.save_layout` only accepts a complete layout made against the current revision, and the last
500 layouts are kept in `snapshot` (see .claude/docs/access.md for how to roll one back).
"""

from __future__ import annotations

import json
import mimetypes
import re
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import COVER_DIR, HOST, PORT, WEB_DIR, __version__, store

COVER_RE = re.compile(r"^/cover/(\d+)$")
MAX_BODY = 1_000_000


class Handler(BaseHTTPRequestHandler):
    server_version = f"Folio/{__version__}"

    def log_message(self, fmt, *args):  # quiet: one line per write, nothing per read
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

    # -- reads ---------------------------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/health":
            with closing(store.connect()) as c:
                n = c.execute("SELECT COUNT(*) FROM book").fetchone()[0]
                return self._json(200, {"ok": True, "version": __version__, "books": n,
                                        "rev": store.rev(c)})
        if path == "/api/board":
            with closing(store.connect()) as c:
                return self._json(200, store.board(c))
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
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                raise ValueError("bad length")
            body = json.loads(self.rfile.read(n))
            base, lay = int(body["rev"]), body["layout"]
        except (ValueError, KeyError, TypeError):
            return self._json(400, {"error": "expected {rev, layout}"})
        with closing(store.connect()) as c:
            try:
                new_rev = store.save_layout(c, base, lay)
            except store.Conflict:
                return self._json(409, {"error": "board changed elsewhere", "rev": store.rev(c)})
            except store.Invalid as e:
                return self._json(400, {"error": str(e)})
        print(f"{store.now()} saved rev {new_rev} from {self.client_address[0]}", flush=True)
        return self._json(200, {"rev": new_rev})

    def do_POST(self):
        self._json(405, {"error": "method not allowed"})

    do_DELETE = do_PATCH = do_POST


def serve() -> None:
    store.ensure_state()
    store.connect().close()  # create the schema before the first request
    print(f"Folio on http://{HOST}:{PORT}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
