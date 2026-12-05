"""The SQLite database: books, tiers, where each book sits, and a snapshot of every saved layout.

The board is saved whole (the page sends the full layout after every move). `save_layout` is the
only writer of placements and refuses anything that is not exactly the current set of books, or that
was made against an older revision, so a stale tab or a bad payload can never drop or duplicate a book.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime
from pathlib import Path

from . import DB_PATH, STATE_DIR

POOL = "pool"  # the unranked tray; not a row in `tier`
SNAPSHOTS_KEPT = 5000

DEFAULT_TIERS = [
    ("S", "S", "#ff7f7f"),
    ("A", "A", "#ffbf7f"),
    ("B", "B", "#ffdf7f"),
    ("C", "C", "#bfff7f"),
    ("D", "D", "#7fbfff"),
]
RETIRED_TIERS = ("F",)  # dropped 2026-12-05 by the owner; any books in it go back to the tray

SCHEMA = """
CREATE TABLE IF NOT EXISTS book (
    id            INTEGER PRIMARY KEY,
    title         TEXT NOT NULL,
    author        TEXT NOT NULL DEFAULT '',
    match_key     TEXT NOT NULL UNIQUE,
    cover_file    TEXT,
    cover_source  TEXT,           -- openlibrary | google | manual
    cover_ref     TEXT,           -- the source's id or URL, for the record
    cover_checked TEXT,           -- last lookup attempt (ISO); NULL = never looked up
    added_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tier (
    id    TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    color TEXT NOT NULL,
    sort  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS placement (
    book_id INTEGER PRIMARY KEY REFERENCES book(id) ON DELETE CASCADE,
    tier_id TEXT,                 -- NULL = unranked (the pool)
    pos     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshot (
    id       INTEGER PRIMARY KEY,
    saved_at TEXT NOT NULL,
    rev      INTEGER NOT NULL,
    layout   TEXT NOT NULL
);
-- Every board load and every save attempt, with who made it. Kept for good (no pruning).
CREATE TABLE IF NOT EXISTS visit (
    id      INTEGER PRIMARY KEY,
    at      TEXT NOT NULL,
    device  TEXT NOT NULL,        -- the browser's own random id (localStorage), '' if none sent
    ip      TEXT NOT NULL,
    country TEXT NOT NULL DEFAULT '',
    ua      TEXT NOT NULL DEFAULT '',
    method  TEXT NOT NULL,        -- GET = opened the board, PUT = tried to save
    status  INTEGER NOT NULL,     -- 200 saved / 403 read only / 409 stale / 400 bad
    rev     INTEGER,              -- board revision after the request
    note    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS visit_device ON visit(device);
"""


class Conflict(Exception):
    """The layout was made against an older board (another tab or device saved first)."""


class Invalid(Exception):
    """The layout does not hold exactly the current books, once each, in known tiers."""


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    if not conn.execute("SELECT 1 FROM tier LIMIT 1").fetchone():
        conn.executemany("INSERT INTO tier(id, label, color, sort) VALUES (?,?,?,?)",
                         [(i, label, color, n) for n, (i, label, color) in enumerate(DEFAULT_TIERS)])
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('rev', '0')")
    _retire_tiers(conn)
    conn.commit()
    return conn


def _retire_tiers(conn) -> None:
    gone = [r[0] for r in conn.execute(
        f"SELECT id FROM tier WHERE id IN ({','.join('?' * len(RETIRED_TIERS))})", RETIRED_TIERS)]
    if not gone:
        return
    pos = conn.execute("SELECT COALESCE(MAX(pos), -1) FROM placement WHERE tier_id IS NULL").fetchone()[0]
    for tier_id in gone:
        for (book_id,) in conn.execute("SELECT book_id FROM placement WHERE tier_id=? ORDER BY pos", (tier_id,)).fetchall():
            pos += 1
            conn.execute("UPDATE placement SET tier_id=NULL, pos=? WHERE book_id=?", (pos, book_id))
        conn.execute("DELETE FROM tier WHERE id=?", (tier_id,))
    _bump(conn)


def match_key(title: str, author: str) -> str:
    """Case, accent and punctuation blind, so a re-imported list matches the books already held."""
    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
        s = re.sub(r"^(the|a|an)\s+", "", s.strip())
        return re.sub(r"[^a-z0-9]+", " ", s).strip()
    return f"{norm(title)}|{norm(author)}"


def rev(conn) -> int:
    return int(conn.execute("SELECT value FROM meta WHERE key='rev'").fetchone()[0])


def _bump(conn) -> int:
    new = rev(conn) + 1
    conn.execute("UPDATE meta SET value=? WHERE key='rev'", (str(new),))
    return new


def add_books(conn, books: list[tuple[str, str]]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Insert new books at the end of the pool. Returns (added, already_held). Never touches a
    placement that exists, so re-importing a list keeps every tier choice."""
    added, held = [], []
    pos = conn.execute("SELECT COALESCE(MAX(pos), -1) FROM placement WHERE tier_id IS NULL").fetchone()[0]
    for title, author in books:
        key = match_key(title, author)
        if conn.execute("SELECT 1 FROM book WHERE match_key=?", (key,)).fetchone():
            held.append((title, author))
            continue
        cur = conn.execute("INSERT INTO book(title, author, match_key, added_at) VALUES (?,?,?,?)",
                           (title, author, key, now()))
        pos += 1
        conn.execute("INSERT INTO placement(book_id, tier_id, pos) VALUES (?,?,?)", (cur.lastrowid, None, pos))
        added.append((title, author))
    if added:
        _bump(conn)
    return added, held


def layout(conn) -> dict[str, list[int]]:
    """{tier_id: [book ids in order], ..., 'pool': [...]} with every tier present."""
    out: dict[str, list[int]] = {r["id"]: [] for r in conn.execute("SELECT id FROM tier ORDER BY sort")}
    out[POOL] = []
    for r in conn.execute("SELECT book_id, tier_id FROM placement ORDER BY pos, book_id"):
        out[r["tier_id"] or POOL].append(r["book_id"])
    return out


def board(conn) -> dict:
    books = {r["id"]: {"id": r["id"], "title": r["title"], "author": r["author"],
                       "cover": f"/cover/{r['id']}?v={r['cover_file'].rsplit('.', 1)[0][-8:]}" if r["cover_file"] else None}
             for r in conn.execute("SELECT * FROM book")}
    lay = layout(conn)
    tiers = [{"id": r["id"], "label": r["label"], "color": r["color"], "books": [books[b] for b in lay[r["id"]]]}
             for r in conn.execute("SELECT * FROM tier ORDER BY sort")]
    return {"rev": rev(conn), "tiers": tiers, "pool": [books[b] for b in lay[POOL]]}


def describe_change(conn, before: dict, after: dict) -> str:
    """'Kokoro -> S; Hunger A -> B' for two layouts ({tier: [ids]})."""
    titles = {r[0]: r[1] for r in conn.execute("SELECT id, title FROM book")}
    where_b = {i: k for k, v in before.items() for i in v}
    where_a = {i: k for k, v in after.items() for i in v}
    moved = [f"{titles.get(i, i)} {where_b.get(i, '?')}->{k}" for i, k in where_a.items() if where_b.get(i) != k]
    return "; ".join(moved) if moved else "reordered within a tier"


def log_visit(conn, *, device: str, ip: str, country: str, ua: str, method: str, status: int,
              rev: int | None, note: str = "") -> None:
    conn.execute("INSERT INTO visit(at, device, ip, country, ua, method, status, rev, note) VALUES (?,?,?,?,?,?,?,?,?)",
                 (now(), device, ip, country, ua[:300], method, status, rev, note))
    conn.commit()


def save_layout(conn, base_rev: int, new: dict) -> int:
    """Replace every placement with `new` ({tier_id|'pool': [book ids]}). Atomic; returns the new rev.

    Raises Conflict if `base_rev` is not the current revision, Invalid if the layout names an unknown
    tier, or does not contain every current book exactly once."""
    if not isinstance(new, dict):
        raise Invalid("layout must be an object")
    tier_ids = {r["id"] for r in conn.execute("SELECT id FROM tier")} | {POOL}
    unknown = set(new) - tier_ids
    if unknown:
        raise Invalid(f"unknown tiers: {sorted(unknown)}")
    seen: list[int] = []
    for ids in new.values():
        if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
            raise Invalid("each tier must be a list of book ids")
        seen += ids
    held = {r[0] for r in conn.execute("SELECT id FROM book")}
    if len(seen) != len(set(seen)) or set(seen) != held:
        raise Invalid("layout must hold every book exactly once")
    conn.execute("BEGIN IMMEDIATE")
    try:
        if rev(conn) != base_rev:
            raise Conflict()
        conn.execute("DELETE FROM placement")
        for tier_id, ids in new.items():
            conn.executemany("INSERT INTO placement(book_id, tier_id, pos) VALUES (?,?,?)",
                             [(b, None if tier_id == POOL else tier_id, n) for n, b in enumerate(ids)])
        new_rev = _bump(conn)
        conn.execute("INSERT INTO snapshot(saved_at, rev, layout) VALUES (?,?,?)",
                     (now(), new_rev, json.dumps(layout(conn))))
        conn.execute("DELETE FROM snapshot WHERE id <= (SELECT MAX(id) FROM snapshot) - ?", (SNAPSHOTS_KEPT,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return new_rev


def ensure_state() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
