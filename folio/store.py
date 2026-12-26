"""The SQLite database: books, tiers, people, each person's board, and every saved layout.

Each person has their own board (`rank` rows), their own set of books to rank (the books they have
rank rows for; a book row is shared, so covers are fetched once) and their own revision. A board is saved whole (the page sends
the full layout after every move). `save_layout` is the only writer of a person's ranks and refuses
anything that is not exactly the current set of books, or that was made against an older revision,
so a stale tab or a bad payload can never drop or duplicate a book.

A person is claimed by one device, for good (`claim`); only `release` (CLI, dry run by default)
frees a name. The pre-people single board stays in `placement`, untouched, as the record it was.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime
from pathlib import Path

from . import DB_PATH, STATE_DIR

REMOVED_DIR = STATE_DIR / "removed"  # one file per removed person: all remove_person deletes
POOL = "pool"  # the unranked tray; not a row in `tier`
RESERVED_NAMES = {"compare"}  # page addresses (#compare); a person can't be called this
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
CREATE TABLE IF NOT EXISTS person (
    name       TEXT PRIMARY KEY,
    sort       INTEGER NOT NULL,
    device     TEXT UNIQUE,       -- the one device that is this person; NULL = nobody has picked it yet
    claimed_at TEXT,
    rev        INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS rank (
    person  TEXT NOT NULL REFERENCES person(name) ON DELETE CASCADE,
    book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
    tier_id TEXT,                 -- NULL = unranked (the pool)
    pos     INTEGER NOT NULL,
    PRIMARY KEY (person, book_id)
);
-- Every board load and every save attempt, with who made it. Kept for good (no pruning).
CREATE TABLE IF NOT EXISTS visit (
    id      INTEGER PRIMARY KEY,
    at      TEXT NOT NULL,
    device  TEXT NOT NULL,        -- the browser's id (cookie; localStorage before v8), '' if none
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


class ClaimError(Exception):
    """A name that doesn't exist, is already someone's, or a device that already has a name."""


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
    _add_columns(conn, "snapshot", {"person": "TEXT NOT NULL DEFAULT ''"})
    _add_columns(conn, "visit", {"who": "TEXT NOT NULL DEFAULT ''", "board": "TEXT NOT NULL DEFAULT ''"})
    _retire_tiers(conn)
    conn.commit()
    return conn


def _add_columns(conn, table: str, cols: dict[str, str]) -> None:
    have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    for name, decl in cols.items():
        if name not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _retire_tiers(conn) -> None:
    """Drop a retired tier; every person's books in it go to the end of their tray."""
    gone = [r[0] for r in conn.execute(
        f"SELECT id FROM tier WHERE id IN ({','.join('?' * len(RETIRED_TIERS))})", RETIRED_TIERS)]
    if not gone:
        return
    for (person,) in conn.execute("SELECT name FROM person").fetchall():
        pos = conn.execute("SELECT COALESCE(MAX(pos), -1) FROM rank WHERE person=? AND tier_id IS NULL",
                           (person,)).fetchone()[0]
        moved = conn.execute(f"SELECT book_id FROM rank WHERE person=? AND tier_id IN ({','.join('?' * len(gone))}) "
                             "ORDER BY pos", (person, *gone)).fetchall()
        for (book_id,) in moved:
            pos += 1
            conn.execute("UPDATE rank SET tier_id=NULL, pos=? WHERE person=? AND book_id=?", (pos, person, book_id))
        if moved:
            _bump(conn, person)
    conn.execute(f"DELETE FROM tier WHERE id IN ({','.join('?' * len(gone))})", gone)


def match_key(title: str, author: str) -> str:
    """Case, accent and punctuation blind, so a re-imported list matches the books already held."""
    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
        s = re.sub(r"^(the|a|an)\s+", "", s.strip())
        return re.sub(r"[^a-z0-9]+", " ", s).strip()
    return f"{norm(title)}|{norm(author)}"


def rev(conn, person: str) -> int:
    r = conn.execute("SELECT rev FROM person WHERE name=?", (person,)).fetchone()
    if not r:
        raise KeyError(person)
    return r[0]


