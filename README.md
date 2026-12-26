# Folio

Folio is a book tier list for a small group. Each person gets their own list, drags the covers into tiers from S to D
on their phone or computer, and can look at everyone else's.

- **Start from a plain list of titles.** Folio reads a text file and finds the covers, from Apple Books first, then Open
  Library and Google Books.
- **Drag to rank.** The whole board fits one phone screen. It works with a mouse too, and every move is saved.
- **Add books as you go.** Type a title in the search bar on your own list and tap a suggestion.
- **Compare tastes.** One page lists the books two or more people have, with everyone's tier side by side.
- **Keep your list yours.** A name belongs to the first phone or browser that picks it, and only that one can change
  the list.

It needs Python 3.11 or newer and nothing else: no packages, accounts, API keys or build step. Using it from phones means
publishing it, which takes a domain on Cloudflare.

## Install

**Have an agent do it.** Give this to Claude Code, or any coding agent that can run commands on your computer:

```text
Install Folio from https://github.com/yaqzan/folio on this computer. Clone it, then follow
INSTALL.md from the top. Run the check at the end of each step, and stop to ask me where it says to.
```

**Or do it yourself.** Clone it, and save some titles in a new file, `data/books.txt`, one per line:

```powershell
git clone https://github.com/yaqzan/folio
cd folio
mkdir data
notepad data\books.txt
```

Then add yourself, import the list and start the site:

```powershell
py -3.11 -m folio people add Ana
py -3.11 -m folio import data/books.txt --person Ana --apply
py -3.11 -m folio serve                                        # http://127.0.0.1:5008
```

`py` is the Python launcher for Windows. On macOS or Linux, write `python3` in place of `py -3.11`.

[INSTALL.md](INSTALL.md) has the rest: trying it on sample books first, phones, and keeping it running.

## Before you share it

Folio has no passwords. If you put it on the internet, know this first:

- **Anyone who can open the page can claim a free name.** The first phone or browser to pick a name keeps it until you
  release it on the computer running Folio.
- **Anyone who can open the page can read every list**, along with the names on them.
- **Every visit is logged for good**: the time, a device id, the IP address, the country and the browser. The page
  doesn't tell visitors, so tell the people you invite.

## Using it

**On a phone.** Tier rows scroll sideways and the unranked tray scrolls up and down. Swipe a tray book sideways to pick
it up. A book already in a tier moves after you hold it for half a second. Tap a tier's letter to open it and see all its
books. Tap a cover for its title and author, and again to hide them. The menu has everyone else's lists and Compare, where
unticking "Ranked only" adds books still waiting in someone's tray.

**On the computer running it.** These follow `py -3.11 -m folio`:

| command | what it does |
|---|---|
| `people` | who exists, how much each has ranked, and which names are taken |
| `people add Ana Ben` | adds people, each with an empty list |
| `people release Ana --apply` | frees a name after a lost or reset phone; the list is kept |
| `people rename Ana Anna --apply` | changes a name; the list and the phone that picked it stay |
| `people remove Ana --apply` | deletes a person and their list, after saving a copy in `folio/state/removed/` |
| `import FILE --person Ana --apply` | adds books to Ana's tray and leaves what she already ranked alone |
| `remove FILE --person Ana --apply` | takes books off Ana's list |
| `show --person Ana` | prints a list, with each book's id |
| `covers --retry` | looks again for covers that weren't found |
| `cover ID URL` | sets one book's cover by hand, from an image address |
| `visitors --saves` | every device seen, and every change it made |
| `serve` | runs the site |

`import`, `remove` and the last three `people` commands only show what they would do until you add `--apply`.

A book list has one book per line: `Title | Author`. `Title by Author`, `Title - Author` and a bare `Title` work too. Use
the `|` form when the title itself contains "by" or a dash.

## Your data

| where | what's in it |
|---|---|
| `folio/state/` | the database (people, books, tiers, the last 5,000 saved boards, the visit log) and the covers |
| `data/` | a place for your book lists |
| `ops/cloudflared-config.yml` | your tunnel, if you have one |

All of it is gitignored, and updating never touches it. Looking up a cover or typing in the search bar sends the title and
author to Apple Books, and to Open Library or Google Books when Apple has no answer.

## Settings

Both are optional environment variables:

| name | what it does |
|---|---|
| `FOLIO_PORT` | the port, 5008 unless you set it |
| `FOLIO_STATE` | a different folder for the database and covers |

The server listens on 127.0.0.1 only, so nothing else on your network can reach it directly.

## Layout

```text
folio/        the Python package: commands, server, database, cover lookup
web/          the page (plain HTML, CSS and JavaScript)
ops/          an example tunnel config, and the Windows watchdog
tests/        py -3.11 -m unittest discover -s tests -t .
```

I build this with coding agents. [AGENTS.md](AGENTS.md) is where they start, and the docs in `.claude/` are the project's
memory.

## License

MIT
