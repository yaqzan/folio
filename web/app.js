"use strict";
// Folio: each person ranks their own books. A device picks who it is once (the server locks the name
// to it); after that it opens on that person's board, which only it can change. The menu opens
// anyone else's board to look at.
//
// On your own board, on a phone:
//   tier row: sideways swipe scrolls it; hold a book 0.5 s to pick it up, then drag it anywhere
//   tray:     up/down swipe scrolls it; a sideways swipe (or a short hold) picks a book up
//   tap a book: its title and author over the cover; tap again to hide
//   tap a tier label: open that tier to show all its books at once; tap again to close
//   search bar (your board): type a title or author, tap a suggestion to add it to your tray
// The menu's Compare page (#compare) lists every book two or more people have, with each reader's tier.
// The mouse drags after a small move; the wheel scrolls a tier row sideways.
// Every change PUTs the whole layout with the revision it was made against (see store.save_layout).

const $ = (id) => document.getElementById(id);
const tiersEl = $("tiers"), poolEl = $("pool"), statusEl = $("status");
const HOLD_TIER_MS = 500, HOLD_POOL_MS = 260, MOUSE_SLOP = 5, TOUCH_SLOP = 8, EDGE = 44, SCROLL_STEP = 9;

let me = null, people = [], viewing = null, editable = false;
let board = null, rev = 0, byId = new Map();
let openTier = null;           // the tier id shown expanded, or null
const shown = new Set();       // books showing their title overlay (kept across re-renders)
let saving = false, pending = false, retryMs = 0, retryTimer = 0;
let edits = 0, savedEdits = 0;  // local changes made / confirmed saved; unequal = unsaved work on screen
let loads = 0;                 // bumped on every board load: a save answer from before a load is stale
let saveDone = Promise.resolve();
let adding = false;            // a book is being added: no drags until the board reloads

// ---- who am I -------------------------------------------------------------------------------
async function api(path, opts = {}) {
  const r = await fetch(path, { cache: "no-store", ...opts });
  const body = await r.json().catch(() => ({}));
  return { r, body };
}

async function loadMe() {
  const { r, body } = await api("/api/me");
  if (!r.ok) throw new Error(r.status);
  me = body.me; people = body.people;
}

function showPicker() {
  const names = $("names");
  names.replaceChildren(...people.map((p) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = p.name;
    b.disabled = p.claimed;
    b.addEventListener("click", () => pick(p.name));
    return b;
  }));
  $("picker").hidden = false;
}

async function pick(name) {
  if (!confirm(`You're ${name}? This phone will be ${name} from now on.`)) return;
  const { r, body } = await api("/api/claim", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }),
  });
  if (!r.ok) {
    people = body.people || people;
    alert(body.error || "Could not pick that name");
    showPicker();
    return;
  }
  me = body.me;
  $("picker").hidden = true;
  go(me);
}

$("justLook").addEventListener("click", () => {
  sessionStorage.setItem("folio-just-looking", "1");
  $("picker").hidden = true;
  go(viewing || people[0]?.name);
});

// ---- menu -----------------------------------------------------------------------------------
const COMPARE = "compare";

function renderMenu() {
  const menu = $("menu");
  const cmp = document.createElement("a");
  cmp.href = `#${COMPARE}`;
  cmp.textContent = "Compare";
  if (viewing === COMPARE) cmp.className = "current";
  const items = [cmp, document.createElement("hr"), ...people.map((p) => {
    const a = document.createElement("a");
    a.href = `#${encodeURIComponent(p.name)}`;
    a.textContent = p.name;
    if (p.name === me) { const s = document.createElement("small"); s.textContent = "you"; a.append(s); }
    if (p.name === viewing) a.className = "current";
    return a;
  })];
  if (!me) {
    const hr = document.createElement("hr");
    const a = document.createElement("a");
    a.href = "#"; a.textContent = "Who are you?";
    a.addEventListener("click", (e) => { e.preventDefault(); closeMenu(); loadMe().then(showPicker); });
    items.push(hr, a);
  }
  menu.replaceChildren(...items);
}
function closeMenu() { $("menu").hidden = true; $("menuBtn").setAttribute("aria-expanded", "false"); }
$("menuBtn").addEventListener("click", (e) => {
  e.stopPropagation();
  const open = $("menu").hidden;
  if (open) renderMenu();
  $("menu").hidden = !open;
  $("menuBtn").setAttribute("aria-expanded", String(open));
});
document.addEventListener("click", (e) => { if (!e.target.closest("#menu, #menuBtn")) closeMenu(); });
$("menu").addEventListener("click", (e) => { if (e.target.closest("a")) closeMenu(); });
window.addEventListener("hashchange", () => go(decodeURIComponent(location.hash.slice(1))));