def _bump(conn, person: str) -> int:
    conn.execute("UPDATE person SET rev = rev + 1 WHERE name=?", (person,))
    return rev(conn, person)


# -- people -------------------------------------------------------------------------------------

def people(conn) -> list[dict]:
    return [{"name": r["name"], "claimed": r["device"] is not None}
            for r in conn.execute("SELECT name, device FROM person ORDER BY sort, name")]


def person_for(conn, device: str) -> str | None:
    if not device:
        return None
    r = conn.execute("SELECT name FROM person WHERE device=?", (device,)).fetchone()
    return r[0] if r else None


def check_new_name(conn, name: str) -> None:
    """ClaimError unless `name` is free for a new or renamed person."""
    if not name.strip():
        raise ClaimError("a name can't be blank")
    if name.strip().lower() in RESERVED_NAMES:
        raise ClaimError(f"{name} is a page in the app, pick another name")
    if conn.execute("SELECT 1 FROM person WHERE name=?", (name,)).fetchone():
        raise ClaimError(f"{name} already exists")


def add_person(conn, name: str, take_current: bool = False) -> None:
    """A new person with no books yet (give them a list with add_books), or (take_current) the
    pre-people board copied as theirs, revision included."""
    check_new_name(conn, name)
    sort = conn.execute("SELECT COALESCE(MAX(sort), -1) + 1 FROM person").fetchone()[0]
    start_rev = int(conn.execute("SELECT value FROM meta WHERE key='rev'").fetchone()[0]) if take_current else 0
    conn.execute("INSERT INTO person(name, sort, rev) VALUES (?,?,?)", (name, sort, start_rev))
    if take_current:
        conn.execute("INSERT INTO rank(person, book_id, tier_id, pos) SELECT ?, book_id, tier_id, pos FROM placement", (name,))
    conn.commit()


def claim(conn, device: str, name: str) -> None:
    """Lock `name` to `device`, for good. One name per device, one device per name."""
    if not device:
        raise ClaimError("no device id")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT device FROM person WHERE name=?", (name,)).fetchone()
        if not row:
            raise ClaimError(f"no one called {name}")
        if row[0] is not None:
            raise ClaimError(f"{name} is already taken")
        if person_for(conn, device):
            raise ClaimError("this device already has a name")
        conn.execute("UPDATE person SET device=?, claimed_at=? WHERE name=?", (device, now(), name))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def release(conn, name: str) -> str | None:
    """Free a name (a lost or reset phone). Their board stays. Returns the device it was locked to."""
    row = conn.execute("SELECT device FROM person WHERE name=?", (name,)).fetchone()
    if not row:
        raise ClaimError(f"no one called {name}")
    conn.execute("UPDATE person SET device=NULL, claimed_at=NULL WHERE name=?", (name,))
    conn.commit()
    return row[0]


