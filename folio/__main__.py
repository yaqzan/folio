"""py -3.11 -m folio import|covers|cover|show|serve

import FILE [--apply]   add books from a text file, one per line: "Title by Author", "Title - Author",
                        "Title | Author" or just "Title". Dry run unless --apply. Existing books (and
                        their tiers) are never touched; new ones land in the unranked tray.
covers [--retry|--refetch]  look up covers for books never looked up (--retry: every book still
                        without one; --refetch --apply: every book not set by hand, old files kept)
cover ID URL|OLID       set a book's cover by hand (image URL or Open Library cover id); never overwritten
show                    print the board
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
    if not a.apply:
        held = sum(1 for t, au in books
                   if conn.execute("SELECT 1 FROM book WHERE match_key=?", (store.match_key(t, au),)).fetchone())
        for t, au in books:
            print(f"  {t}" + (f"  /  {au}" if au else "  /  (no author)"))
        print(f"\n{len(books)} parsed, {len(books) - held} new, {held} already held. Dry run: add --apply.")
        return 0
    added, held = store.add_books(conn, books)
    conn.commit()
    print(f"added {len(added)}, already held {len(held)}")
    if added and not a.no_covers:
        print("looking up covers...")
        return cmd_covers(argparse.Namespace(retry=False))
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


def cmd_show(a) -> int:
    b = store.board(store.connect())
    for t in b["tiers"] + [{"label": "unranked", "books": b["pool"]}]:
        names = ", ".join(f"{x['title']} [{x['id']}]" + ("" if x["cover"] else " (no cover)") for x in t["books"])
        print(f"{t['label']:>8}: {names}")
    print(f"rev {b['rev']}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="folio", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("import"); s.add_argument("file"); s.add_argument("--apply", action="store_true")
    s.add_argument("--no-covers", action="store_true"); s.set_defaults(fn=cmd_import)
    s = sub.add_parser("covers"); s.add_argument("--retry", action="store_true")
    s.add_argument("--refetch", action="store_true"); s.add_argument("--apply", action="store_true")
    s.set_defaults(fn=cmd_covers)
    s = sub.add_parser("cover"); s.add_argument("id", type=int); s.add_argument("url"); s.set_defaults(fn=cmd_cover)
    sub.add_parser("show").set_defaults(fn=cmd_show)
    sub.add_parser("serve").set_defaults(fn=lambda a: serve.serve() or 0)
    a = p.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
