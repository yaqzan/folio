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

Add the people first (`py -3.11 -m folio people add Ana Ben`), then give each their list
(`py -3.11 -m folio import ana.txt --person Ana --apply`). On a phone's first visit it asks who you
are; the name picked is locked to that phone (a long-lived cookie) and taken names are greyed out.
Everyone can look at everyone's list from the menu; only your own phone can change yours. Every
page open and save is logged with the device, IP, country and browser: `py -3.11 -m folio visitors --saves`.

To publish it, copy `ops/cloudflared-config.example.yml` to `ops/cloudflared-config.yml` and fill
in your tunnel. `ops/windows/` holds a watchdog and its scheduled-task installer.

## On a phone

Tier rows scroll sideways; the unranked tray scrolls up and down. Swipe a tray book sideways to
pick it up. A book already in a tier moves only after you hold it for half a second. Tap a tier's letter
to open it and see all its books at once. On your own list, the search bar at the bottom suggests
books as you type; tap one to add it to your tray. Compare, in the menu, lists every book two or more people
have, with each person's tier as a coloured pill. It shows only books two or more people have ranked;
untick "Ranked only" to include ones still in someone's tray. Tap a cover to see its title and author; tap again to hide.