def rename_person(conn, old: str, new: str) -> None:
    """Same person, new name: board, revision, saved layouts and the device lock all stay theirs.
    The visit log keeps the name each visit was made under."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("PRAGMA defer_foreign_keys = ON")  # rank points at person.name; both change before the commit
        check_new_name(conn, new)
        if not conn.execute("UPDATE person SET name=? WHERE name=?", (new, old)).rowcount:
            raise ClaimError(f"no one called {old}")
        conn.execute("UPDATE rank SET person=? WHERE person=?", (new, old))
        conn.execute("UPDATE snapshot SET person=? WHERE person=?", (new, old))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def remove_person(conn, name: str, backup_dir: Path = REMOVED_DIR) -> Path:
    """Delete a person and their board. The person row and every rank are written to a file in
    `backup_dir` first; books, covers, saved layouts and the visit log stay. Returns that file."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM person WHERE name=?", (name,)).fetchone()
        if not row:
            raise ClaimError(f"no one called {name}")
        ranks = conn.execute("SELECT r.book_id, r.tier_id, r.pos, b.title, b.author FROM rank r JOIN book b "
                             "ON b.id=r.book_id WHERE r.person=? ORDER BY r.tier_id, r.pos", (name,)).fetchall()
        backup_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^\w-]+", "-", name)
        out = backup_dir / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{slug}.json"
        out.write_text(json.dumps({"person": dict(row), "rank": [dict(r) for r in ranks]}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        conn.execute("DELETE FROM person WHERE name=?", (name,))  # their ranks go with it (ON DELETE CASCADE)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return out


# -- books and boards ---------------------------------------------------------------------------

def add_books(conn, person: str, books: list[tuple[str, str]]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Add books to the end of one person's tray. Returns (added, already_theirs). A book someone
    else already has is shared (one row, one cover); a person's existing ranks are never touched,
    so re-importing a list keeps every tier choice."""
    rev(conn, person)  # KeyError for an unknown person
    added, held = [], []
    for title, author in books:
        key = match_key(title, author)
        row = conn.execute("SELECT id FROM book WHERE match_key=?", (key,)).fetchone()
        if row:
            book_id = row[0]
        else:
            book_id = conn.execute("INSERT INTO book(title, author, match_key, added_at) VALUES (?,?,?,?)",
                                   (title, author, key, now())).lastrowid
        if conn.execute("SELECT 1 FROM rank WHERE person=? AND book_id=?", (person, book_id)).fetchone():
            held.append((title, author))
            continue
        pos = conn.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM rank WHERE person=? AND tier_id IS NULL",
                           (person,)).fetchone()[0]
        conn.execute("INSERT INTO rank(person, book_id, tier_id, pos) VALUES (?,?,NULL,?)", (person, book_id, pos))
        added.append((title, author))
    if added:
        _bump(conn, person)
    return added, held


def remove_books(conn, person: str, books: list[tuple[str, str]]) -> tuple[list[str], list[str]]:
    """Take books off one person's board (tier or tray). The board as it was is kept in `snapshot`
    first, so a removal can be undone; the book row and its cover stay (others may rank it).
    Returns (removed titles, titles they didn't have)."""
    found, missing = [], []
    for title, author in books:
        row = conn.execute("SELECT b.id, b.title FROM book b JOIN rank r ON r.book_id=b.id AND r.person=? "
                           "WHERE b.match_key=?", (person, match_key(title, author))).fetchone()
        (found if row else missing).append(row if row else title)
    if not found:
        return [], missing
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("INSERT INTO snapshot(saved_at, rev, layout, person) VALUES (?,?,?,?)",
                     (now(), rev(conn, person), json.dumps(layout(conn, person)), person))
        conn.executemany("DELETE FROM rank WHERE person=? AND book_id=?", [(person, r[0]) for r in found])
        _bump(conn, person)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return [r[1] for r in found], missing


def layout(conn, person: str) -> dict[str, list[int]]:
    """{tier_id: [book ids in order], ..., 'pool': [...]} with every tier present."""
    out: dict[str, list[int]] = {r["id"]: [] for r in conn.execute("SELECT id FROM tier ORDER BY sort")}
    out[POOL] = []
    for r in conn.execute("SELECT book_id, tier_id FROM rank WHERE person=? ORDER BY pos, book_id", (person,)):
        out[r["tier_id"] or POOL].append(r["book_id"])
    return out


def cover_url(book_id: int, cover_file: str | None) -> str | None:
    """The page's URL for a cover; it carries the file's hash, so it can be cached for good."""
    return f"/cover/{book_id}?v={cover_file.rsplit('.', 1)[0][-8:]}" if cover_file else None


def board(conn, person: str) -> dict:
    books = {r["id"]: {"id": r["id"], "title": r["title"], "author": r["author"],
                       "cover": cover_url(r["id"], r["cover_file"])}
             for r in conn.execute("SELECT * FROM book")}
    lay = layout(conn, person)
    tiers = [{"id": r["id"], "label": r["label"], "color": r["color"], "books": [books[b] for b in lay[r["id"]]]}
             for r in conn.execute("SELECT * FROM tier ORDER BY sort")]
    return {"person": person, "rev": rev(conn, person), "tiers": tiers, "pool": [books[b] for b in lay[POOL]]}


def compare(conn) -> dict:
    """Every book on at least two people's lists, with each reader's tier (None = still in their
    tray). Books with the most readers first; among those, the widest spread of tiers first."""
    tiers = [dict(r) for r in conn.execute("SELECT id, label, color FROM tier ORDER BY sort")]
    order = {t["id"]: n for n, t in enumerate(tiers)}
    people = [r[0] for r in conn.execute("SELECT name FROM person ORDER BY sort, name")]
    psort = {p: n for n, p in enumerate(people)}
    rows = conn.execute("""SELECT b.id, b.title, b.author, b.cover_file, r.person, r.tier_id
                           FROM book b JOIN rank r ON r.book_id = b.id
                           WHERE b.id IN (SELECT book_id FROM rank GROUP BY book_id HAVING COUNT(*) >= 2)""")
    books: dict[int, dict] = {}
    for r in rows:
        b = books.setdefault(r["id"], {"id": r["id"], "title": r["title"], "author": r["author"],
                                       "cover": cover_url(r["id"], r["cover_file"]), "ranks": []})
        b["ranks"].append({"person": r["person"], "tier": r["tier_id"]})
    for b in books.values():  # pills read best tier first, unranked last
        b["ranks"].sort(key=lambda x: (order.get(x["tier"], len(order)), psort.get(x["person"], 99)))
    def spread(b: dict) -> int:
        ranked = [order[x["tier"]] for x in b["ranks"] if x["tier"] in order]
        return (max(ranked) - min(ranked)) if len(ranked) >= 2 else -1
    out = sorted(books.values(), key=lambda b: (-len(b["ranks"]), -spread(b), b["title"].lower()))
    return {"tiers": tiers, "books": out}


def describe_change(conn, before: dict, after: dict) -> str:
    """'Kokoro pool->S; Hunger A->B' for two layouts ({tier: [ids]})."""
    titles = {r[0]: r[1] for r in conn.execute("SELECT id, title FROM book")}
    where_b = {i: k for k, v in before.items() for i in v}
    where_a = {i: k for k, v in after.items() for i in v}
    moved = [f"{titles.get(i, i)} {where_b.get(i, '?')}->{k}" for i, k in where_a.items() if where_b.get(i) != k]
    return "; ".join(moved) if moved else "reordered within a tier"


def log_visit(conn, *, device: str, ip: str, country: str, ua: str, method: str, status: int,
              rev: int | None, who: str = "", board: str = "", note: str = "") -> None:
    conn.execute("INSERT INTO visit(at, device, ip, country, ua, method, status, rev, who, board, note) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (now(), device, ip, country, ua[:300], method, status, rev, who, board, note))
    conn.commit()


def save_layout(conn, person: str, base_rev: int, new: dict) -> int:
    """Replace every rank of `person` with `new` ({tier_id|'pool': [book ids]}). Atomic; returns the
    new rev.

    Raises Conflict if `base_rev` is not the person's current revision, Invalid if the layout names
    an unknown tier, or does not contain exactly that person's books, once each."""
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
    held = {r[0] for r in conn.execute("SELECT book_id FROM rank WHERE person=?", (person,))}
    if len(seen) != len(set(seen)) or set(seen) != held:
        raise Invalid("layout must hold every book exactly once")
    conn.execute("BEGIN IMMEDIATE")
    try:
        if rev(conn, person) != base_rev:
            raise Conflict()
        conn.execute("DELETE FROM rank WHERE person=?", (person,))
        for tier_id, ids in new.items():
            conn.executemany("INSERT INTO rank(person, book_id, tier_id, pos) VALUES (?,?,?,?)",
                             [(person, b, None if tier_id == POOL else tier_id, n) for n, b in enumerate(ids)])
        new_rev = _bump(conn, person)
        conn.execute("INSERT INTO snapshot(saved_at, rev, layout, person) VALUES (?,?,?,?)",
                     (now(), new_rev, json.dumps(layout(conn, person)), person))
        conn.execute("DELETE FROM snapshot WHERE id <= (SELECT MAX(id) FROM snapshot) - ?", (SNAPSHOTS_KEPT,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return new_rev


def ensure_state() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
