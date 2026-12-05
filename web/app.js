"use strict";
// Folio: drag books into tiers. Tier rows scroll sideways only; the tray scrolls up and down only.
// On a phone, a swipe along a container's scroll direction scrolls it, a swipe across it picks the
// book up:
//   tier row: sideways scrolls, up/down picks up      tray: up/down scrolls, sideways picks up
//   press and hold a book    -> pick it up too
//   tap a book               -> show its title and author over the cover; tap again to hide
// The mouse drags after a small move; the wheel scrolls a row sideways.
// Every change PUTs the whole layout with the revision it was made against (see store.save_layout).

const $ = (id) => document.getElementById(id);
const tiersEl = $("tiers"), poolEl = $("pool"), statusEl = $("status");
const LONG_PRESS_MS = 260, MOUSE_SLOP = 5, TOUCH_SLOP = 8, EDGE = 44, SCROLL_STEP = 9;

let board = null, rev = 0, authed = false, byId = new Map();

// This browser's own random id, sent with every board request so the server's visit log can tell
// devices apart. Not tied to anything else.
const DEVICE = (() => {
  try {
    let id = localStorage.getItem("folio-device");
    if (!id) { id = crypto.randomUUID(); localStorage.setItem("folio-device", id); }
    return id;
  } catch { return ""; }
})();
const HEADERS = DEVICE ? { "X-Folio-Device": DEVICE } : {};
const shown = new Set();       // books showing their title overlay (kept across re-renders)
let saving = false, pending = false, retryMs = 0, retryTimer = 0;
let edits = 0, savedEdits = 0;  // local changes made / confirmed saved; unequal = unsaved work on screen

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
    row.append(label, books);
    tiersEl.append(row);
  }
  poolEl.replaceChildren(...board.pool.map(bookEl));
  for (const c of containers()) [c.scrollLeft, c.scrollTop] = scroll[c.dataset.tier] || [0, 0];
  counts();
  $("empty").hidden = byId.size > 0;
  $("mode").hidden = authed;
}

function counts() {
  $("poolCount").textContent = `(${poolEl.children.length})`;
}

function load(b) {
  board = b; rev = b.rev; authed = !!b.authed;
  byId = new Map([...b.tiers.flatMap((t) => t.books), ...b.pool].map((x) => [x.id, x]));
  render();
}

const dirty = () => edits !== savedEdits;

// force: take the server's board even over unsaved local moves (only after a 409 or a refused save).
async function fetchBoard(force = false) {
  const before = edits;
  const r = await fetch("/api/board", { cache: "no-store", headers: HEADERS });
  if (!r.ok) throw new Error(r.status);
  const b = await r.json();
  if (!force && (edits !== before || dirty() || drag)) return;  // a local move happened meanwhile: keep it
  if (force) {
    savedEdits = edits; pending = false; clearTimeout(retryTimer);
    if (drag) endDrag(false);  // the board under the finger is being replaced: drop the drag
  }
  load(b);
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
  save();
}

// ---- saving ---------------------------------------------------------------------------------
function setStatus(text, bad = false) {
  statusEl.textContent = text;
  statusEl.classList.toggle("bad", bad);
}

async function save() {
  if (saving) { pending = true; return; }
  saving = true; pending = false;
  clearTimeout(retryTimer);
  const sending = edits;
  setStatus("Saving...");
  try {
    const r = await fetch("/api/board", {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...HEADERS },
      body: JSON.stringify({ rev, layout: layoutFromDom() }),
    });
    const body = await r.json().catch(() => ({}));
    if (r.status === 409) {
      await fetchBoard(true);
      setStatus("Changed on another device, reloaded", true);
    } else if (!r.ok) {
      await fetchBoard(true);
      setStatus(r.status === 403 ? "Read only here" : `Not saved (${body.error || r.status})`, true);
    } else {
      rev = body.rev; retryMs = 0; savedEdits = sending;
      setStatus(dirty() ? "Saving..." : "Saved");
    }
  } catch {
    retryMs = Math.min((retryMs || 1000) * 2, 30000);
    setStatus(`Offline, retrying in ${Math.round(retryMs / 1000)}s`, true);
    retryTimer = setTimeout(() => { if (!saving) save(); }, retryMs);
  } finally {
    saving = false;
    if (pending) save();
  }
}