// Leaving your own board waits for its saves; if they can't land (offline), you stay on it.
async function settle() {
  for (let i = 0; i < 40 && (saving || pending || dirty()); i++) {
    if (!saving && dirty()) save();
    await Promise.race([saveDone, new Promise((r) => setTimeout(r, 250))]);
  }
  return !(saving || pending || dirty());
}

async function go(name) {
  if (!name || !(name === COMPARE || people.some((p) => p.name === name))) return;
  if (viewing && viewing !== name && editable && !(await settle())) {
    setStatus("Not saved yet, stay here a moment", true);
    location.hash = encodeURIComponent(viewing);
    return;
  }
  if (decodeURIComponent(location.hash.slice(1)) !== name) { location.hash = encodeURIComponent(name); return; }
  if (name === viewing && (saving || pending || dirty())) return;  // bounced back: keep the unsaved board
  if (name !== viewing) { openTier = null; shown.clear(); }
  viewing = name;
  document.body.classList.toggle("comparing", name === COMPARE);
  $("compare").hidden = name !== COMPARE;
  if (name === COMPARE) {
    editable = false;
    document.body.classList.remove("has-search");
    setStatus("");
    loadCompare().catch(() => setStatus("Could not load", true));
    return;
  }
  fetchBoard(true).catch(() => setStatus("Could not load the board", true));
}

// ---- compare --------------------------------------------------------------------------------
async function loadCompare() {
  const { r, body } = await api("/api/compare");
  if (!r.ok || viewing !== COMPARE) return;
  compareData = body;
  $("title").textContent = "Shared books";
  document.title = "Compare - Folio";
  renderCompare();
}

// "Ranked only" (on by default) drops tray entries, so a book shows only once two people have
// placed it in a tier; the order is recomputed the way store.compare does it.
let compareData = null;
$("rankedOnly").addEventListener("change", () => { if (compareData) renderCompare(); });

function renderCompare() {
  const body = compareData;
  const rankedOnly = $("rankedOnly").checked;
  const color = Object.fromEntries(body.tiers.map((t) => [t.id, t.color]));
  const label = Object.fromEntries(body.tiers.map((t) => [t.id, t.label]));
  const order = Object.fromEntries(body.tiers.map((t, n) => [t.id, n]));
  let books = body.books;
  if (rankedOnly) {
    const spread = (b) => {
      const r = b.ranks.map((x) => order[x.tier]);
      return r.length >= 2 ? Math.max(...r) - Math.min(...r) : -1;
    };
    books = books.map((b) => ({ ...b, ranks: b.ranks.filter((x) => x.tier) }))
      .filter((b) => b.ranks.length >= 2)
      .sort((a, b) => b.ranks.length - a.ranks.length || spread(b) - spread(a)
        || a.title.toLowerCase().localeCompare(b.title.toLowerCase()));
  }
  $("compareNote").textContent = books.length
    ? `${books.length} book${books.length === 1 ? "" : "s"} ${rankedOnly ? "ranked by two or more people" : "on two or more lists"}`
    : rankedOnly ? "No book is ranked by two people yet." : "No book is on two lists yet.";
  $("compareList").replaceChildren(...books.map((b) => {
    const li = document.createElement("li");
    let pic;
    if (b.cover) { pic = document.createElement("img"); pic.src = b.cover; pic.alt = ""; pic.loading = "lazy"; pic.className = "cover"; }
    else { pic = document.createElement("div"); pic.className = "cover"; }
    const what = document.createElement("div");
    what.className = "what";
    const t = document.createElement("div"); t.className = "title"; t.textContent = b.title;
    const a = document.createElement("div"); a.className = "author"; a.textContent = b.author;
    const pills = document.createElement("div");
    pills.className = "pills";
    pills.style.gridTemplateRows = `repeat(${Math.min(b.ranks.length, 3)}, auto)`;
    for (const x of b.ranks) {
      const p = document.createElement("span");
      p.className = "pill" + (x.tier ? "" : " unranked") + (x.person === body.me ? " me" : "");
      if (x.tier) p.style.background = color[x.tier];
      const tier = document.createElement("b");
      tier.textContent = x.tier ? label[x.tier] : "-";
      p.append(tier, x.person);
      p.title = x.tier ? `${x.person}: ${label[x.tier]}` : `${x.person}: not ranked yet`;
      pills.append(p);
    }
    what.append(t, a);
    li.append(pic, what, pills);
    return li;
  }));
}

