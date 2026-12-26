"""py -3.11 -m folio people|import|covers|cover|show|visitors|serve

people                  who exists and which names are locked to a device
people add NAME... [--take-current]   new people with no books (--take-current: the first one
                        gets the old single board, as it was)
people release NAME [--apply]   unlock a name from its device (a lost or reset phone); board kept
people rename OLD NEW [--apply]  same board and same phone under a new name
people remove NAME [--apply]    delete a person and their board, after writing both to a file in
                        folio/state/removed/ (books and covers stay)
import FILE --person NAME [--apply]   add books to one person's tray, one per line: "Title | Author",
                        "Title by Author", "Title - Author" or just "Title". Dry run unless --apply.
                        Their existing books (and tiers) are never touched.
remove FILE --person NAME [--apply]   take the listed books off one person's board (same line
                        format as import). Dry run unless --apply; their board is snapshotted first.
covers [--retry|--refetch]  look up covers for books never looked up (--retry: every book still
                        without one; --refetch --apply: every book not set by hand, old files kept)
cover ID URL|OLID       set a book's cover by hand (image URL or Open Library cover id); never overwritten
show --person NAME      print one person's board
visitors [--saves]      every device seen: first/last visit, IPs, country, browser, loads and saves
                        (--saves: list each save with what it moved)
serve                   the site on 127.0.0.1:5008
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import covers, serve, store

SPLITS = [re.compile(r"\s+\|\s+"), re.compile(r"\s+by\s+", re.I), re.compile(r"\s+[-–—]\s+")]


def parse_line(line: str) -> tuple[str, str] | None:
    """'Title by Author' / 'Title - Author' / 'Title | Author' / 'Title'. Splits on the LAST
    separator so a title with 'by' or a dash in it survives when an author follows."""
    line = re.sub(r"^\s*(\d+[.)]|[-*•])\s+", "", line).strip()  # list numbering / bullets
    if not line or line.startswith("#"):
        return None
    for rx in SPLITS:
        parts = rx.split(line)
        if len(parts) >= 2:
            sep = list(rx.finditer(line))[-1]
            title, author = line[:sep.start()].strip(), line[sep.end():].strip()
            if title and author:
                return title.strip("\"' "), author
    return line.strip("\"' "), ""


def cmd_import(a) -> int:
    lines = Path(a.file).read_text(encoding="utf-8-sig").splitlines()
    books = [b for b in (parse_line(l) for l in lines) if b]
    conn = store.connect()
    if a.person not in [x["name"] for x in store.people(conn)]:
        print(f"no one called {a.person}; add them with: people add {a.person}", file=sys.stderr)
        return 1
    if not a.apply:
        theirs = shared = 0
        for t, au in books:
            row = conn.execute("SELECT id FROM book WHERE match_key=?", (store.match_key(t, au),)).fetchone()
            mine = row and conn.execute("SELECT 1 FROM rank WHERE person=? AND book_id=?", (a.person, row[0])).fetchone()
            theirs += bool(mine)
            shared += bool(row and not mine)
            print(f"  {t}" + (f"  /  {au}" if au else "  /  (no author)") + ("   [already theirs]" if mine else "   [shared book]" if row else ""))
        print(f"\n{len(books)} parsed for {a.person}: {len(books) - theirs} to add ({shared} already in the library), "
              f"{theirs} already theirs. Dry run: add --apply.")
        return 0
    added, held = store.add_books(conn, a.person, books)
    conn.commit()
    print(f"{a.person}: added {len(added)}, already theirs {len(held)}")
    if added and not a.no_covers:
        print("looking up covers...")
        return cmd_covers(argparse.Namespace(retry=False))
    return 0


def cmd_remove(a) -> int:
    books = [b for b in (parse_line(l) for l in Path(a.file).read_text(encoding="utf-8-sig").splitlines()) if b]
    conn = store.connect()
    if a.person not in [x["name"] for x in store.people(conn)]:
        print(f"no one called {a.person}", file=sys.stderr)
        return 1
    if not a.apply:
        for t, au in books:
            row = conn.execute("SELECT r.tier_id FROM book b JOIN rank r ON r.book_id=b.id AND r.person=? "
                               "WHERE b.match_key=?", (a.person, store.match_key(t, au))).fetchone()
            print(f"  {t}: " + (f"on their board ({row[0] or 'tray'})" if row else "not on their board"))
        print("Dry run: add --apply.")
        return 0
    removed, missing = store.remove_books(conn, a.person, books)
    print(f"{a.person}: removed {len(removed)}" + (f"; not on their board: {', '.join(missing)}" if missing else ""))
    return 0


def cmd_covers(a) -> int:
    refetch = getattr(a, "refetch", False)
    if refetch and not getattr(a, "apply", False):
        n = store.connect().execute("SELECT COUNT(*) FROM book WHERE cover_source IS NULL OR cover_source != 'manual'").fetchone()[0]
        print(f"--refetch would look up {n} books again and replace a cover wherever a source answers "
              f"(old files go to folio/state/covers/replaced/). Dry run: add --apply.")
        return 0
    out = covers.fetch_missing(store.connect(), retry=a.retry, refetch=refetch)
    print(f"looked up {out['looked_up']}, found {out['found']}, missing {len(out['missed'])}")
    return 1 if out["throttled"] else 0


def cmd_cover(a) -> int:
    conn = store.connect()
    if not conn.execute("SELECT 1 FROM book WHERE id=?", (a.id,)).fetchone():
        print(f"no book {a.id}", file=sys.stderr)
        return 1
    print(covers.set_manual(conn, a.id, a.url))
    return 0


def _held(conn, name: str) -> str:
    """'40 books, 12 ranked, locked to a device' for the dry runs."""
    r = conn.execute("SELECT device, (SELECT COUNT(*) FROM rank WHERE person=p.name) books, "
                     "(SELECT COUNT(*) FROM rank WHERE person=p.name AND tier_id IS NOT NULL) ranked "
                     "FROM person p WHERE name=?", (name,)).fetchone()
    if not r:
        raise store.ClaimError(f"no one called {name}")
    return f"{r['books']} books, {r['ranked']} ranked, " + ("locked to a device" if r["device"] else "not picked yet")


def _rename(conn, a) -> int:
    if len(a.names) != 2:
        print("rename takes two names: people rename OLD NEW", file=sys.stderr)
        return 1
    old, new = a.names
    if not a.apply:
        held = _held(conn, old)
        store.check_new_name(conn, new)
        print(f"{old} ({held}) would become {new}, with the same board and the same device. Dry run: add --apply.")
        return 0
    store.rename_person(conn, old, new)
    print(f"renamed {old} to {new}")
    return 0


def _remove_person(conn, a) -> int:
    if len(a.names) != 1:
        print("remove one name at a time", file=sys.stderr)
        return 1
    name = a.names[0]
    if not a.apply:
        print(f"{name} ({_held(conn, name)}) and their board would be deleted, after a copy goes to {store.REMOVED_DIR}. "
              f"Books and covers stay. Dry run: add --apply.")
        return 0
    out = store.remove_person(conn, name)
    print(f"removed {name}; their board is saved in {out}")
    return 0


def cmd_people(a) -> int:
    conn = store.connect()
    if a.action == "add":
        failed = 0
        for n, name in enumerate(a.names):
            try:
                store.add_person(conn, name, take_current=a.take_current and n == 0)
            except store.ClaimError as e:
                print(f"not added: {e}", file=sys.stderr)
                failed = 1
                continue
            print(f"added {name}" + (" with the old board" if a.take_current and n == 0 else ""))
        return failed
    if a.action in ("rename", "remove"):
        try:
            return (_rename if a.action == "rename" else _remove_person)(conn, a)
        except store.ClaimError as e:
            print(e, file=sys.stderr)
            return 1
    if a.action == "release":
        if len(a.names) != 1:
            print("release one name at a time", file=sys.stderr)
            return 1
        row = conn.execute("SELECT device, claimed_at FROM person WHERE name=?", (a.names[0],)).fetchone()
        if not row:
            print(f"no one called {a.names[0]}", file=sys.stderr)
            return 1
        if not a.apply:
            print(f"{a.names[0]} is locked to {row[0] or 'no device'} since {row[1] or '-'}. "
                  f"Releasing lets the next device that picks the name take it (board kept). Dry run: add --apply.")
            return 0
        print(f"released {a.names[0]} from {store.release(conn, a.names[0])}")
        return 0
    for r in conn.execute("""SELECT p.name, p.device, p.claimed_at, p.rev,
                                    (SELECT COUNT(*) FROM rank WHERE person=p.name) books,
                                    (SELECT COUNT(*) FROM rank WHERE person=p.name AND tier_id IS NOT NULL) ranked
                             FROM person p ORDER BY p.sort"""):
        print(f"{r['name']:<10} {r['ranked']:>3}/{r['books']:<3} ranked  rev {r['rev']:<4} "
              + (f"locked to {r['device']} since {r['claimed_at'][:16]}" if r['device'] else "not picked yet"))
    return 0


def cmd_show(a) -> int:
    b = store.board(store.connect(), a.person)
    for t in b["tiers"] + [{"label": "unranked", "books": b["pool"]}]:
        names = ", ".join(f"{x['title']} [{x['id']}]" + ("" if x["cover"] else " (no cover)") for x in t["books"])
        print(f"{t['label']:>8}: {names}")
    print(f"rev {b['rev']}")
    return 0


def _short_ua(ua: str) -> str:
    for k in ("iPhone", "iPad", "Android", "Windows", "Macintosh", "Linux", "CrOS"):
        if k in ua:
            dev = k
            break
    else:
        dev = "?"
    for k in ("Edg/", "OPR/", "CriOS", "FxiOS", "Firefox/", "SamsungBrowser", "Chrome/", "Safari/"):
        if k in ua:
            return f"{dev} {k.rstrip('/')}"
    return dev if ua else "-"


def cmd_visitors(a) -> int:
    c = store.connect()
    rows = c.execute("""SELECT device, MIN(at) first, MAX(at) last, GROUP_CONCAT(DISTINCT ip) ips,
                               GROUP_CONCAT(DISTINCT country) countries, MAX(ua) ua,
                               SUM(method='GET') loads, SUM(method='PUT' AND status=200) saves,
                               SUM(method='PUT' AND status=403) refused,
                               (SELECT name FROM person WHERE device=visit.device) who
                        FROM visit GROUP BY device ORDER BY MIN(at)""").fetchall()
    for r in rows:
        print(f"{r['device'] or '(no id)':<38} {r['who'] or '':<8} {r['first'][:16]} .. {r['last'][11:16]}  loads {r['loads']:<4} "
              f"saves {r['saves']:<4} refused {r['refused']:<3} {r['countries'] or '-':<6} {_short_ua(r['ua'] or '')}")
        print(f"{'':<38} ip {r['ips']}")
    if a.saves:
        print()
        for r in c.execute("SELECT at, device, ip, rev, board, note FROM visit "
                           "WHERE (method='PUT' AND status=200) OR (method='POST' AND status=200) ORDER BY at, id"):
            print(f"{r['at'][:19]} {r['board'] or '-':<8} rev {r['rev'] or '-':<4} {(r['device'] or '-')[:12]:<12} "
                  f"{r['ip']:<16} {r['note']}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="folio", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("people"); s.add_argument("action", nargs="?", choices=["list", "add", "release", "rename", "remove"], default="list")
    s.add_argument("names", nargs="*"); s.add_argument("--take-current", action="store_true")
    s.add_argument("--apply", action="store_true"); s.set_defaults(fn=cmd_people)
    s = sub.add_parser("import"); s.add_argument("file"); s.add_argument("--person", required=True)
    s.add_argument("--apply", action="store_true")
    s.add_argument("--no-covers", action="store_true"); s.set_defaults(fn=cmd_import)
    s = sub.add_parser("remove"); s.add_argument("file"); s.add_argument("--person", required=True)
    s.add_argument("--apply", action="store_true"); s.set_defaults(fn=cmd_remove)
    s = sub.add_parser("covers"); s.add_argument("--retry", action="store_true")
    s.add_argument("--refetch", action="store_true"); s.add_argument("--apply", action="store_true")
    s.set_defaults(fn=cmd_covers)
    s = sub.add_parser("cover"); s.add_argument("id", type=int); s.add_argument("url"); s.set_defaults(fn=cmd_cover)
    s = sub.add_parser("show"); s.add_argument("--person", required=True); s.set_defaults(fn=cmd_show)
    s = sub.add_parser("visitors"); s.add_argument("--saves", action="store_true"); s.set_defaults(fn=cmd_visitors)
    sub.add_parser("serve").set_defaults(fn=lambda a: serve.serve() or 0)
    a = p.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
