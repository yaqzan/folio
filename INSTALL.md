# Installing Folio

Written so that a coding agent can follow it from top to bottom, and a person can too. Each step ends with a check. Don't
go on until it passes.

**If you are an agent, first:**

- Work in the folder you cloned. Book lists belong in `data/`, and everything else personal lands in `folio/state/`.
  Both are gitignored. Don't put names or book lists in tracked files.
- `AGENTS.md` is for changing the code. Parts of it describe the author's own computer, so don't run its commands here.
- **Ask user** marks a step that needs their choice, their account or their hands. Do the rest without asking.
- Don't pick a name on the page yourself after step 2. A name stays with the browser that picked it.
- Never change the address the server listens on (127.0.0.1), and don't publish it without going through step 4.

Commands are written for Windows, where `py -3.11` starts Python 3.11 through the Python launcher. On macOS or Linux, or if
`py` isn't found, use `python3` or `python` in its place, whichever is version 3.11 or newer.

Steps 1 to 3 give a working list on this computer. The rest are optional.

## 1. Check what's there

| need | check | if it's missing |
|---|---|---|
| Python 3.11 or newer | `py -3.11 --version`, or `python3 --version` elsewhere | https://www.python.org/downloads/ |
| Git | `git --version` | https://git-scm.com/downloads |

With a newer Python and no 3.11, `py -3` works in place of `py -3.11`. Folio is plain Python, but it has only been run on
Windows. The watchdog in step 5 is for Windows only.

**Check:** both commands print a version, and Python's is 3.11 or higher.

## 2. Install and try it on sample books

```powershell
git clone https://github.com/yaqzan/folio
cd folio
py -3.11 -m unittest discover -s tests -t .
```

Create `data/sample.txt` with these four lines:

```text
The Hobbit | J.R.R. Tolkien
Dune by Frank Herbert
Frankenstein - Mary Shelley
Beloved | Toni Morrison
```

Then:

```powershell
py -3.11 -m folio people add Sample
py -3.11 -m folio import data/sample.txt --person Sample --apply
py -3.11 -m folio serve
```

The last command keeps running: that is the server. Leave it open, or start it in the background.

**Check:** the tests end in `OK`. The import ends with `looked up 4, found 4, missing 0`. If fewer were found, a cover
service didn't answer, and those books show their title instead. http://127.0.0.1:5008/api/health answers
`{"ok": true, "version": "0.1.0", "books": 4, "people": 1}`.

Port 5008 taken? Set `FOLIO_PORT` before `serve`: `$env:FOLIO_PORT = '5018'` in PowerShell, or
`FOLIO_PORT=5018 python3 -m folio serve` in bash.

Open http://127.0.0.1:5008 to try dragging. Picking Sample here is fine, because the next step clears it.

## 3. Make it yours

Run `py -3.11 -m folio people`. It must list only Sample. If it lists anyone else, this is an install that is already in
use: stop and **ask user**. Otherwise stop the server and delete the `folio/state` folder. Never delete it after this step.

**Ask user** for the names of the people who will have a list, and for each person's books. Save each list as a UTF-8 text
file in `data/`, one book per line, as `Title | Author`. Fix obvious misspellings, because the cover lookup needs the
right title, and tell the user what you changed.

```powershell
py -3.11 -m folio people add Ana Ben
py -3.11 -m folio import data/ana.txt --person Ana
```

Spell names the way they should appear. Put a name with a space in quotes, and don't use `Compare`, which is a page. To fix
a name later, run `py -3.11 -m folio people rename Ana Anna --apply`. `people remove Ana --apply` takes someone out.

The import is a dry run: it prints how it read every line. Look for titles cut at the word "by" or at a dash, and rewrite
those lines with `|`. When it looks right, add them and start the server:

```powershell
py -3.11 -m folio import data/ana.txt --person Ana --apply
py -3.11 -m folio serve
```

A long list can take several minutes, since the cover services only allow so many lookups a minute.

**Check:** `py -3.11 -m folio people` lists everyone with the right number of books, for example `0/40  ranked` and
`not picked yet`.

**Ask user** to open http://127.0.0.1:5008 and pick their own name only if this browser is the one they'll keep using. If
they want to rank from a phone, they choose **Just looking** here and pick their name on the phone after step 4.

If covers are missing, wait a few hours and run `py -3.11 -m folio covers --retry`. `py -3.11 -m folio show --person Ana`
marks the books that have none, and `py -3.11 -m folio cover <id> <image address>` sets one by hand.

## 4. Optional: publish it, so phones can use it

This puts Folio on the open internet. **Ask user** first, and tell them all of this before they answer:

- There are no passwords. **Anyone who can open the page can claim any name nobody has picked yet.**
- **The first phone or browser to pick a name keeps it.** Only that one can change the list. Someone who clears their
  cookies or changes phones is locked out of their own name until it is released on this computer.
- Anyone who can open the page can read every list and see everyone's name.
- **Every visit is logged and never deleted**: the time, a device id, the IP address, the country and the browser. The
  page doesn't say so, so the user should tell the people they invite.

To limit who can open the page at all, they can put a login in front of it, such as Cloudflare Access.

It needs a domain on Cloudflare and `cloudflared`, which on Windows is `winget install Cloudflare.cloudflared`. If the
user says yes:

1. **Ask user** to run `cloudflared tunnel login` and approve it in their browser.
2. `cloudflared tunnel create folio`. It prints the tunnel's id and where it saved the credentials file.
3. Copy `ops/cloudflared-config.example.yml` to `ops/cloudflared-config.yml`. Fill in the tunnel id, the path to the
   credentials file, and the name the user wants, such as `books.example.com`. Change the port too if you changed it.
4. `cloudflared tunnel --config ops/cloudflared-config.yml route dns <tunnel-id> books.example.com`
5. With the server running: `cloudflared tunnel --config ops/cloudflared-config.yml run folio`. This keeps running too.

**Check:** `https://books.example.com/api/health` answers with `"ok": true` and the right number of people.

**Ask user** to have everyone open the page and pick their name straight away, so no free name is left for a stranger.
Then run `py -3.11 -m folio people`. Every name should say `locked to`, and the times should match when each person
picked theirs. If the wrong person took one, free it and try again:

```powershell
py -3.11 -m folio people release Ana --apply
```

`py -3.11 -m folio visitors` shows everyone who has opened a list. Later on, add a new name only when that person is ready
to pick it.

## 5. Optional: keep it running (Windows)

This registers a scheduled task, "Folio Watchdog", that runs at logon and every five minutes. It starts the server when it
is down, and the tunnel too if `ops/cloudflared-config.yml` exists. **Ask user** first.

```powershell
powershell -ExecutionPolicy Bypass -File ops\windows\install-tasks.ps1
```

It runs `python`, so `python --version` must say 3.11 or newer. If it doesn't, add `-Python <full path to python.exe>`. If
the server uses another port, add `-Port 5018`, and the watchdog checks and starts it there.

**Check:** stop the server, wait six minutes, and http://127.0.0.1:5008/api/health answers again.
`ops\windows\logs\watchdog.log` says what it did.

## Updating

```powershell
git pull
```

Restart the server. The database updates itself, and `folio/state/` and `data/` are left alone.

## Removing it

1. If you did step 5: `schtasks /delete /tn "Folio Watchdog" /f`
2. If you did step 4: stop the tunnel, `cloudflared tunnel delete folio`, and **ask user** to remove its DNS record in the
   Cloudflare dashboard.
3. Stop the server and delete the folder. **Ask user** first: `folio/state/` holds everyone's rankings, and there is no
   other copy.