// ---- render ---------------------------------------------------------------------------------
function bookEl(b) {
  const el = document.createElement("div");
  el.className = "book";
  el.dataset.id = b.id;
  el.title = b.author ? `${b.title} by ${b.author}` : b.title;
  if (b.cover) {
    const img = document.createElement("img");
    img.src = b.cover; img.alt = b.title; img.loading = "lazy"; img.draggable = false;
    el.append(img);
  } else {
    el.classList.add("no-cover");
  }
  // Title and author: always shown on a book without a cover, toggled by a tap on one with a cover.
  const t = document.createElement("div");
  t.className = "text";
  t.textContent = b.title;
  if (b.author) { const s = document.createElement("small"); s.textContent = b.author; t.append(s); }
  el.append(t);
  if (shown.has(b.id)) el.classList.add("show-info");
  return el;
}

function containers() { return [...document.querySelectorAll(".books[data-tier]")]; }

function render() {
  // Rebuilding the rows would snap every row back to its start, so keep each one's scroll.
  const scroll = Object.fromEntries(containers().map((c) => [c.dataset.tier, [c.scrollLeft, c.scrollTop]]));
  tiersEl.replaceChildren();
  for (const t of board.tiers) {
    const row = document.createElement("div");
    row.className = "tier";
    row.dataset.tier = t.id;
    const label = document.createElement("div");
    label.className = "label";
    label.style.background = t.color;
    label.textContent = t.label;
    const books = document.createElement("div");
    books.className = "books";
    books.dataset.tier = t.id;
    books.append(...t.books.map(bookEl));
    const count = document.createElement("div");
    count.className = "count";
    row.append(label, books, count);
    tiersEl.append(row);
  }
  poolEl.replaceChildren(...board.pool.map(bookEl));
  for (const c of containers()) [c.scrollLeft, c.scrollTop] = scroll[c.dataset.tier] || [0, 0];
  $("title").textContent = `${viewing}'s books`;
  document.title = `${viewing} - Folio`;
  $("empty").hidden = byId.size > 0;
  $("tray").hidden = !editable && board.pool.length === 0;
  $("search").hidden = !editable;
  document.body.classList.toggle("has-search", editable);
  layoutTiers();
}

function counts() {
  $("poolCount").textContent = `(${poolEl.children.length})`;
  for (const row of tiersEl.children) {
    const n = row.querySelector(".books").children.length;
    row.querySelector(".count").textContent = n === 1 ? "1 book" : `${n} books`;
  }
}

function load(b) {
  loads++;
  board = b; rev = b.rev; me = b.me; editable = !!b.editable;
  byId = new Map([...b.tiers.flatMap((t) => t.books), ...b.pool].map((x) => [x.id, x]));
  render();
}

const dirty = () => edits !== savedEdits;

// force: take the server's board even over unsaved local moves (a new person, a 409 or a refused save).
async function fetchBoard(force = false) {
  if (viewing === COMPARE) return loadCompare();
  const before = edits, person = viewing;
  const { r, body } = await api(`/api/board?person=${encodeURIComponent(person)}`);
  if (!r.ok) throw new Error(r.status);
  if (person !== viewing) return;
  if (!force && (edits !== before || dirty() || drag)) return;  // a local move happened meanwhile: keep it
  if (force) {
    savedEdits = edits; pending = false; clearTimeout(retryTimer);
    if (drag) endDrag(false);  // the board under the finger is being replaced: drop the drag
    setStatus("");
  }
  load(body);
}

// ---- open tier ------------------------------------------------------------------------------
// Tapping a tier's letter opens it just enough to show all its books wrapped onto lines, at full
// size. A tier whose books fit on one line doesn't open. If the open tier doesn't fit beside the
// other tiers at full height, they shrink to strips; only if it still doesn't fit do its covers shrink.
const STRIP = 30;

