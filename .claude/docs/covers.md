# Covers and the book list

- `data/books.txt` (gitignored) is the owner's list as imported, one `Title | Author` per line.
  When cleaning a pasted list: fix spelling of titles/authors (lookups need it), swap author-first
  lines, split merged lines, and tell the owner what changed.
- Lookup order: Apple Books (iTunes Search API, `media=ebook`, `400x400bb` artwork). It comes first because it returns the English edition (Open
  Library's most-printed work gave a Chinese printing of a Dazai book, and missed several Penguin
  and New Directions titles). A hit needs the squashed title to match ('Goodbye' = 'Good-Bye') and
  a shared author word. Then Open Library `search.json?title=&author=` (most-printed work with a `cover_i`,
  `-L.jpg`); on a miss, retried with the title before any colon, then as a keyword search
  (`q=title author`: translations filed under the original title, e.g. 細雪); then Google Books
  `volumes?q=intitle:inauthor:` (thumbnail). Images under 1500 bytes are placeholders, not covers.
- Open Library results are NOT re-checked against the author: the author is already a query
  filter, and it files Japanese authors under kanji (Soseki), which a name match would reject.
  Google results are checked (one shared name word).
- Google Books without an API key 429s quickly from this machine. A 429 from any source skips it
  for the rest of that run (the run stops once all three have throttled), and a miss is not stamped while a source was skipped, so the
  next plain `covers` run asks again. Wait hours before re-running after a throttle.
- Search suggestions (`covers.suggest`, named devices only) use the same sources: Apple Books first
  (about 0.5 s, English editions), Open Library when Apple's budget is spent or it fails (5-15 s,
  ranks study guides and original titles first). `GUIDE_RE` drops study guides and summaries.
  Cached per query (copies handed out, since callers mark `mine`).
- **Apple budget** (`_apple_slot`): 18 calls a minute per process, shared by suggestions (never
  wait: fall back to Open Library) and cover lookups (queue for a slot). A 403/429/503 cools Apple
  for 10 minutes. New books' covers go through one worker thread in the server, never in parallel.
- Cached file name is `<book id>-<sha8>.<ext>`; the page URL carries the sha8, so covers are
  served `immutable`.
- A wrong cover: `py -3.11 -m folio cover <id> <image url | Open Library cover id>` (source
  `manual`, never replaced by a lookup).
