# Access and the visit log

## Who can change the board (owner, 2026-12-05; don't change without asking)

History: launched tailnet-only (Arbiter model), opened to anyone the same morning at the owner's
request, then made read only again that afternoon after strangers ranked all 120 books (revs
14-149; the owner kept that ranking).

- Anyone reads; `PUT /api/board` needs a tailnet peer, judged on `client_address`, never a header.
  cloudflared runs on this machine, so the public tunnel arrives on loopback and is refused (403).
- Two named binds: 127.0.0.1 (the tunnel) and `tailscale ip -4` (where changes are made), never
  0.0.0.0. The owner edits at `http://<machine>.<tailnet>.ts.net:5008` (MagicDNS name printed by
  `serve`). Without Tailscale the second bind is skipped and nobody can save.
- The page reads `authed` from `/api/board`: visitors get a "read only" mark and can tap for titles,
  but drag is off. The server enforces it either way.
- Bad or stale writes can't lose anything: `store.save_layout` takes only a complete layout made
  against the current revision; every save is kept in `snapshot` (last 5000).
- Roll back: pick a `snapshot` row, then `store.save_layout(conn, store.rev(conn),
  json.loads(row["layout"]))` (a book added since must be appended to its `pool` list first).

## The visit log (`visit` table, never pruned)

- One row per `GET /api/board` (a page open or refresh) and per save attempt (200 / 403 / 409 / 400).
- `device`: the browser's random id (`localStorage["folio-device"]`, sent as `X-Folio-Device`).
  A page loaded before v7 sends none. Clearing site data gives a new id.
- `ip` / `country`: `CF-Connecting-IP` / `CF-IPCountry` when the socket is loopback (the tunnel),
  else the socket address. Logging only: these headers must never decide access.
- `note` on a save: what moved (`store.describe_change`, e.g. `Kokoro pool->S`).
- Rows with device `before-logging` were backfilled from `snapshot` for revs 2-149 (no device or
  visitor address exists for those; Claude's own test saves are labelled in the note).
- Read it: `py -3.11 -m folio visitors [--saves]`. Backups of the DB and every layout as of the
  lock: `data/backups/` (gitignored).