function bookSize() {
  // The normal cover size, from a probe styled like a tier-row book.
  const probe = document.createElement("div");
  probe.className = "book";
  probe.style.visibility = "hidden";
  probe.style.position = "absolute";
  document.body.append(probe);
  const r = probe.getBoundingClientRect();
  probe.remove();
  return { w: r.width || 60, h: r.height || 90 };
}

function layoutTiers() {
  counts();
  fitOpenTier();
}

// Lines of books (and the resulting height) a tier needs at cover width w.
function measure(c, w, h) {
  const cs = getComputedStyle(c);
  const gap = parseFloat(cs.columnGap) || 4;
  const padX = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight);
  const padY = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
  const cols = Math.max(1, Math.floor((c.clientWidth - padX + gap) / (w + gap)));
  const lines = Math.ceil(Math.max(c.children.length, 1) / cols);
  return { lines, height: lines * (h + gap) - gap + padY };
}

function fitOpenTier() {
  const rows = [...tiersEl.children];
  for (const row of rows) {
    row.classList.remove("expanded", "collapsed");
    row.style.height = "";
    row.querySelector(".books").style.removeProperty("--bw");
    row.querySelector(".books").style.removeProperty("--bh");
  }
  const row = openTier && rows.find((r) => r.dataset.tier === openTier);
  if (!row) { openTier = null; return; }
  const c = row.querySelector(".books");
  const { w, h } = bookSize();
  const full = measure(c, w, h);
  if (full.lines <= 1) { openTier = null; return; }  // nothing hidden: nothing to open

  // Room for the tiers: the screen minus the header and (on your own board) one line of tray.
  const tray = $("tray");
  const trayMin = tray.hidden ? 0 : Math.round(h * 0.6) + 30;  // tray head + a peek of its first line
  const room = document.body.clientHeight - document.querySelector(".top").offsetHeight - trayMin - 6;
  const rowGap = parseFloat(getComputedStyle(tiersEl).rowGap) || 3;
  const others = rows.length - 1;
  const normalRow = row.offsetHeight;  // still at its normal height here

  row.classList.add("expanded");
  let space = room - others * (normalRow + rowGap);
  if (full.height > space) {
    for (const r of rows) if (r !== row) r.classList.add("collapsed");
    space = room - others * (STRIP + rowGap);
  }
  let cw = w, ch = h, need = full.height;
  if (need > space) {  // even with the others as strips: shrink the covers until every book fits
    for (cw = Math.floor(w) - 1; cw > 14; cw--) {
      ch = Math.floor(cw * 1.5);
      need = measure(c, cw, ch).height;
      if (need <= space) break;
    }
  }
  c.style.setProperty("--bw", `${cw}px`);
  c.style.setProperty("--bh", `${ch}px`);
  row.style.height = `${Math.ceil(Math.min(need, Math.max(space, need)))}px`;
}
window.addEventListener("resize", fitOpenTier);

function toggleTier(id) {
  openTier = openTier === id ? null : id;
  layoutTiers();
}

// ---- layout <-> DOM -------------------------------------------------------------------------
function layoutFromDom() {
  const lay = {};
  for (const c of containers()) lay[c.dataset.tier] = [...c.children].map((e) => Number(e.dataset.id));
  return lay;
}

function changed() {
  // The DOM already shows the move; record it in the model without re-rendering (keeps scroll).
  edits++;
  const lay = layoutFromDom();
  for (const t of board.tiers) t.books = lay[t.id].map((id) => byId.get(id));
  board.pool = lay.pool.map((id) => byId.get(id));
  counts();
  fitOpenTier();
  save();
}

// ---- saving ---------------------------------------------------------------------------------
function setStatus(text, bad = false) {
  statusEl.textContent = text;
  statusEl.classList.toggle("bad", bad);
}

