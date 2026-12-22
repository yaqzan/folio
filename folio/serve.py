"""The server: web/, cover images and a small JSON API over the SQLite database, on 127.0.0.1.

Access (owner, 2026-12-05; see .claude/docs/access.md): every device gets a random id in a
long-lived cookie. On its first visit it picks who it is from the people list; that name is then
locked to that device for good (`store.claim`). Anyone can look at any board; only the device a
name is locked to can save that person's board. Nothing else (no header, no address) grants a save.

Every board load, claim and save attempt is logged to `visit` with the device id, who it is, whose
board, the visitor's IP / country (Cloudflare's headers, log only) and browser.
"""

from __future__ import annotations

import json
import mimetypes
import queue
import re
import threading
import urllib.error
import uuid
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import COVER_DIR, HOST, PORT, WEB_DIR, __version__, covers, store

COVER_RE = re.compile(r"^/cover/(\d+)$")
BOOK_RE = re.compile(r"^/api/book/(\d+)$")
DEVICE_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
COOKIE = "folio_device"
COOKIE_MAX_AGE = 10 * 365 * 24 * 3600
MAX_BODY = 1_000_000


def static_file(rel: str) -> Path | None:
    """The file under web/ that `rel` names, or None. Checked by its text before the disk is
    touched: on Windows a `C:` or `\\\\host\\share` path replaces WEB_DIR in the join, and resolving a
    share makes the box offer its password hash to that host (security review 2026-12-22)."""
    parts = rel.split("/")
    if any(p in ("", ".", "..") or "\\" in p or ":" in p or "\x00" in p for p in parts):
        return None
    f = (WEB_DIR / rel).resolve()
    return f if WEB_DIR.resolve() in f.parents and f.is_file() else None


class Server(ThreadingHTTPServer):
    # A page load asks for ~120 covers at once; the default backlog of 5 refused connections.
    request_queue_size = 128


