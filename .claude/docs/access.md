# Access: people, devices, and the visit log (don't change without asking the owner)

History (all 2026-12-05): tailnet-only writes, then open to anyone, then tailnet-only again after
strangers ranked every book, then this per-person model at the owner's request. The strangers'
ranking became the first person's board (`people add NAME --take-current`).

## People and devices

- `person` rows (names live only in the database, never in tracked files). Each person ranks their
  own set of books: the books they have `rank` rows for. A book row (and its cover) is shared.
- Device id: a random UUID in the `folio_device` cookie (HttpOnly, SameSite=Lax, 10 years, Secure
  behind the tunnel). Cookie rather than localStorage because iOS Safari wipes script storage after
  7 days without a visit, which would lock people out of their name.
- First visit: the page shows "Who are you?" with every name; taken names are greyed out. Picking
  one (`POST /api/claim`) locks it to that device for good (`store.claim`: one name per device, one
  device per name). "Just looking" skips it for the session.
- Saves: `PUT /api/board?person=X` only from the device X is locked to (403 otherwise). Anyone can
  read any board; another person's board shows with drag off and no read-only notice.
- A page from before the cookie (v7) sent its localStorage id as `X-Folio-Device`; that id is
  adopted only while no name is locked to it, so a claimed name is carried by the cookie alone.
  Tested: a forged header with a claimed device's id gets 403.
- Lost or reset phone: `py -3.11 -m folio people release NAME --apply` (board kept), then that
  person picks their name again.
- `people rename OLD NEW --apply`: `person`, `rank` and `snapshot` move to the new name in one transaction; the device
  lock and revision don't change. A page still open under the old name keeps saving, because an unknown `?person=`
  falls back to the device's own name. `visit` keeps the name of the time.
- `people remove NAME --apply`: the person row and ranks go to `folio/state/removed/<time>-<name>.json`, then both are
  deleted. Books, covers, snapshots and the visit log stay. That phone is asked "Who are you?" again and can take a free name.
- The server binds 127.0.0.1 only (the tunnel). No tailnet path any more.

## Safety net

- `store.save_layout` takes only a complete layout of that person's books made against their
  current revision (409 if stale); every save is kept in `snapshot` (last 5000, with `person`).
- Roll back: pick a `snapshot` row for the person, then `store.save_layout(conn, person,
  store.rev(conn, person), json.loads(row["layout"]))`.
- Bring back a removed person: with `d = json.loads(<the file>)`, insert `d["person"]` into `person` as it is, then each
  `d["rank"]` row's `book_id`, `tier_id`, `pos` into `rank` under that name. Set `device` to null if that phone has picked another name since.
- The pre-people single board is still in `placement`, untouched; DB backups in `data/backups/`.

## The visit log (`visit`, never pruned)

- One row per board load, claim and save attempt: device, `who` (the device's name then), `board`
  (whose board), IP / country (`CF-Connecting-IP` / `CF-IPCountry` when the socket is loopback;
  log only, never access), browser, status, rev, and for a save what moved.
- Device `before-logging`: revs 2-149 backfilled from `snapshot` (no device or address exists).
- Read it: `py -3.11 -m folio visitors [--saves]`; who holds which name: `folio people`.