// ---- tap: title overlay --------------------------------------------------------------------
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
let press = null;   // {el, id, x0, y0, touch, timer, moved}
let drag = null;    // {el, ghost, dx, dy, x, y, raf, id, before, touchLive}

function insertAt(container, x, y, el) {
  // Tier rows are one line: only x counts. The tray wraps into lines, so a book comes after the
  // pointer when it is on a lower line, or on the same line and right of the pointer.
  const wrapped = container === poolEl;
  for (const c of container.children) {
    if (c === el) continue;
    const r = c.getBoundingClientRect();
    const after = wrapped ? (y < r.top || (y <= r.bottom && x < r.left + r.width / 2)) : x < r.left + r.width / 2;
    if (after) {
      if (c.previousElementSibling !== el) container.insertBefore(el, c);
      return;
    }
  }
  if (container.lastElementChild !== el) container.append(el);
}

function startDrag(x, y) {
  const el = press.el, r = el.getBoundingClientRect();
  const ghost = el.cloneNode(true);
  ghost.classList.add("ghost");
  ghost.style.width = `${r.width}px`; ghost.style.height = `${r.height}px`;
  document.body.append(ghost);
  el.classList.add("placeholder");
  document.body.classList.add("dragging");
  drag = { el, ghost, dx: press.x0 - r.left, dy: press.y0 - r.top, x, y, raf: 0,
           id: press.id, before: JSON.stringify(layoutFromDom()), touchLive: false };
  clearTimeout(press.timer);
  if (press.touch && navigator.vibrate) navigator.vibrate(8);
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
  if (c) {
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
  if (press) clearTimeout(press.timer);
  press = null;
}

document.addEventListener("pointerdown", (e) => {
  const el = e.target.closest(".book");
  if (!el || drag || (e.pointerType === "mouse" && e.button !== 0)) return;
  const touch = e.pointerType !== "mouse";
  press = { el, id: Number(el.dataset.id), x0: e.clientX, y0: e.clientY, touch, timer: 0, moved: false };
  if (touch && authed) press.timer = setTimeout(() => { if (press && !press.moved) startDrag(press.x0, press.y0); }, LONG_PRESS_MS);
});

function pointerMove(x, y) {
  if (drag) { moveDrag(x, y); return; }
  if (!press) return;
  let across = Math.abs(y - press.y0), along = Math.abs(x - press.x0);  // tier row: scrolls along x
  if (press.el.parentElement === poolEl) [across, along] = [along, across];  // tray: scrolls along y
  if (!authed) { if (Math.hypot(across, along) > TOUCH_SLOP) { press.moved = true; clearPress(); } return; }  // visitors only tap
  if (!press.touch) { if (Math.hypot(across, along) > MOUSE_SLOP) startDrag(x, y); return; }
  if (across > TOUCH_SLOP && across > along) startDrag(x, y);          // across the scroll: pick it up
  else if (along > TOUCH_SLOP) { press.moved = true; clearPress(); }    // along it: the browser scrolls
}

function pointerUp() {
  if (drag) { clearPress(); endDrag(true); return; }
  if (press && !press.moved) toggleInfo(press.id);
  clearPress();
}

document.addEventListener("pointermove", (e) => pointerMove(e.clientX, e.clientY));
document.addEventListener("pointerup", pointerUp);
document.addEventListener("pointercancel", () => {
  // The browser took the gesture (a sideways scroll): put the book back, no save, no overlay.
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
  if (e.key === "Escape" && drag) endDrag(false);
});

// A mouse wheel scrolls the tier row under it sideways (the tray scrolls up and down by itself).
document.addEventListener("wheel", (e) => {
  const c = e.target.closest(".books");
  if (!c || c === poolEl || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
  c.scrollLeft += e.deltaY;
  e.preventDefault();
}, { passive: false });

// ---- boot -----------------------------------------------------------------------------------
fetchBoard().catch(() => setStatus("Could not load the board", true));
// Pick up changes made on another device when this tab comes back.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !drag && !saving && !dirty()) fetchBoard().catch(() => {});
});