class Handler(BaseHTTPRequestHandler):
    server_version = f"Folio/{__version__}"

    def log_message(self, fmt, *args):  # quiet: saves print a line, visits go to the database
        pass

    # -- device ---------------------------------------------------------------------------------
    def _device(self) -> str:
        """This browser's id: the HttpOnly cookie, else (first visit) a new one, set on the response.
        The cookie is the only thing that carries it."""
        if hasattr(self, "_dev"):
            return self._dev
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie") or "")
        except Exception:
            pass
        dev = jar[COOKIE].value if COOKIE in jar else ""
        self._set_cookie = not DEVICE_RE.match(dev)
        if self._set_cookie:
            dev = str(uuid.uuid4())
        self._dev = dev
        return dev

    def _https(self) -> bool:
        return (self.headers.get("X-Forwarded-Proto") == "https") or ('"https"' in (self.headers.get("Cf-Visitor") or ""))

    # -- helpers -------------------------------------------------------------------------------
    def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        if getattr(self, "_set_cookie", False):
            self.send_header("Set-Cookie", f"{COOKIE}={self._dev}; Max-Age={COOKIE_MAX_AGE}; Path=/; HttpOnly; "
                                           f"SameSite=Lax" + ("; Secure" if self._https() else ""))
            self._set_cookie = False
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            raise ValueError("bad length")
        body = json.loads(self.rfile.read(n))
        if not isinstance(body, dict):
            raise ValueError("not an object")
        return body

    def _who(self) -> dict:
        """For the visit log only. Through the tunnel the socket is loopback, so the visitor's own
        address is the one Cloudflare passes along."""
        peer = self.client_address[0]
        ip = (self.headers.get("CF-Connecting-IP") or peer) if peer == "127.0.0.1" else peer
        return {"device": self._device(), "ip": ip[:64], "country": (self.headers.get("CF-IPCountry") or "")[:8],
                "ua": self.headers.get("User-Agent") or ""}

    def _log(self, c, status: int, board: str = "", rev: int | None = None, note: str = "") -> None:
        try:
            store.log_visit(c, method=self.command, status=status, rev=rev, note=note, board=board,
                            who=store.person_for(c, self._device()) or "", **self._who())
        except Exception as e:  # the log must never break the page
            print(f"{store.now()} visit log failed: {e}", flush=True)

    def _person_arg(self, c) -> str | None:
        """?person=Name if it is a real person, else this device's own name, else the first person."""
        q = parse_qs(urlsplit(self.path).query).get("person", [""])[0]
        names = [p["name"] for p in store.people(c)]
        if q in names:
            return q
        me = store.person_for(c, self._device())
        return me or (names[0] if names else None)

    # -- reads ---------------------------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/health":
            with closing(store.connect()) as c:
                n = c.execute("SELECT COUNT(*) FROM book").fetchone()[0]
                return self._json(200, {"ok": True, "version": __version__, "books": n,
                                        "people": len(store.people(c))})
        if path == "/api/me":
            with closing(store.connect()) as c:
                return self._json(200, {"me": store.person_for(c, self._device()), "people": store.people(c)})
        if path == "/api/search":
            with closing(store.connect()) as c:
                if not store.person_for(c, self._device()):
                    return self._json(403, {"error": "pick your name first"})
            q = parse_qs(urlsplit(self.path).query).get("q", [""])[0].strip()
            if len(q) < 2:
                return self._json(200, {"results": []})
            try:
                results = covers.suggest(q)
            except (urllib.error.URLError, TimeoutError, ValueError, OSError, covers.Throttled):
                return self._json(502, {"error": "book search is not answering, try again"})
            with closing(store.connect()) as c:
                me = store.person_for(c, self._device())
                for r in results:  # mark the ones already on this person's list
                    r["mine"] = bool(me and c.execute(
                        "SELECT 1 FROM book b JOIN rank k ON k.book_id=b.id AND k.person=? WHERE b.match_key=?",
                        (me, store.match_key(r["title"], r["author"]))).fetchone())
            return self._json(200, {"results": results})
        if path == "/api/compare":
            with closing(store.connect()) as c:
                out = store.compare(c)
                out["me"] = store.person_for(c, self._device())
            return self._json(200, out)
        if path == "/api/board":
            with closing(store.connect()) as c:
                person = self._person_arg(c)
                if not person:
                    return self._json(404, {"error": "no people yet"})
                b = store.board(c, person)
                me = store.person_for(c, self._device())
                if self.command == "GET":
                    self._log(c, 200, person, b["rev"])
            b["me"], b["editable"] = me, me == person
            return self._json(200, b)
        m = COVER_RE.match(path)
        if m:
            return self._cover(int(m.group(1)))
        m = BOOK_RE.match(path)
        if m:  # one book's cover URL, for a page waiting on a just-added book's cover
            with closing(store.connect()) as c:
                row = c.execute("SELECT id, cover_file FROM book WHERE id=?", (int(m.group(1)),)).fetchone()
            if not row:
                return self._json(404, {"error": "no such book"})
            return self._json(200, {"id": row["id"], "cover": store.cover_url(row["id"], row["cover_file"])})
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
        f = static_file(rel)
        if f is None:
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        if rel == "index.html":
            self._device()  # hand out the device cookie with the page itself
        self._send(200, f.read_bytes(), ctype, "no-cache")

    # -- writes --------------------------------------------------------------------------------
    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/books":
            return self._add_book()
        if path != "/api/claim":
            return self._json(405, {"error": "method not allowed"})
        with closing(store.connect()) as c:
            try:
                name = str(self._body().get("name", ""))
            except (ValueError, TypeError):
                self._log(c, 400, note="claim: bad body")
                return self._json(400, {"error": "expected {name}"})
            try:
                store.claim(c, self._device(), name)
            except store.ClaimError as e:
                self._log(c, 409, name, note=f"claim refused: {e}")
                return self._json(409, {"error": str(e), "people": store.people(c)})
            self._log(c, 200, name, note=f"claimed {name}")
        print(f"{store.now()} {name} claimed by device {self._device()}", flush=True)
        return self._json(200, {"me": name})

    def _add_book(self):
        """Add a book to the caller's own list (their tray), from the search. Only a device with a
        name can add, and only to that name's list. The cover is fetched in the background."""
        with closing(store.connect()) as c:
            me = store.person_for(c, self._device())
            if not me:
                self._log(c, 403, note="add book: no name")
                return self._json(403, {"error": "pick your name first"})
            try:
                body = self._body()
                title, author = str(body.get("title", "")).strip(), str(body.get("author", "")).strip()
            except (ValueError, TypeError):
                return self._json(400, {"error": "expected {title, author}"})
            if not title or len(title) > 200 or len(author) > 120:
                return self._json(400, {"error": "expected {title, author}"})
            added, held = store.add_books(c, me, [(title, author)])
            c.commit()
            book_id = c.execute("SELECT id FROM book WHERE match_key=?", (store.match_key(title, author),)).fetchone()[0]
            self._log(c, 200, me, store.rev(c, me), f"added {title}" + (f" / {author}" if author else "") +
                      ("" if added else " (already theirs)"))
        if added:
            _COVER_QUEUE.put(book_id)
            print(f"{store.now()} {me} added {title} / {author}", flush=True)
        return self._json(200, {"added": bool(added), "id": book_id})

    def do_PUT(self):
        if urlsplit(self.path).path != "/api/board":
            return self._json(404, {"error": "not found"})
        with closing(store.connect()) as c:
            person = self._person_arg(c)
            if not person or store.person_for(c, self._device()) != person:
                self._log(c, 403, person or "")
                return self._json(403, {"error": "not your board"})
            try:
                body = self._body()
                base, lay = int(body["rev"]), body["layout"]
            except (ValueError, KeyError, TypeError):
                self._log(c, 400, person, note="bad body")
                return self._json(400, {"error": "expected {rev, layout}"})
            before = store.layout(c, person)
            try:
                new_rev = store.save_layout(c, person, base, lay)
            except store.Conflict:
                self._log(c, 409, person, store.rev(c, person))
                return self._json(409, {"error": "board changed elsewhere", "rev": store.rev(c, person)})
            except store.Invalid as e:
                self._log(c, 400, person, note=str(e))
                return self._json(400, {"error": str(e)})
            self._log(c, 200, person, new_rev, store.describe_change(c, before, store.layout(c, person)))
        print(f"{store.now()} {person} saved rev {new_rev}", flush=True)
        return self._json(200, {"rev": new_rev})

    def do_DELETE(self):
        self._json(405, {"error": "method not allowed"})

    do_PATCH = do_DELETE


# New books' covers are fetched one at a time by a single worker, so quick adds never fire
# parallel calls at Apple (its budget is shared with the search suggestions).
_COVER_QUEUE: "queue.Queue[int]" = queue.Queue()


def _cover_worker() -> None:
    while True:
        _fetch_cover(_COVER_QUEUE.get())


def _fetch_cover(book_id: int) -> None:
    try:
        with closing(store.connect()) as c:
            row = c.execute("SELECT * FROM book WHERE id=? AND cover_file IS NULL", (book_id,)).fetchone()
            if row:
                covers.fetch_one(c, row)
    except Exception as e:  # a missing cover is a title tile, never a crash
        print(f"{store.now()} cover for book {book_id} failed: {e}", flush=True)


def serve() -> None:
    store.ensure_state()
    store.connect().close()  # create the schema before the first request
    threading.Thread(target=_cover_worker, daemon=True).start()
    print(f"Folio on http://{HOST}:{PORT}", flush=True)
    Server((HOST, PORT), Handler).serve_forever()
