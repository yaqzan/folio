# Folio

Drag books into a tier list (S to D, plus an unranked tray). Built for a phone: one screen; tier rows
scroll sideways only, the tray up and down only; a swipe across a container's scroll direction (or
a long press) picks a book up; a tap shows its title. Stdlib Python
3.11 server + vanilla JS page, SQLite database. The owner's instance: https://folio.yaqzan.dev.

**Public, plug-and-play repo.** The owner's list (`data/`), the database and covers (`folio/state/`)
and `ops/cloudflared-config.yml` are gitignored. Never commit them or hardcode a machine path,
domain or personal list in tracked files.

## Commands

- `py -3.11 -m folio import FILE [--apply]`: add books, one per line (`Title | Author`, also
  `Title by Author`, `Title - Author`, bare `Title`). Dry run by default. Existing books and their
  tiers are never touched; new ones land in the tray, then covers are looked up.
- `py -3.11 -m folio covers [--retry|--refetch]`: look up books never looked up (`--retry`: every
  one still without a cover; `--refetch --apply`: every book not set by hand;
  replaced files go to `folio/state/covers/replaced/`, never deleted). `cover ID URL|OLID`: the owner's pick, never replaced by a lookup.
- `py -3.11 -m folio show`: print the board with ids. `visitors [--saves]`: every device seen
  and every save with what it moved. `serve`: the site on :5008.
- `py -3.11 -m unittest discover -s tests -t .`: tests (save path + list parser).
- `C:\Development\server.ps1 start|status|logs -Service folio`: server + tunnel.
  Task "Folio Watchdog" (`ops\windows\install-tasks.ps1 -Controller C:\Development\server.ps1`).

## Invariants

- **Anyone reads, only a tailnet peer saves** (owner flipped it open then shut again on day one;
  ask before changing). Judged on the TCP socket, never a header. Binds loopback + the Tailscale
  IPv4, never 0.0.0.0. The owner edits at `http://<machine>.<tailnet>.ts.net:5008`.
- **Every board load and save is logged** to `visit` (device id, IP, country, browser, what moved),
  never pruned. Cloudflare's IP headers feed the log only, never access. `.claude/docs/access.md`.
- **`store.save_layout` is the only writer of placements.** It takes the whole layout plus the
  revision it was made against, refuses a stale revision (409) and anything that isn't exactly the
  current books once each (400), and keeps the last 5000 layouts in `snapshot`. Keep its tests green.
- Covers: Apple Books search first, then Open Library, then Google Books, downloaded once into
  `folio/state/covers/`. A miss is stamped and not retried without `--retry`; a 429 cools that
  source for the run, and the run stops once every source has throttled. Detail: `.claude/docs/covers.md`.
- Retired tiers (`store.RETIRED_TIERS`, F) are dropped on connect and their books go to the tray.
- The page never scrolls; book height is computed in CSS so 5 tier rows + 2 tray rows fit.
  Moves update the DOM in place (`changed()`), never a full re-render, so rows keep their scroll.
- Page copy: no em-dashes, plain sentences. Book data goes into the DOM via textContent only.
  Bump `?v=` in `web/index.html` when CSS/JS changes.

## Docs

Access model: `.claude/docs/access.md` · covers and the import list: `.claude/docs/covers.md` ·
kanban: vault `Engineering Wiki/Projects/Folio/`.
