# Access: open to anyone with the link (owner's choice, 2026-12-05)

The first build copied Arbiter's model (anyone reads, only a tailnet peer writes). The owner opened
the site on its first day: they edit from the public link on their phone. Don't put the gate back
without asking.

- `GET /api/health`, `GET /api/board`, `PUT /api/board`, `/cover/<id>`, the static page. Other
  methods are 405. The server binds 127.0.0.1 only (the tunnel's way in).
- What keeps a bad or stray write from losing anything:
  - `store.save_layout` takes only a complete layout (every book exactly once, known tiers) made
    against the current revision. A stale tab gets 409 and reloads.
  - Every save is kept in `snapshot` (last 500).
- Roll back a vandalised or mistaken board: pick a row from `snapshot` (`saved_at`, `rev`), then
  `store.save_layout(conn, store.rev(conn), json.loads(row["layout"]))`. Any book added after that
  snapshot has to be appended to its `pool` list first, or the save is refused as incomplete.
- If strangers start moving books, the fix to propose is a login on writes, not a return to
  tailnet-only (the owner edits from the public link).
