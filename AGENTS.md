# Folio

Each person drags their own books into a tier list (S to D, plus an unranked tray). A phone picks
who it is once; the menu shows everyone else's list, view only. Built for a phone: one screen; tier
rows scroll sideways only (hold a placed book 0.5 s to drag it), the tray up and down only (a sideways
swipe picks a book up); tap a book for its title; tap a tier label to open it just enough to show
all its books (no-op if they fit on one line; other tiers become strips only if it wouldn't fit). Stdlib Python
3.11 server + vanilla JS page, SQLite database. The owner's instance: https://folio.yaqzan.dev.

**Public, plug-and-play repo.** The owner's list (`data/`), the database and covers (`folio/state/`)
and `ops/cloudflared-config.yml` are gitignored. Never commit them or hardcode a machine path,
domain or personal list in tracked files.

## Commands

- `py -3.11 -m folio people [add NAME... [--take-current] | release NAME | rename OLD NEW | remove NAME]`: list who
  exists and which device holds each name; add people (no books yet); unlock a lost phone's name; rename (board and
  device lock stay); remove (backed up to `folio/state/removed/`). The last three are dry runs without `--apply`.
- `py -3.11 -m folio import FILE --person NAME [--apply]`: add books to one person's tray, one per
  line (`Title | Author`, also `Title by Author`, `Title - Author`, bare `Title`). Dry run by default.
  Their existing books and tiers are never touched; a book someone else has is shared (one cover).
- `py -3.11 -m folio remove FILE --person NAME [--apply]`: take books off one person's board (dry run
  by default; their board is snapshotted first, the book row and cover stay).
- `py -3.11 -m folio covers [--retry|--refetch]`: look up books never looked up (`--retry`: every
  one still without a cover; `--refetch --apply`: every book not set by hand;
  replaced files go to `folio/state/covers/replaced/`, never deleted). `cover ID URL|OLID`: the owner's pick, never replaced by a lookup.
- `py -3.11 -m folio show --person NAME`: print a board with ids. `visitors [--saves]`: every device seen
  and every save with what it moved. `serve`: the site on :5008.
- `py -3.11 -m unittest discover -s tests -t .`: tests (save path, name claims, parser).
- `C:\Development\server.ps1 start|status|logs -Service folio`: server + tunnel.
  This machine's shared "Sites Watchdog" task (`C:\Development\Spore\ops\sites_watchdog.ps1`) restarts them;
  don't register `ops\windows\watchdog.ps1` here.

## Invariants

- **A name is locked to one device for good; only that device saves that person's board.** The
  device id is the HttpOnly `folio_device` cookie (not localStorage: iOS wipes it). Anyone reads any
  board. Binds 127.0.0.1 only. Access changed four times on day one: ask before changing it.
  People's names live in the database only, never in tracked files. `.claude/docs/access.md`.
- **Every board load and save is logged** to `visit` (device id, IP, country, browser, what moved),
  never pruned. Cloudflare's IP headers feed the log only, never access. `.claude/docs/access.md`.
- **`store.save_layout` is the only writer of a person's ranks.** It takes the whole layout plus
  that person's revision, refuses a stale revision (409) and anything that isn't exactly their books
  once each (400), and keeps the last 5000 layouts in `snapshot`. Keep its tests green.
- Covers: Apple Books search first, then Open Library, then Google Books, downloaded once into
  `folio/state/covers/`. A miss is stamped and not retried without `--retry`; a 429 cools that
  source for the run, and the run stops once every source has throttled. Detail: `.claude/docs/covers.md`.
- **Compare page** (`#compare`, first item in the menu): `GET /api/compare` (`store.compare`) lists every
  book on two or more lists with each reader's tier as a coloured pill, tier letter then name (grey =
  still in their tray), stacked on the right best tier first, 3 per column (a second column past 3
  readers); most readers first, then widest disagreement. A "Ranked only" toggle (on by default,
  client-side in `renderCompare`) drops tray entries and books fewer than two people have ranked.
  Read only, open to anyone like the boards.
- **Add-a-book search** (own board only): `GET /api/search?q=` suggests from Apple Books search
  (Open Library fallback; study guides dropped; cached, ~3 upstream calls/s max), `POST /api/books`
  adds to the caller's own tray only (403 without a name) and fetches the cover in a thread.
- Retired tiers (`store.RETIRED_TIERS`, F) are dropped on connect and their books go to the tray.
- The page never scrolls; book height is computed in CSS so 5 tier rows + 2 tray rows fit.
  Moves update the DOM in place (`changed()`), never a full re-render, so rows keep their scroll.
- Page copy: no em-dashes, plain sentences. Book data goes into the DOM via textContent only.
  Bump `?v=` in `web/index.html` when CSS/JS changes.

## Docs

Access model: `.claude/docs/access.md` · covers and the import list: `.claude/docs/covers.md` ·
kanban: vault `Engineering Wiki/Projects/Folio/`.
