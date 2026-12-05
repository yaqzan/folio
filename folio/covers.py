"""Cover lookup: Open Library first (free, no key), Google Books as the fallback.

Images are downloaded once into state/covers/ and served from there, so the page never depends on
either service being up. A book is looked up once; a miss is stamped (`cover_checked`) and only
retried with --retry. A `manual` cover is the owner's choice and is never replaced.
A 429 or 503 stops the whole run (cool down, try again later), never a quick retry loop.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import COVER_DIR
from .store import now

UA = "Folio/0.1 (personal book tier list)"
PAUSE_S = 1.0  # between requests to the same service
MIN_BYTES = 1500  # Open Library answers a missing size with a tiny placeholder; treat it as no cover


class Throttled(Exception):
    pass


def _get(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (429, 503):
            raise Throttled(f"{e.code} from {urllib.parse.urlsplit(url).netloc}") from e
        raise


def _words(s: str) -> set[str]:
    return {w for w in "".join(c.lower() if c.isalnum() else " " for c in s).split() if len(w) > 2}


def _author_ok(wanted: str, found: list[str]) -> bool:
    """With an author given, at least one surname-ish word must match, so 'Dune' doesn't take a
    cookbook's cover. Without one, any hit is accepted."""
    if not wanted:
        return True
    w = _words(wanted)
    return any(w & _words(a) for a in found)


def openlibrary(title: str, author: str) -> tuple[str, str] | None:
    """(image url, cover id) for the best Open Library edition with a cover. A subtitle often keeps a
    title from matching, so a miss is retried with the part before the colon."""
    hit = _openlibrary(title, author)
    short = title.split(":")[0].strip()
    if not hit and short != title:
        time.sleep(PAUSE_S)
        hit = _openlibrary(short, author)
    if not hit:
        # Translated works are often filed under the original title (The Makioka Sisters is
        # 細雪), which the title field misses but a keyword search over title + author finds.
        time.sleep(PAUSE_S)
        hit = _openlibrary(short, author, keyword=True)
    return hit


def _openlibrary(title: str, author: str, keyword: bool = False) -> tuple[str, str] | None:
    q = {"limit": "10", "fields": "title,author_name,cover_i,edition_count"}
    if keyword:
        q["q"] = f"{title} {author}".strip()
    else:
        q["title"] = title
        if author:
            q["author"] = author
    data = json.loads(_get("https://openlibrary.org/search.json?" + urllib.parse.urlencode(q)))
    # The author is already a query filter here; re-checking names would drop works Open Library lists
    # under a native-script name (Natsume Soseki is filed as the kanji).
    docs = [d for d in data.get("docs", []) if d.get("cover_i")]
    if not docs:
        return None
    # The most-printed work is almost always the one meant; its cover_i is its best-known cover.
    best = max(docs[:5], key=lambda d: d.get("edition_count", 0))
    cid = str(best["cover_i"])
    return f"https://covers.openlibrary.org/b/id/{cid}-L.jpg", cid


def google(title: str, author: str) -> tuple[str, str] | None:
    q = f'intitle:"{title}"' + (f' inauthor:"{author}"' if author else "")
    data = json.loads(_get("https://www.googleapis.com/books/v1/volumes?" +
                           urllib.parse.urlencode({"q": q, "maxResults": "5", "printType": "books"})))
    for item in data.get("items", []):
        info = item.get("volumeInfo", {})
        links = info.get("imageLinks") or {}
        url = links.get("thumbnail") or links.get("smallThumbnail")
        if url and _author_ok(author, info.get("authors", [])):
            url = url.replace("http://", "https://").replace("&edge=curl", "")
            return url, item.get("id", "")
    return None


def _store(book_id: int, data: bytes) -> str:
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    ext = "png" if data[:4] == b"\x89PNG" else "jpg"
    name = f"{book_id}-{hashlib.sha256(data).hexdigest()[:8]}.{ext}"
    for old in COVER_DIR.glob(f"{book_id}-*"):
        old.unlink()
    (COVER_DIR / name).write_bytes(data)
    return name


def fetch_one(conn, row, cooled: set[str] | None = None) -> str:
    """Look up and store one book's cover. Returns the source used, or '' for a miss.
    `cooled` holds sources that throttled this run: they are skipped, and a throttle from the
    fallback (Google) only cools Google. Open Library throttling stops the run (Throttled)."""
    cooled = cooled if cooled is not None else set()
    for source, finder in (("openlibrary", openlibrary), ("google", google)):
        if source in cooled:
            continue
        try:
            hit = finder(row["title"], row["author"])
            time.sleep(PAUSE_S)
            if not hit:
                continue
            data = _get(hit[0])
            time.sleep(PAUSE_S)
        except Throttled:
            if source == "openlibrary":
                raise
            cooled.add(source)
            continue
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            continue
        if len(data) < MIN_BYTES:
            continue
        name = _store(row["id"], data)
        conn.execute("UPDATE book SET cover_file=?, cover_source=?, cover_ref=?, cover_checked=? WHERE id=?",
                     (name, source, hit[1], now(), row["id"]))
        conn.commit()
        return source
    if not cooled:  # a miss only counts once every source has been asked
        conn.execute("UPDATE book SET cover_checked=? WHERE id=?", (now(), row["id"]))
        conn.commit()
    return ""


def fetch_missing(conn, retry: bool = False, log=print) -> dict:
    """Every book never looked up (or, with retry, every miss). Manual covers are never touched."""
    sql = "SELECT * FROM book WHERE cover_file IS NULL" + ("" if retry else " AND cover_checked IS NULL")
    rows = conn.execute(sql + " ORDER BY id").fetchall()
    out = {"looked_up": 0, "found": 0, "missed": [], "throttled": None}
    cooled: set[str] = set()
    for row in rows:
        try:
            src = fetch_one(conn, row, cooled)
        except Throttled as e:
            out["throttled"] = str(e)
            log(f"  throttled ({e}); stopping. Run again in a few hours.")
            break
        out["looked_up"] += 1
        if src:
            out["found"] += 1
            log(f"  {src:<11} {row['title']}")
        else:
            out["missed"].append(row["title"])
            log(f"  no cover   {row['title']}")
    return out


def set_manual(conn, book_id: int, url: str) -> str:
    """Owner's pick: an image URL, or a bare Open Library cover id. Wins over every lookup."""
    if url.isdigit():
        url = f"https://covers.openlibrary.org/b/id/{url}-L.jpg"
    data = _get(url)
    if len(data) < MIN_BYTES:
        raise ValueError(f"only {len(data)} bytes from {url}; not a cover")
    name = _store(book_id, data)
    conn.execute("UPDATE book SET cover_file=?, cover_source='manual', cover_ref=?, cover_checked=? WHERE id=?",
                 (name, url, now(), book_id))
    conn.commit()
    return name
