# Folio

Drag books into a tier list (S to F, plus an unranked tray). Works by touch on a phone. Stdlib Python
3.11 server + vanilla JS page, SQLite database. The owner's instance: https://folio.yaqzan.dev.

**Public, plug-and-play repo.** The owner's list (`data/`), the database and covers (`folio/state/`)
and `ops/cloudflared-config.yml` are gitignored. Never commit them or hardcode a machine path,
domain or personal list in tracked files.

## Commands

- `py -3.11 -m folio import FILE [--apply]`: add books, one per line (`Title | Author`, also
  `Title by Author`, `Title - Author`, bare `Title`). Dry run by default. Existing books and their
  tiers are never touched; new ones land in the tray, then covers are looked up.
- `py -3.11 -m folio covers [--retry]`: look up books never looked up (`--retry`: every one still
  without a cover). `cover ID URL|OLID`: the owner's pick, never replaced by a lookup.
- `py -3.11 -m folio show`: print the board with ids. `serve`: the site on :5008.
- `py -3.11 -m unittest discover -s tests -t .`: tests (save path + list parser).
- `C:\Development\server.ps1 start|status|logs -Service folio`: server + tunnel.
  Task "Folio Watchdog" (`ops\windows\install-tasks.ps1 -Controller C:\Development\server.ps1`).

## Invariants

- **Anyone reads, only a tailnet peer writes**, judged on the TCP socket, never a header. Binds
  loopback + the Tailscale IPv4, never 0.0.0.0. The owner edits at
  `http://<machine>.<tailnet>.ts.net:5008`; the public hostname is read only. There is no switch
  that opens writes; don't add one. Detail: `.claude/docs/access.md`.
- **`store.save_layout` is the only writer of placements.** It takes the whole layout plus the
  revision it was made against, refuses a stale revision (409) and anything that isn't exactly the
  current books once each (400), and keeps the last 500 layouts in `snapshot`. Keep its tests green.
- Covers: Open Library first, Google Books fallback, downloaded once into `folio/state/covers/`.
  A miss is stamped and not retried without `--retry`; a 429 cools that source for the run
  (Open Library's stops the run). Detail: `.claude/docs/covers.md`.
- Page copy: no em-dashes, plain sentences. Book data goes into the DOM via textContent only.
  Bump `?v=` in `web/index.html` when CSS/JS changes.

## Docs

Access model: `.claude/docs/access.md` · covers and the import list: `.claude/docs/covers.md` ·
kanban: vault `Engineering Wiki/Projects/Folio/`.
