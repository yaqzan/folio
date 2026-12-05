"use strict";
// Folio: drag (or tap) books into tiers. Mouse drags after a small move; touch drags after a short
// press, so a plain swipe still scrolls. Tap a book, then tap a tier, as the one-handed way.
// Every change PUTs the whole layout with the revision it was made against (see store.save_layout).

const $ = (id) => document.getElementById(id);
const tiersEl = $("tiers"), poolEl = $("pool"), statusEl = $("status"), hintEl = $("hint");
const LONG_PRESS_MS = 200, MOUSE_SLOP = 5, TOUCH_SLOP = 9, EDGE = 56;

let board = null, rev = 0, authed = false, byId = new Map();
let selected = null;           // book id picked by a tap, waiting for a tier tap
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
    const t = document.createElement("div");
    t.className = "text";
    t.textContent = b.title;
    if (b.author) { const s = document.createElement("small"); s.textContent = b.author; t.append(s); }
    el.append(t);
  }
  return el;
}

function render() {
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
  $("poolCount").textContent = board.pool.length ? `(${board.pool.length})` : "";
  $("empty").hidden = byId.size > 0;
  document.body.classList.toggle("editable", authed);
  $("mode").hidden = authed;
  if (selected != null) markSelected(selected);
}

function load(b) {
  board = b; rev = b.rev; authed = !!b.authed;
  byId = new Map([...b.tiers.flatMap((t) => t.books), ...b.pool].map((x) => [x.id, x]));
  if (selected != null && !byId.has(selected)) selected = null;
  render();
}

const dirty = () => edits !== savedEdits;

// force: take the server's board even over unsaved local moves (only after a 409 or a refused save).
async function fetchBoard(force = false) {
  const before = edits;
  const r = await fetch("/api/board", { cache: "no-store" });
  if (!r.ok) throw new Error(r.status);
  const b = await r.json();
  if (!force && (edits !== before || dirty() || drag)) return;  // a local move happened meanwhile: keep it
  if (force) { savedEdits = edits; pending = false; clearTimeout(retryTimer); }
  load(b);
}

// ---- layout <-> DOM -------------------------------------------------------------------------
function layoutFromDom() {
  const lay = {};
  for (const c of document.querySelectorAll(".books[data-tier]")) {
    lay[c.dataset.tier] = [...c.children].map((e) => Number(e.dataset.id));
  }
  return lay;
}

function applyLayout(lay) {
  for (const t of board.tiers) t.books = lay[t.id].map((id) => byId.get(id));
  board.pool = lay.pool.map((id) => byId.get(id));
}