async function save() {
  if (!editable) return;
  if (saving) { pending = true; return; }
  saving = true; pending = false;
  clearTimeout(retryTimer);
  const sending = edits, person = viewing, gen = loads;
  let finished;
  saveDone = new Promise((r) => { finished = r; });
  setStatus("Saving...");
  try {
    const { r, body } = await api(`/api/board?person=${encodeURIComponent(person)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rev, layout: layoutFromDom() }),
    });
    if (r.status === 409) {
      await fetchBoard(true);
      setStatus("Changed on another device, reloaded", true);
    } else if (!r.ok) {
      await fetchBoard(true);
      setStatus(`Not saved (${body.error || r.status})`, true);
    } else if (gen === loads && person === viewing) {  // ignore an answer for a board since reloaded
      rev = body.rev; retryMs = 0; savedEdits = sending;
      setStatus(dirty() ? "Saving..." : "Saved");
    }
  } catch {
    retryMs = Math.min((retryMs || 1000) * 2, 30000);
    setStatus(`Offline, retrying in ${Math.round(retryMs / 1000)}s`, true);
    retryTimer = setTimeout(() => { if (!saving) save(); }, retryMs);
  } finally {
    saving = false;
    finished();
    if (pending) save();
  }
}

// ---- tap: title overlay ---------------------------------------------------------------------
function toggleInfo(id) {
  if (shown.has(id)) shown.delete(id); else shown.add(id);
  const el = document.querySelector(`.book[data-id="${id}"]`);
  if (el) el.classList.toggle("show-info", shown.has(id));
}

function containerAt(x, y) {
  const hit = document.elementFromPoint(x, y);
  if (!hit) return null;
  const row = hit.closest(".tier, .tray");
  return row ? row.querySelector(".books") : null;
}

// ---- drag -----------------------------------------------------------------------------------
let press = null;   // {el, id, x0, y0, touch, inPool, timer, moved}
let drag = null;    // {el, ghost, dx, dy, x, y, raf, id, before, touchLive}

function wrapped(container) {
  return container === poolEl || container.closest(".tier.expanded") != null;
}

function insertAt(container, x, y, el) {
  // A one-line tier row: only x counts. The tray and an open tier wrap into lines, so a book comes
  // after the pointer when it is on a lower line, or on the same line and right of the pointer.
  const lines = wrapped(container);
  for (const c of container.children) {
    if (c === el) continue;
    const r = c.getBoundingClientRect();
    if (!r.width) break;  // a closed tier strip: drop at its end
    const after = lines ? (y < r.top || (y <= r.bottom && x < r.left + r.width / 2)) : x < r.left + r.width / 2;
    if (after) {
      if (c.previousElementSibling !== el) container.insertBefore(el, c);
      return;
    }
  }
  if (container.lastElementChild !== el) container.append(el);
}

function startDrag(x, y) {
  const el = press.el, r = el.getBoundingClientRect();
  el.classList.remove("arming");
  const ghost = el.cloneNode(true);
  ghost.classList.add("ghost");
  ghost.style.width = `${r.width}px`; ghost.style.height = `${r.height}px`;
  document.body.append(ghost);
  el.classList.add("placeholder");
  document.body.classList.add("dragging");
  drag = { el, ghost, dx: press.x0 - r.left, dy: press.y0 - r.top, x, y, raf: 0,
           id: press.id, before: JSON.stringify(layoutFromDom()), touchLive: false };
  clearTimeout(press.timer);
  if (press.touch && navigator.vibrate) navigator.vibrate(10);
  moveDrag(x, y);
  drag.raf = requestAnimationFrame(autoScroll);
}

function moveDrag(x, y) {
  drag.x = x; drag.y = y;
  drag.ghost.style.transform = `translate(${x - drag.dx}px, ${y - drag.dy}px) scale(1.08)`;
  const c = containerAt(x, y);
  if (c) insertAt(c, x, y, drag.el);
}

function autoScroll() {
  // Held near the end of a row (or the top/bottom of the tray), it scrolls so a far spot can be reached.
  if (!drag) return;
  const c = containerAt(drag.x, drag.y);
  if (c && !c.closest(".tier.expanded, .tier.collapsed")) {
    const r = c.getBoundingClientRect();
    if (c === poolEl) {
      if (drag.y < r.top + EDGE / 2) c.scrollTop -= SCROLL_STEP;
      else if (drag.y > r.bottom - EDGE) c.scrollTop += SCROLL_STEP;
    } else if (drag.x < r.left + EDGE) c.scrollLeft -= SCROLL_STEP;
    else if (drag.x > r.right - EDGE) c.scrollLeft += SCROLL_STEP;
    moveDrag(drag.x, drag.y);
  }
  drag.raf = requestAnimationFrame(autoScroll);
}

function endDrag(commit) {
  cancelAnimationFrame(drag.raf);
  drag.ghost.remove();
  drag.el.classList.remove("placeholder");
  document.body.classList.remove("dragging");
  const { id, before } = drag;
  drag = null;
  if (!commit) { render(); return; }
  if (JSON.stringify(layoutFromDom()) !== before) changed();
  else toggleInfo(id);  // picked up and put back where it was: a slow tap
}

function clearPress() {
  if (press) { clearTimeout(press.timer); press.el.classList.remove("arming"); }
  press = null;
}

document.addEventListener("pointerdown", (e) => {
  const label = e.target.closest(".tier .label");
  if (label) { if (!drag) toggleTier(label.parentElement.dataset.tier); return; }
  const el = e.target.closest(".book");
  if (!el || drag || adding || (e.pointerType === "mouse" && e.button !== 0)) return;
  const touch = e.pointerType !== "mouse", inPool = el.parentElement === poolEl;
  press = { el, id: Number(el.dataset.id), x0: e.clientX, y0: e.clientY, touch, inPool, timer: 0, moved: false };
  if (touch && editable) {
    if (!inPool) el.classList.add("arming");
    press.timer = setTimeout(() => { if (press && !press.moved) startDrag(press.x0, press.y0); },
                             inPool ? HOLD_POOL_MS : HOLD_TIER_MS);
  }
});

function pointerMove(x, y) {
  if (drag) { moveDrag(x, y); return; }
  if (!press) return;
  const dx = Math.abs(x - press.x0), dy = Math.abs(y - press.y0);
  if (!editable) { if (Math.hypot(dx, dy) > TOUCH_SLOP) { press.moved = true; clearPress(); } return; }
  if (!press.touch) { if (Math.hypot(dx, dy) > MOUSE_SLOP) startDrag(x, y); return; }
  if (press.inPool) {
    if (dx > TOUCH_SLOP && dx > dy) startDrag(x, y);                  // sideways: pick it up
    else if (dy > TOUCH_SLOP) { press.moved = true; clearPress(); }   // up/down: the tray scrolls
  } else if (Math.hypot(dx, dy) > TOUCH_SLOP) {
    press.moved = true; clearPress();                                // a placed book moves only after the hold
  }
}

function pointerUp() {
  if (drag) { clearPress(); endDrag(true); return; }
  if (press && !press.moved) toggleInfo(press.id);
  clearPress();
}

document.addEventListener("pointermove", (e) => pointerMove(e.clientX, e.clientY));
document.addEventListener("pointerup", pointerUp);
document.addEventListener("pointercancel", () => {
  // The browser took the gesture (a scroll): put the book back, no save, no overlay.
  // Mid-drag on touch with touch events flowing, those carry on instead.
  if (drag && !drag.touchLive) endDrag(false);
  else if (!drag) clearPress();
});

// Once a touch drag has started, own the gesture: no scrolling, and follow the finger via touch
// events in case the browser has already cancelled the pointer stream.
document.addEventListener("touchmove", (e) => {
  if (!drag) return;
  if (e.cancelable) e.preventDefault();
  drag.touchLive = true;
  const t = e.touches[0];
  moveDrag(t.clientX, t.clientY);
}, { passive: false });
document.addEventListener("touchend", () => { if (drag && drag.touchLive) { clearPress(); endDrag(true); } });
document.addEventListener("contextmenu", (e) => { if (e.target.closest(".book")) e.preventDefault(); });
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { if (drag) endDrag(false); closeMenu(); }
});

// A mouse wheel scrolls the tier row under it sideways (the tray scrolls up and down by itself).
document.addEventListener("wheel", (e) => {
  const c = e.target.closest(".books");
  if (!c || c === poolEl || c.closest(".tier.expanded") || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
  c.scrollLeft += e.deltaY;
  e.preventDefault();
}, { passive: false });

// ---- add a book ----------------------------------------------------------------------------
let searchTimer = 0, searchAbort = null;
const resultsEl = $("results"), qEl = $("q");

function note(text) {
  const li = document.createElement("li");
  li.className = "note";
  li.textContent = text;
  resultsEl.replaceChildren(li);
  resultsEl.hidden = false;
}

async function runSearch() {
  const q = qEl.value.trim();
  if (q.length < 2) { resultsEl.hidden = true; return; }
  searchAbort?.abort();
  searchAbort = new AbortController();
  note("Searching...");
  try {
    const r = await fetch(`/api/search?q=${encodeURIComponent(q)}`, { signal: searchAbort.signal, cache: "no-store" });
    const body = await r.json();
    if (!r.ok) { note(body.error || "Search isn't answering"); return; }
    if (!body.results.length) { note("No books found"); return; }
    resultsEl.replaceChildren(...body.results.map(resultEl));
    resultsEl.hidden = false;
  } catch (e) {
    if (e.name !== "AbortError") note("Search isn't answering");
  }
}

function resultEl(b) {
  const li = document.createElement("li");
  if (b.mine) li.className = "mine";
  let pic;
  if (b.cover) { pic = document.createElement("img"); pic.src = b.cover; pic.alt = ""; pic.loading = "lazy"; }
  else { pic = document.createElement("div"); pic.className = "nocover"; }
  const what = document.createElement("div");
  what.className = "what";
  what.textContent = b.title;
  const sub = document.createElement("small");
  sub.textContent = [b.author, b.year].filter(Boolean).join(", ");
  what.append(sub);
  const tag = document.createElement("span");
  tag.className = "tag";
  tag.textContent = b.mine ? "On your list" : "Add";
  li.append(pic, what, tag);
  if (!b.mine) li.addEventListener("click", () => addBook(b, li, tag));
  return li;
}

async function addBook(b, li, tag) {
  if (li.dataset.busy || adding || drag) return;
  li.dataset.busy = "1";
  adding = true;
  tag.textContent = "Adding...";
  try {
    await addBookNow(b, li, tag);
  } finally {
    adding = false;
  }
}

async function addBookNow(b, li, tag) {
  if (!(await settle())) { tag.textContent = "Not saved yet"; delete li.dataset.busy; return; }
  const { r, body } = await api("/api/books", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: b.title, author: b.author || "" }),
  });
  if (!r.ok) { tag.textContent = body.error || "Couldn't add"; delete li.dataset.busy; return; }
  li.className = "mine";
  tag.textContent = body.added ? "Added" : "On your list";
  await fetchBoard(true);
  setStatus(body.added ? "Added" : "");
  if (body.added && !byId.get(body.id)?.cover) waitForCover(body.id);
}

// The server fetches a new book's cover in the background. Ask for it every 2 s (up to 40 s) and
// drop it into that one tile when it lands: no reload, so a drag or a scroll is never disturbed.
async function waitForCover(id) {
  for (let i = 0; i < 20; i++) {
    await new Promise((r) => setTimeout(r, 2000));
    const { r, body } = await api(`/api/book/${id}`).catch(() => ({ r: { ok: false } }));
    if (!r.ok || !body.cover) continue;
    const b = byId.get(id);
    if (b) b.cover = body.cover;
    for (const el of document.querySelectorAll(`.book[data-id="${id}"]`)) {
      if (el.querySelector("img")) continue;
      const img = document.createElement("img");
      img.src = body.cover; img.alt = b?.title || ""; img.draggable = false;
      el.classList.remove("no-cover");
      el.prepend(img);
    }
    return;
  }
}

qEl.addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(runSearch, 350); });
qEl.addEventListener("focus", () => { if (resultsEl.children.length && qEl.value.trim().length >= 2) resultsEl.hidden = false; });
$("search").addEventListener("submit", (e) => { e.preventDefault(); clearTimeout(searchTimer); runSearch(); });
document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#search")) resultsEl.hidden = true; });

// ---- boot -----------------------------------------------------------------------------------
(async () => {
  try { await loadMe(); } catch { setStatus("Could not load", true); return; }
  const wanted = decodeURIComponent(location.hash.slice(1));
  viewing = wanted === COMPARE || people.some((p) => p.name === wanted) ? wanted : me || people[0]?.name;
  if (!me && !sessionStorage.getItem("folio-just-looking")) showPicker();
  const target = viewing;
  viewing = null;
  go(target);
})();
// Pick up changes made on another device when this tab comes back.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && viewing && !drag && !saving && !dirty()) fetchBoard().catch(() => {});
});
