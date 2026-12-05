# Folio

A book tier list you can drag around on your phone. Import a list of titles, Folio pulls the covers
from Apple Books (Open Library and Google Books as fallbacks), and you sort them into S to D tiers. Every move is
saved to a local SQLite database.

Python 3.11, standard library only. No build step.

## Run it

```
py -3.11 -m folio import my-books.txt           # dry run: shows how each line was read
py -3.11 -m folio import my-books.txt --apply   # adds them and fetches covers
py -3.11 -m folio serve                         # http://127.0.0.1:5008
```

One book per line: `Title | Author` (also `Title by Author`, `Title - Author`, or just `Title`).

## Who can change the board

Anyone who can reach the site can look. Only devices on your Tailscale network can move books: the
server binds to loopback and your Tailscale address and lets saves through from `100.64.0.0/10`
only. Every page open and save is logged with the browser's own random id, IP, country and browser:
`py -3.11 -m folio visitors --saves`.

To publish it, copy `ops/cloudflared-config.example.yml` to `ops/cloudflared-config.yml` and fill
in your tunnel. `ops/windows/` holds a watchdog and its scheduled-task installer.

## On a phone

Tier rows scroll sideways; the unranked tray scrolls up and down. To pick a book up, swipe it the
other way (up or down in a tier, sideways in the tray) or press and hold it, then drop it anywhere. Tap a cover to see its title and author; tap again to hide.