function changed() {
  edits++;
  applyLayout(layoutFromDom());
  render();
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
      headers: { "Content-Type": "application/json" },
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

// ---- tap to move ----------------------------------------------------------------------------
function markSelected(id) {
  document.querySelectorAll(".book.selected").forEach((e) => e.classList.remove("selected"));
  const el = document.querySelector(`.book[data-id="${id}"]`);
  if (el) el.classList.add("selected");
  document.body.classList.toggle("targeting", id != null);
  const b = byId.get(id);
  hintEl.hidden = id == null;
  if (b) hintEl.textContent = `${b.title}: tap a tier, or a book to put it before`;
}

function select(id) {
  selected = selected === id ? null : id;
  markSelected(selected);
}

// With a book already picked, tapping another book puts the picked one just before it.
function tapBook(id, el) {
  const picked = selected != null && selected !== id && document.querySelector(`.book[data-id="${selected}"]`);
  if (!picked) { select(id); return; }
  selected = null;
  markSelected(null);
  el.parentElement.insertBefore(picked, el);
  changed();
}

function containerAt(x, y) {
  const hit = document.elementFromPoint(x, y);
  if (!hit) return null;
  const row = hit.closest(".tier, .tray");
  return row ? row.querySelector(".books") : null;
}

document.addEventListener("click", (e) => {
  if (!authed || selected == null || e.target.closest(".book") || e.target.closest("#trayToggle")) return;
  const c = containerAt(e.clientX, e.clientY);
  const el = document.querySelector(`.book[data-id="${selected}"]`);
  selected = null;
  if (c && el) { c.append(el); changed(); }
  markSelected(null);
});

// ---- drag -----------------------------------------------------------------------------------
let press = null;   // {el, id, x0, y0, touch, timer}
let drag = null;    // {el, ghost, dx, dy, x, y, raf}

function insertAt(container, x, y, el) {
  // First sibling the pointer sits before: on an earlier line, or left of its middle on the same line.
  // The tray is one horizontal line, so only x counts there.
  const line = container === poolEl;
  for (const c of container.children) {
    if (c === el) continue;
    const r = c.getBoundingClientRect();
    if (line ? x < r.left + r.width / 2 : (y < r.top || (y <= r.bottom && x < r.left + r.width / 2))) {
      if (c.previousElementSibling !== el) container.insertBefore(el, c);
      return;
    }
  }
  if (container.lastElementChild !== el) container.append(el);
}

function startDrag() {
  const el = press.el, r = el.getBoundingClientRect();
  const ghost = el.cloneNode(true);
  ghost.classList.remove("selected");
  ghost.classList.add("ghost");
  ghost.style.width = `${r.width}px`; ghost.style.height = `${r.height}px`;
  document.body.append(ghost);
  el.classList.add("placeholder");
  document.body.classList.add("dragging");
  drag = { el, ghost, dx: press.x0 - r.left, dy: press.y0 - r.top, x: press.x0, y: press.y0, raf: 0,
           id: press.id, before: JSON.stringify(layoutFromDom()) };
  if (selected != null) { selected = null; markSelected(null); }
  if (press.touch && navigator.vibrate) navigator.vibrate(8);
  moveDrag(press.x0, press.y0);
  drag.raf = requestAnimationFrame(autoScroll);
}

function moveDrag(x, y) {
  drag.x = x; drag.y = y;
  drag.ghost.style.transform = `translate(${x - drag.dx}px, ${y - drag.dy}px) scale(1.08)`;
  const c = containerAt(x, y);
  if (c) insertAt(c, x, y, drag.el);
}

function autoScroll() {
  if (!drag) return;
  const { x, y } = drag, trayTop = $("tray").getBoundingClientRect().top;
  if (y > trayTop) {
    const r = poolEl.getBoundingClientRect();
    if (x < r.left + EDGE) poolEl.scrollLeft -= 10;
    else if (x > r.right - EDGE) poolEl.scrollLeft += 10;
  } else if (y < EDGE) window.scrollBy(0, -12);
  else if (y > trayTop - EDGE) window.scrollBy(0, 12);
  moveDrag(x, y);
  drag.raf = requestAnimationFrame(autoScroll);
}

function endDrag(commit) {
  cancelAnimationFrame(drag.raf);
  drag.ghost.remove();
  drag.el.classList.remove("placeholder");
  document.body.classList.remove("dragging");
  const { id, before } = drag;
  drag = null;
  if (commit && JSON.stringify(layoutFromDom()) !== before) changed();
  else { render(); if (commit) select(id); }  // a press held in place is a slow tap
}

function clearPress() {
  if (press) clearTimeout(press.timer);
  press = null;
}

document.addEventListener("pointerdown", (e) => {
  const el = e.target.closest(".book");
  if (!authed || !el || drag || (e.pointerType === "mouse" && e.button !== 0)) return;
  const touch = e.pointerType !== "mouse";
  press = { el, id: Number(el.dataset.id), x0: e.clientX, y0: e.clientY, touch, timer: 0, moved: false };
  if (touch) press.timer = setTimeout(() => { if (press && !press.moved) startDrag(); }, LONG_PRESS_MS);
});

function pointerMove(x, y) {
  if (drag) { moveDrag(x, y); return; }
  if (!press) return;
  const d = Math.hypot(x - press.x0, y - press.y0);
  if (press.touch) { if (d > TOUCH_SLOP) { press.moved = true; clearPress(); } }  // a swipe: let it scroll
  else if (d > MOUSE_SLOP) startDrag();
}

function pointerUp() {
  if (drag) { clearPress(); endDrag(true); return; }
  if (press && !press.moved) tapBook(press.id, press.el);
  clearPress();
}

document.addEventListener("pointermove", (e) => pointerMove(e.clientX, e.clientY));
document.addEventListener("pointerup", pointerUp);
document.addEventListener("pointercancel", () => {
  // The browser took the gesture for a scroll. Mid-drag on touch, the touch events below carry on.
  if (drag && !drag.touchLive) endDrag(true);
  else if (!drag) clearPress();
});

// Once a touch drag has started, own the gesture: no scrolling, and follow the finger via touch
// events in case the browser has already cancelled the pointer stream.
document.addEventListener("touchmove", (e) => {
  if (!drag) return;
  e.preventDefault();
  drag.touchLive = true;
  const t = e.touches[0];
  moveDrag(t.clientX, t.clientY);
}, { passive: false });
document.addEventListener("touchend", () => { if (drag && drag.touchLive) endDrag(true); });
document.addEventListener("contextmenu", (e) => { if (e.target.closest(".book")) e.preventDefault(); });
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { if (drag) endDrag(false); if (selected != null) select(selected); }
});

// ---- tray -----------------------------------------------------------------------------------
$("trayToggle").addEventListener("click", () => {
  const closed = document.body.classList.toggle("tray-closed");
  $("trayToggle").setAttribute("aria-expanded", String(!closed));
});

// ---- boot -----------------------------------------------------------------------------------
fetchBoard().catch(() => setStatus("Could not load the board", true));
// Pick up changes made on another device when this tab comes back.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !drag && !saving && !dirty()) fetchBoard().catch(() => {});
});
