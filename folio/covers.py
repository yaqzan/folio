"""Cover lookup: Apple Books search first, then Open Library, then Google Books. All free, no key.

Apple comes first because it returns the English edition someone actually buys (Open Library's
most-printed work can be a Chinese or Japanese printing).

Images are downloaded once into state/covers/ and served from there, so the page never depends on
either service being up. A book is looked up once; a miss is stamped (`cover_checked`) and only
retried with --retry. A `manual` cover is the owner's choice and is never replaced.
A 429 or 503 from a source skips that source for the rest of the run; when every source has
throttled, the run stops (cool down for hours, never a quick retry loop).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import urllib.error
from collections import deque
import urllib.parse
import urllib.request

from . import COVER_DIR
from .store import now

UA = "Folio/0.1 (personal book tier list)"
PAUSE_S = 1.0  # between requests to the same service
APPLE_PER_MIN = 18     # Apple's search API allows about 20 calls a minute per address; shared below
APPLE_COOL_S = 600     # after Apple refuses (403/429), leave it alone this long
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


_APPLE_CALLS: deque[float] = deque()
_APPLE_COOL = [0.0]
_APPLE_LOCK = threading.Lock()


def _apple_slot(wait: bool) -> bool:
    """One call's worth of Apple's budget, shared by search suggestions and cover lookups in this
    process. wait=False (typing): answer at once. wait=True (a cover): queue for the next slot.
    False while Apple is cooling down after a refusal."""
    while True:
        with _APPLE_LOCK:
            now = time.monotonic()
            if now < _APPLE_COOL[0]:
                return False
            while _APPLE_CALLS and now - _APPLE_CALLS[0] > 60:
                _APPLE_CALLS.popleft()
            if len(_APPLE_CALLS) < APPLE_PER_MIN:
                _APPLE_CALLS.append(now)
                return True
            delay = 60 - (now - _APPLE_CALLS[0]) + 0.05
        if not wait:
            return False
        time.sleep(delay)


def _apple_get(url: str, timeout: int = 20) -> bytes:
    """GET from Apple; a refusal (403, 429, 503) cools Apple for APPLE_COOL_S and raises Throttled."""
    try:
        return _get(url, timeout)
    except Throttled:
        _APPLE_COOL[0] = time.monotonic() + APPLE_COOL_S
        raise
    except urllib.error.HTTPError as e:
        if e.code == 403:
            _APPLE_COOL[0] = time.monotonic() + APPLE_COOL_S
            raise Throttled(f"403 from {urllib.parse.urlsplit(url).netloc}") from e
        raise


def _squash(s: str) -> str:
    s = "".join(c.lower() for c in s if c.isalnum() or c == " ").strip()
    for art in ("the ", "a ", "an "):
        if s.startswith(art):
            s = s[len(art):]
    return s.replace(" ", "")


def apple(title: str, author: str) -> tuple[str, str] | None:
    """Apple Books (iTunes Search API, media=ebook). A hit needs the title to match once squashed
    ('Goodbye' = 'Good-Bye') and, with an author given, a shared name word."""
    short = title.split(":")[0]
    if not _apple_slot(wait=True):
        return None  # cooling down after a refusal: the next source answers instead
    data = json.loads(_apple_get("https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"term": f"{short} {author}".strip(), "media": "ebook", "limit": "5"})))
    want = _squash(short)
    for r in data.get("results", []):
        got = _squash(r.get("trackName", "").split(":")[0])
        art = r.get("artworkUrl100") or ""
        # Without an author, only an exact title counts ('Hunger' must not take 'The Hunger Games').
        same = (want in got or got in want) if author else want == got
        if art and want and got and same and _author_ok(author, [r.get("artistName", "")]):
            return art.replace("100x100bb", "400x400bb"), str(r.get("trackId", ""))
    return None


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


_SUGGEST_CACHE: dict[str, list[dict]] = {}
_SUGGEST_LOCK = threading.Lock()
_last_openlibrary = [0.0]


GUIDE_RE = re.compile(r"study guide|summary|summaries|analysis|lessons inspired|workbook|sparknotes|"
                      r"cliffsnotes|bookrags|supersummary|quicklet|book review|reader's guide", re.I)


def _suggest_apple(q: str, limit: int) -> list[dict]:
    data = json.loads(_apple_get("https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"term": q, "media": "ebook", "limit": str(limit * 3)}), timeout=8))
    out = []
    for r in data.get("results", []):
        title, author = r.get("trackName") or "", (r.get("artistName") or "").split(" & ")[0].strip()
        if not title or GUIDE_RE.search(f"{title} {r.get('artistName', '')}"):
            continue
        out.append({"title": title, "author": author, "year": (r.get("releaseDate") or "")[:4] or None,
                    "cover": (r.get("artworkUrl100") or "").replace("100x100bb", "120x120bb") or None})
    return out


def _suggest_openlibrary(q: str, limit: int) -> list[dict]:
    with _SUGGEST_LOCK:  # gentle on Open Library too: one call at a time, 0.35 s apart
        wait = _last_openlibrary[0] + 0.35 - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_openlibrary[0] = time.monotonic()
    data = json.loads(_get("https://openlibrary.org/search.json?" + urllib.parse.urlencode(
        {"q": q, "limit": str(limit * 2), "fields": "title,author_name,first_publish_year,cover_i"}), timeout=15))
    out = []
    for d in data.get("docs", []):
        title, author = d.get("title") or "", (d.get("author_name") or [""])[0]
        if not title or GUIDE_RE.search(f"{title} {author}"):
            continue
        out.append({"title": title, "author": author, "year": d.get("first_publish_year"),
                    "cover": f"https://covers.openlibrary.org/b/id/{d['cover_i']}-S.jpg" if d.get("cover_i") else None})
    return out


def suggest(q: str, limit: int = 8) -> list[dict]:
    """Books matching what someone is typing, for the add-a-book search: Apple Books search first
    (half a second, English editions) while its shared per-minute budget lasts, Open Library
    otherwise or if Apple refuses (slow: 5-15 s). Study guides and summaries are dropped. Cached per
    query. Returns copies, so callers can mark them up."""
    q = " ".join(q.split())[:100]
    key = q.lower()
    if key in _SUGGEST_CACHE:
        return [dict(b) for b in _SUGGEST_CACHE[key]]
    found = []
    if _apple_slot(wait=False):
        try:
            found = _suggest_apple(q, limit)
        except (urllib.error.URLError, Throttled, TimeoutError, ValueError, OSError):
            found = []
    if not found:
        found = _suggest_openlibrary(q, limit)
    out, seen = [], set()
    for b in found:
        k = (b["title"].lower(), b["author"].lower())
        if k not in seen:
            seen.add(k)
            out.append(b)
        if len(out) == limit:
            break
    if len(_SUGGEST_CACHE) > 500:
        _SUGGEST_CACHE.clear()
    _SUGGEST_CACHE[key] = out
    return [dict(b) for b in out]


def _store(book_id: int, data: bytes) -> str:
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    ext = "png" if data[:4] == b"\x89PNG" else "jpg"
    name = f"{book_id}-{hashlib.sha256(data).hexdigest()[:8]}.{ext}"
    if not (COVER_DIR / name).exists():
        # A replaced cover is kept in replaced/, never deleted (refetch can swap a good one).
        (COVER_DIR / "replaced").mkdir(exist_ok=True)
        for old in COVER_DIR.glob(f"{book_id}-*"):
            old.replace(COVER_DIR / "replaced" / old.name)
    (COVER_DIR / name).write_bytes(data)
    return name


SOURCES = (("apple", apple), ("openlibrary", openlibrary), ("google", google))


def fetch_one(conn, row, cooled: set[str] | None = None) -> str:
    """Look up and store one book's cover. Returns the source used, or '' for a miss (an existing
    cover is kept on a miss). `cooled` holds sources that throttled this run: they are skipped.
    Raises Throttled once every source has throttled."""
    cooled = cooled if cooled is not None else set()
    if len(cooled) == len(SOURCES):
        raise Throttled("every source")
    for source, finder in SOURCES:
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


def fetch_missing(conn, retry: bool = False, refetch: bool = False, log=print) -> dict:
    """Every book never looked up (retry: every miss; refetch: every book, to pick up a better
    source). Manual covers are never touched."""
    if refetch:
        sql = "SELECT * FROM book WHERE cover_source IS NULL OR cover_source != 'manual'"
    else:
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
