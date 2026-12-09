/* KaraokeGayak Mini App. Plain JS, no build step. Every API call carries
   Telegram's signed initData; the server refuses anything else (401). */
"use strict";

const WA = window.Telegram && window.Telegram.WebApp;
const SESSION = makeId();
const views = [];            // the navigation stack
let vocabCache = null;
const adding = {};           // song_key -> job_id while an add job runs

// --- tiny helpers ---------------------------------------------------------------------------

function makeId() {
  const b = new Uint8Array(12);
  crypto.getRandomValues(b);
  return btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "text") e.textContent = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false)
    e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}

const $ = (id) => document.getElementById(id);
// replaceChildren, minus null/false kids (replaceChildren would print them as "null").
const fill = (node, ...kids) => node.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const singers = (s) => (s || "").split(";").map((x) => x.trim()).filter(Boolean).join(", ");

class ApiError extends Error {
  constructor(status, body) { super((body && (body.error || body.detail)) || `HTTP ${status}`); this.status = status; this.body = body || {}; }
}

async function api(path, opts = {}) {
  const headers = { "X-Telegram-Init-Data": (WA && WA.initData) || "", "X-App-Session": SESSION };
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(path, { method: opts.method || "GET", headers, keepalive: !!opts.keepalive,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined });
  let body = null;
  try { body = await res.json(); } catch (_) { /* empty */ }
  if (res.status === 401) { showRefused(); throw new ApiError(401, body); }
  if (!res.ok || (body && body.success === false)) throw new ApiError(res.status, body);
  return body;
}

const qs = (o) => Object.entries(o).filter(([, v]) => v !== "" && v !== null && v !== undefined)
  .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("&");

function haptic(kind) {
  try { WA && WA.HapticFeedback && WA.HapticFeedback.impactOccurred(kind || "light"); } catch (_) { /* old client */ }
}

function confirmBox(text) {
  return new Promise((resolve) => {
    if (WA && WA.showConfirm && WA.isVersionAtLeast && WA.isVersionAtLeast("6.2")) WA.showConfirm(text, (ok) => resolve(!!ok));
    else resolve(window.confirm(text));
  });
}

// --- toast -------------------------------------------------------------------------------

let toastTimer = null;
function toast(text, undo) {
  $("toast-text").textContent = text;
  const u = $("toast-undo");
  u.hidden = !undo;
  u.onclick = undo ? () => { $("toast").hidden = true; undo(); } : null;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, undo ? 5000 : 2500);
}
const fail = (e) => toast(e && e.status === 401 ? "Not allowed" : `⚠️ ${e && e.message || e}`);

function showRefused() {
  fill($("views"), el("div", { class: "notice" },
    el("b", { text: "Open KaraokeGayak from Telegram." }),
    el("p", { class: "hint", text: "This page only works inside the KaraokeGayak bot." })));
  $("crumbs").hidden = true;
}

// --- navigation stack ----------------------------------------------------------------------

function topView() { return views[views.length - 1]; }

function push(view) {
  const cur = topView();
  if (cur) { cur.scrollY = window.scrollY; cur.el.hidden = true; }
  view.el = el("section", { class: "view" });
  views.push(view);
  $("views").append(view.el);
  window.scrollTo(0, 0);
  updateChrome();
  view.render();
}

function pop() {
  if (views.length < 2) return;
  const v = views.pop();
  v.closed = true;
  v.el.remove();
  const cur = topView();
  cur.el.hidden = false;
  updateChrome();
  requestAnimationFrame(() => window.scrollTo(0, cur.scrollY || 0));
  if (cur.onShow) cur.onShow();  // e.g. an event page picks up songs added on a Similar page
}

function updateChrome() {
  const titles = views.filter((v) => v.kind === "similar").map((v) => v.title);
  $("crumbs").hidden = titles.length < 2;
  $("crumbs").textContent = titles.slice(-3).join(" › ");
  if (WA && WA.BackButton) {
    if (views.length > 1 || overlayOpen()) WA.BackButton.show(); else WA.BackButton.hide();
  }
}

function playerFull() { return !$("player").hidden && !$("player").classList.contains("mini"); }
const SHEETS = ["rating", "edit", "collect", "coll-edit"];
function overlayOpen() { return playerFull() || SHEETS.some((id) => !$(id).hidden); }

function onBack() {
  if (playerFull()) return closePlayer();
  for (const id of ["coll-edit", "rating", "edit", "collect"]) if (!$(id).hidden) return closeSheet(id);
  pop();
}

function closeSheet(id) { $(id).hidden = true; updateChrome(); }

// --- Done / close ------------------------------------------------------------------------------

async function closeSession(keepalive) {
  try { return await api("/api/session/close", { method: "POST", body: {}, keepalive }); }
  catch (_) { return null; }
}

async function done() {
  await closeSession(false);
  if (WA && WA.close) WA.close(); else window.close();
}

function doneButton() {
  return el("button", { class: "btn secondary wide", type: "button", onclick: done }, "Done");
}

// --- Home -----------------------------------------------------------------------------------

function homeView() {
  const v = { kind: "home", title: "Home" };
  v.render = async () => {
    const input = el("input", { type: "search", placeholder: "Song title or YouTube link",
      enterkeyhint: "search", autocomplete: "off" });
    const results = el("div", { class: "list results", hidden: true });
    const recent = el("div", { class: "list recent" }, el("div", { class: "empty loading" }));
    const badge = el("span", { class: "count", hidden: true });
    const challengeBtn = el("button", { class: "btn", type: "button", onclick: () => push(challengeView("")) }, "🎤 Challenge", badge);
    const go = () => {
      const q = input.value.trim();
      if (!q) return;
      input.blur();
      if (/^https?:\/\/(www\.|m\.|music\.)?(youtube\.com|youtu\.be)\//i.test(q)) push(similarView({ url: q, title: "YouTube link" }));
      else push(similarView({ seed: q, title: q }));
    };
    let timer = null;
    input.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const q = input.value.trim();
        if (q.length < 2) { results.hidden = true; return; }
        try {
          const r = await api(`/api/search?${qs({ q })}`);
          fill(results, ...(r.rows.length ? r.rows.map((row) => el("button", { type: "button",
            class: "item", onclick: () => push(similarView({ seed: row.song_id, title: row.title })) },
            el("div", { class: "title", text: row.title }),
            el("div", { class: "sub", text: [row.film, row.year, singers(row.singers)].filter(Boolean).join(" · ") })))
            : [el("div", { class: "empty", text: "No catalog match. Press search to use it as a seed anyway." })]));
          results.hidden = false;
        } catch (e) { if (e.status !== 401) fail(e); }
      }, 300);
    });
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } });
    fill(v.el,
      el("h1", { text: "🎵 KaraokeGayak" }),
      el("div", { class: "home-actions" },
        challengeBtn,
        el("button", { class: "btn", type: "button", onclick: () => push(collectionsView()) }, "📁 Collections"),
        el("button", { class: "btn", type: "button", onclick: () => push(eventsView()) }, "📅 Events")),
      el("form", { class: "search", onsubmit: (e) => { e.preventDefault(); go(); } },
        input, el("button", { class: "btn", type: "submit" }, "Similar")),
      results,
      el("div", { class: "section-title", text: "Recent seeds" }),
      recent,
      doneButton());
    try {
      const r = await api("/api/home");
      if (r.challenge && r.challenge.unrated) { badge.hidden = false; badge.textContent = r.challenge.unrated; }
      fill(recent, ...(r.recent.length ? r.recent.map((s) => el("button", { type: "button",
        onclick: () => push(similarView({ seed: s.seed, url: s.url, title: s.title || s.seed })) },
        el("div", { text: s.title || s.seed || s.url })))
        : [el("div", { class: "empty", text: "No seeds yet. Search for a song above." })]));
    } catch (e) { if (e.status !== 401) fill(recent, el("div", { class: "empty", text: e.message })); }
  };
  return v;
}

// --- Suggest Similar -----------------------------------------------------------------------------

function similarView({ seed = "", url = "", title = "", event = null, karaoke = "" }) {
  // event: {id, name} when opened from an event page: rows get "＋ Event".
  // karaoke: the exact track the row was playing, for the 🎯 pinned row.
  const v = { kind: "similar", seed, url, karaoke, title: title || seed || url, page: 0, data: null, token: 0, event };
  v.render = () => loadPage(v, 0);
  return v;
}

async function loadPage(v, page) {
  const token = ++v.token;
  v.page = page;
  fill(v.el, el("h1", { text: v.title }), el("div", { class: "empty loading" }));
  let r;
  try {
    r = await api(`/api/similar?${qs({ seed: v.seed, url: v.url, karaoke: v.karaoke, page })}`);
  } catch (e) {
    if (e.status === 401) return;
    fill(v.el, el("h1", { text: v.title }), el("div", { class: "notice", text: e.message }),
      el("div", { class: "pager" }, el("button", { class: "btn", type: "button", onclick: () => loadPage(v, page) }, "Retry")));
    return;
  }
  if (token !== v.token || v.closed) return;
  v.session = r.session;
  v.data = r;
  v.title = r.seed.title || v.title;
  updateChrome();
  renderSimilar(v);
  window.scrollTo(0, 0);
  if (!r.outside) pollMix(v, page, token);
}

async function pollMix(v, page, token) {
  for (let i = 0; i < 6; i++) {
    let r;
    try { r = await api(`/api/similar/mix?${qs({ session: v.session, page })}`); }
    catch (e) { if (e.status === 401) return; await sleep(2000); continue; }
    if (token !== v.token || v.closed) return;
    if (r.mix === "loading") continue;
    const y = window.scrollY;
    if (!r.pinned && v.data && v.data.pinned && page === 0) r.pinned = v.data.pinned;
    v.data = r;
    v.title = r.seed.title || v.title;
    updateChrome();
    renderSimilar(v);
    if (!v.el.hidden) window.scrollTo(0, y);
    return;
  }
  if (token === v.token && v.data) { v.data.mix = "error"; v.data.outside = { items: [], end: true }; renderSimilar(v); }
}

// 🎯 The seed itself, first in its section on page 1: play, rate, edit (or add)
// and open in YouTube. No ♥ (a song can't be linked to itself), no ↪ (it's the seed).
function pinnedRow(v, p) {
  p._render = pinnedRow;
  p.song_key = p.song_key || (KG.videoId(p.karaoke_url) ? `yt:${KG.videoId(p.karaoke_url)}` : "");
  const inCat = !!p.catalog_id;
  const badge = adding[p.song_key] ? el("span", { class: "badge adding", text: "adding…" })
    : inCat && p.status ? el("span", { class: `badge ${p.status}`, text: p.status }) : null;
  const alts = p.alternatives || [];
  const altBox = el("div", { class: "alts", hidden: true }, alts.map((a) => el("button", { type: "button",
    onclick: () => reseed(v, a.song_id, a.title) }, a.title, el("span", { class: "sub", text: ` ${[a.film, a.year].filter(Boolean).join(" · ")}` }))));
  const row = el("div", { class: "item pinned" },
    el("div", { class: "pin", text: "🎯 Your song" }),
    el("div", { class: "top" }, primaryUrl(p) ? titleLink(v, p) : el("div", { class: "title", text: p.title }), collBadge(p), badge,
      jobBadge(p), versionChips(v, p)),
    el("div", { class: "sub", text: [p.film, p.year, singers(p.singers)].filter(Boolean).join(" · ") }),
    p.karaoke === "none" ? el("div", { class: "nokaraoke" },
      el("span", { class: "badge warn", text: "No karaoke track found" }),
      el("button", { type: "button", class: "btn small secondary", onclick: () => openYouTube(p.search_url) }, "Search on YouTube")) : null,
    alts.length ? el("button", { type: "button", class: "link small", onclick: () => { altBox.hidden = !altBox.hidden; } }, "Not this one?") : null,
    altBox,
    el("div", { class: "bottom" },
      el("div", { class: "meta" }, energyBar(p.energy), p.tempo_class ? el("span", { text: p.tempo_class }) : null),
      el("div", { class: "actions" },
        p.song_key || inCat ? el("button", { type: "button", class: "rate", "aria-label": "Rating", onclick: () => openRating(v, p) },
          p.my_rating ? `⭐${p.my_rating}` : "☆") : null,
        p.song_key || inCat ? el("button", { type: "button", title: inCat ? "Edit" : "Add to catalog", "aria-label": "Edit",
          onclick: () => openEdit(v, p) }, "✎") : null,
        p.song_key || inCat ? saveButton(v, p) : null,
        primaryUrl(p) ? el("button", { type: "button", title: "Open in YouTube", "aria-label": "Open in YouTube",
          onclick: () => openYouTube(primaryUrl(p)) }, "↗") : null)));
  p.el = row;
  return row;
}

function reseed(v, seed, title) {
  v.seed = seed; v.url = ""; v.karaoke = ""; v.title = title; v.data = null;
  updateChrome();
  loadPage(v, 0);
}

function renderSimilar(v) {
  const d = v.data;
  const pin = v.page === 0 && d.pinned ? d.pinned : null;
  const sub = [d.seed.film, d.seed.year, d.seed.in_catalog ? "in your catalog" : "not in catalog"].filter(Boolean).join(" · ");
  const cat = d.catalog;
  const catList = el("div", { class: "list" },
    cat.items.length ? cat.items.map((it) => renderItem(v, it)) : el("div", { class: "empty",
      text: v.page > 0 ? "No more catalog matches" : (d.seed.in_catalog || d.mix !== "loading"
        ? "No catalog matches" : "Waiting for the YouTube Mix…") }));
  if (cat.items.length && cat.end) catList.append(el("div", { class: "empty", text: "No more catalog matches" }));
  if (pin && pin.group === "catalog") catList.prepend(pinnedRow(v, pin));
  let outList;
  if (!d.outside) {
    outList = el("div", { class: "list" }, el("div", { class: "empty loading" }, "Loading YouTube Mix… "));
  } else {
    const o = d.outside;
    outList = el("div", { class: "list" }, o.items.length ? o.items.map((it) => renderItem(v, it))
      : el("div", { class: "empty", text: d.mix === "error" ? "YouTube Mix unavailable right now" : "End of YouTube Mix" }));
    if (o.items.length && o.end) outList.append(el("div", { class: "empty", text: "End of YouTube Mix" }));
    if (pin && pin.group === "outside") outList.prepend(pinnedRow(v, pin));
  }
  const mixDone = !!d.outside;
  const nextOff = cat.end && (!mixDone || d.outside.end);
  fill(v.el,
    el("h1", { text: d.seed.title || v.title }),
    el("div", { class: "seed-sub", text: sub }),
    el("div", { class: "section-title", text: "From your catalog" }),
    catList,
    el("div", { class: "section-title", text: "YouTube Mix (not in catalog)" }),
    outList,
    el("div", { class: "pager" },
      el("button", { class: "btn secondary", type: "button", disabled: v.page === 0, onclick: () => loadPage(v, v.page - 1) }, "‹ Previous"),
      el("button", { class: "btn", type: "button", disabled: nextOff, onclick: () => loadPage(v, v.page + 1) }, "Next ›")),
    (d.warnings || []).length ? el("p", { class: "hint", style: "margin:0 16px", text: d.warnings.join(" · ") }) : null,
    doneButton());
}

function energyBar(n) {
  const e = parseInt(n, 10);
  if (!e) return null;
  return el("span", { class: "energy", title: `energy ${e}/5` }, [1, 2, 3, 4, 5].map((i) => el("i", { class: i <= e ? "on" : "" })));
}

function renderItem(v, it) {
  const inCat = !!it.catalog_id;
  const badge = adding[it.song_key] ? el("span", { class: "badge adding", text: "adding…" })
    : inCat ? (it.status ? el("span", { class: `badge ${it.status}`, text: it.status }) : null)
      : it.karaoke === "none" ? el("span", { class: "badge", text: "no karaoke track" }) : null;
  const done = it.rated ? el("span", { class: "badge done", title: "Rated", text: "✓" }) : null;
  const why = el("div", { class: "why", hidden: true, text: it.reasons || "No ranking reasons recorded." });
  const row = el("div", { class: "item" },
    el("div", { class: "top" },
      titleLink(v, it),
      done, collBadge(it), badge, jobBadge(it), versionChips(v, it)),
    el("div", { class: "sub", text: [it.film, it.year, singers(it.singers)].filter(Boolean).join(" · ") }),
    why,
    el("div", { class: "bottom" },
      el("div", { class: "meta" }, energyBar(it.energy), it.tempo_class ? el("span", { text: it.tempo_class }) : null),
      el("div", { class: "actions" },
      it.hideLike ? null : el("button", { type: "button", class: `like${it.liked ? " on" : ""}`, "aria-label": "Like",
        onclick: () => toggleLike(v, it) }, it.liked ? "♥" : "♡"),
      el("button", { type: "button", class: "rate", "aria-label": "Rating",
        onclick: () => openRating(v, it) }, it.my_rating ? `⭐${it.my_rating}` : "☆"),
      el("button", { type: "button", "aria-label": "Similar", title: "Similar",
        onclick: () => push(similarView({ seed: it.catalog_id || it.title,
          url: it.catalog_id ? "" : (it.video_url || ""), title: it.title, event: v.event,
          karaoke: it.catalog_id ? "" : (it.karaoke_url || "") })) }, "↪"),
      v.event ? el("button", { type: "button", class: `add${it.inEvent ? " on" : ""}`, title: `Add to ${v.event.name}`,
        "aria-label": "Add to event", onclick: () => addToEvent(v, it) }, it.inEvent ? "✓" : "＋") : null,
      el("button", { type: "button", "aria-label": "Edit", title: "Edit", onclick: () => openEdit(v, it) }, "✎"),
      saveButton(v, it),
      el("button", { type: "button", "aria-label": "Why", title: "Why",
        onclick: () => { why.hidden = !why.hidden; } }, "ⓘ"))));
  it.el = row;
  return row;
}

function refresh(v, it) {
  if (it.el && it.el.isConnected) it.el.replaceWith((it._render || renderItem)(v, it));
  if (v && v.onItemChange) v.onItemChange(it);  // e.g. the challenge's progress bar
}

async function addToEvent(v, it) {
  if (it.inEvent) return;
  try {
    await api(`/api/events/${encodeURIComponent(v.event.id)}/songs`, { method: "POST", body: {
      song_key: it.catalog_id || it.song_key, title: it.title, film: it.film,
      karaoke_url: it.karaoke_url, video_url: it.video_url } });
    it.inEvent = true;
    refresh(v, it);
    haptic();
    toast(`Added to ${v.event.name} ✓`);
  } catch (e) {
    if (e.status === 409) { it.inEvent = true; refresh(v, it); toast(e.message); } else fail(e);
  }
}

// --- like ---------------------------------------------------------------------------------

async function toggleLike(v, it, value) {
  // A row can carry its own seed (a challenge pick: the song that suggested it).
  const seedKey = it.seed_key || (v.data && v.data.seed && v.data.seed.key);
  if (!seedKey) return toast("Wait for the YouTube Mix to load first");
  const liked = value === undefined ? !it.liked : value;
  const before = it.liked;
  it.liked = liked;
  refresh(v, it);
  haptic();
  try {
    await api("/api/like", { method: "POST", body: { seed_key: seedKey, song_key: it.song_key, liked,
      seed_title: it.seed_title || v.data.seed.title, song_title: it.title } });
    toast(liked ? "Saved ♥ ✓" : "Unliked ✓", () => toggleLike(v, it, before));
  } catch (e) { it.liked = before; refresh(v, it); fail(e); }
}

// --- rating ---------------------------------------------------------------------------------

let ratingCtx = null;

function openRating(v, it) {
  ratingCtx = { v, it };
  $("rating-title").textContent = `Rating · ${it.title}`;
  const wheel = $("wheel");
  if (!wheel.childElementCount) {
    for (let i = 10; i >= 1; i--) wheel.append(el("div", { "data-v": i, onclick: () => setWheel(i, true) }, String(i)));
    wheel.addEventListener("scroll", () => {
      clearTimeout(wheel._t);
      wheel._t = setTimeout(markWheel, 60);
    });
  }
  $("rating").hidden = false;
  updateChrome();
  setWheel(parseInt(it.my_rating, 10) || 8, false);
}

function wheelValue() {
  const w = $("wheel");
  return 10 - Math.round(w.scrollTop / 44);
}

function markWheel() {
  const val = wheelValue();
  for (const d of $("wheel").children) d.classList.toggle("on", +d.dataset.v === val);
  $("rating-set").textContent = `Set ⭐${val}`;
}

function setWheel(val, save) {
  $("wheel").scrollTop = (10 - val) * 44;
  markWheel();
  if (save) saveRating(val);
}

$("rating-set").onclick = () => saveRating(wheelValue());
$("rating-clear").onclick = () => saveRating(null);
$("rating").addEventListener("click", (e) => { if (e.target.id === "rating") closeSheet("rating"); });

async function saveRating(value) {
  if (!ratingCtx) return;
  const { v, it } = ratingCtx;
  closeSheet("rating");
  await applyRating(v, it, value, true);
}

async function applyRating(v, it, value, withUndo) {
  const before = it.my_rating ? parseInt(it.my_rating, 10) : null;
  // In a challenge, re-rating with the same number still counts as today's rating.
  if (value === before && v.kind !== "challenge") return;
  haptic();
  try {
    const r = await api("/api/rating", { method: "POST", body: { song_key: it.catalog_id || it.song_key, rating: value } });
    if (r.needs_add) {
      if (r.adding) return toast("Still adding this song… try again in a moment");
      if (value === null) return;
      if (!(await confirmBox(`Add "${it.title}" to your catalog with ⭐${value}?`))) return;
      return addSong(v, it, { title: it.title, film: it.film, karaoke_url: it.karaoke_url }, value);
    }
    it.my_rating = r.my_rating;
    it.status = r.status;
    if (v.kind === "challenge") it.rated = value !== null;
    refresh(v, it);
    const msg = value === null ? "Rating cleared ✓" : `⭐${value} saved ✓ · ${r.status}`;
    toast(msg, withUndo ? () => applyRating(v, it, before, false) : null);
  } catch (e) { fail(e); }
}

// --- add + jobs -------------------------------------------------------------------------------

async function pollJob(id) {
  for (let i = 0; i < 150; i++) {
    await sleep(i < 5 ? 1500 : 3000);
    try {
      const j = await api(`/api/jobs/${id}`);
      if (j.status !== "running") return j;
    } catch (e) { if (e.status === 401 || e.status === 404) return { status: "error", error: e.message }; }
  }
  return { status: "error", error: "timed out" };
}

async function addSong(v, it, fields, rating) {
  let r;
  try {
    r = await api("/api/song/add", { method: "POST", body: { song_key: it.song_key, fields, rating } });
  } catch (e) { fail(e); return e; }
  adding[it.song_key] = r.job_id;
  refresh(v, it);
  toast("Adding to catalog… (about a minute)");
  pollJob(r.job_id).then((j) => {
    delete adding[it.song_key];
    if (j.status === "done") {
      it.catalog_id = j.song_id;
      if (rating) it.my_rating = String(rating);
      it.status = rating ? (rating >= 6 ? "ready" : "practicing") : "wishlist";
      if (v.kind === "challenge" && rating) { it.rated = true; it.group = "catalog"; }
      toast(`Added ✓ ${it.title}`);
    } else toast(`⚠️ Add failed: ${j.error || "unknown error"}`);
    refresh(v, it);
  });
  return null;
}

// --- edit sheet -----------------------------------------------------------------------------------

const MULTI = ["genre", "mood", "theme", "situation"];
const SELECTS = ["voice_type", "tempo_class", "status"];
const LABELS = { music_director: "Music director", voice_type: "Voice type", tempo_class: "Tempo",
  my_rating: "Rating (1–10)", my_key_change: "Key change (semitones)", karaoke_url: "Karaoke YouTube link",
  karaoke_alt_urls: "Alternate links (; separated)", singers: "Singers (; separated)" };
let editCtx = null;

async function getVocab() {
  if (!vocabCache) vocabCache = await api("/api/vocab");
  return vocabCache;
}

async function openEdit(v, it) {
  let voc, s;
  try {
    [voc, s] = await Promise.all([getVocab(), api(`/api/song/${encodeURIComponent(it.catalog_id || it.song_key)}?${qs({
      title: it.title, film: it.film, karaoke_url: it.karaoke_url })}`)]);
  } catch (e) { return fail(e); }
  editCtx = { v, it, inCatalog: s.in_catalog, row: s.row, inputs: {}, chips: {} };
  $("edit-title").textContent = s.in_catalog ? `Edit · ${s.row.title}` : "Add to catalog";
  $("edit-save").textContent = s.in_catalog ? "Save" : "Add to catalog";
  $("edit-reanalyse").hidden = !s.in_catalog;
  $("edit-error").hidden = true;
  const body = $("edit-body");
  fill(body, ...voc.editable.map((f) => field(f, s.row[f] || "", voc)));
  $("edit").hidden = false;
  $("edit").querySelector(".sheet").scrollTop = 0;
  updateChrome();
}

function field(name, value, voc) {
  const label = LABELS[name] || name.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  const err = el("div", { class: "error", hidden: true });
  let control;
  if (MULTI.includes(name)) {
    const on = new Set(value.split(";").filter(Boolean));
    control = el("div", { class: "chips" }, voc.multi[name].map((opt) => el("button", { type: "button",
      class: `chip${on.has(opt) ? " on" : ""}`, onclick: (e) => e.currentTarget.classList.toggle("on") }, opt)));
    editCtx.chips[name] = control;
  } else if (SELECTS.includes(name) || name === "energy" || name === "my_rating") {
    const opts = SELECTS.includes(name) ? voc.enums[name] : name === "energy" ? ["1", "2", "3", "4", "5"]
      : ["10", "9", "8", "7", "6", "5", "4", "3", "2", "1"];
    control = el("select", { name }, el("option", { value: "" }, "—"),
      opts.map((o) => el("option", { value: o, selected: String(value) === o }, o)));
    editCtx.inputs[name] = control;
  } else if (name === "notes") {
    control = el("textarea", { name });
    control.value = value;
    editCtx.inputs[name] = control;
  } else {
    const input = el("input", { name, type: ["year", "my_key_change"].includes(name) ? "number" : "text",
      inputmode: name === "year" ? "numeric" : null, autocomplete: "off" });
    input.value = value.replace && name.endsWith("_urls") ? value.replace(/;/g, "; ") : value;
    editCtx.inputs[name] = input;
    control = input;
    if (name === "karaoke_url") {
      const cands = el("div", { class: "cands" });
      control = el("div", {}, el("div", { class: "inline" }, input,
        el("button", { type: "button", class: "btn secondary", onclick: () => findKaraoke(cands) }, "Find")), cands);
    }
  }
  const wrap = el("div", { class: "field", "data-field": name }, el("label", { text: label }), control, err);
  return wrap;
}

async function findKaraoke(box) {
  const title = editCtx.inputs.title.value.trim();
  if (!title) return toast("Type the title first");
  fill(box, el("div", { class: "empty loading" }));
  try {
    const r = await api(`/api/karaoke/find?${qs({ title, film: editCtx.inputs.film.value.trim() })}`);
    fill(box, ...(r.candidates.length ? r.candidates.map((c) => el("button", { type: "button",
      onclick: () => { editCtx.inputs.karaoke_url.value = c.url; fill(box); } },
      `${c.title} · ${c.channel} · ${Math.round(c.score)}${c.source === "index" ? " · Anil Chauhan" : ""}`))
      : [el("div", { class: "empty", text: "No karaoke video found" })]));
  } catch (e) { fill(box); fail(e); }
}

function collect() {
  const out = {};
  for (const [k, input] of Object.entries(editCtx.inputs)) {
    let val = input.value.trim();
    if (k.endsWith("_urls") || k === "singers" || k === "music_director" || k === "lyricist")
      val = val.split(/\s*;\s*/).filter(Boolean).join(";");
    out[k] = val;
  }
  for (const [k, box] of Object.entries(editCtx.chips))
    out[k] = [...box.querySelectorAll(".chip.on")].map((c) => c.textContent).join(";");
  return out;
}

function showErrors(errs) {
  for (const f of $("edit-body").querySelectorAll(".field")) {
    const msg = errs[f.dataset.field];
    f.classList.toggle("bad", !!msg);
    const e = f.querySelector(".error");
    e.hidden = !msg;
    e.textContent = msg ? `${f.dataset.field.replace(/_/g, " ")}: ${msg}` : "";
  }
  const other = Object.entries(errs).filter(([k]) => !editCtx.inputs[k] && !editCtx.chips[k]).map(([k, m]) => `${k === "_" ? "" : k + ": "}${m}`);
  $("edit-error").hidden = !other.length;
  $("edit-error").textContent = other.join(" · ");
  const first = $("edit-body").querySelector(".field.bad");
  if (first) first.scrollIntoView({ block: "center", behavior: "smooth" });
}

$("edit-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!editCtx) return;
  const { v, it, inCatalog, row } = editCtx;
  const all = collect();
  showErrors({});
  const save = $("edit-save");
  save.disabled = true;
  try {
    if (inCatalog) {
      const changed = Object.fromEntries(Object.entries(all).filter(([k, val]) => val !== (row[k] || "")));
      if (!Object.keys(changed).length) { closeSheet("edit"); return; }
      const r = await api(`/api/song/${encodeURIComponent(row.song_id)}`, { method: "PUT", body: { fields: changed } });
      Object.assign(it, { title: r.display_title || r.row.title, film: r.row.film, year: r.row.year, singers: r.row.singers,
        status: r.row.status, energy: r.row.energy, tempo_class: r.row.tempo_class, my_rating: r.row.my_rating,
        karaoke_url: r.row.karaoke_url });
      refresh(v, it);
      closeSheet("edit");
      toast("Saved ✓");
      if (r.karaoke_changed && await confirmBox("Karaoke link changed. Re-analyse tempo, key and energy from the new track?"))
        reanalyse(row.song_id);
    } else {
      const fields = Object.fromEntries(Object.entries(all).filter(([, val]) => val !== ""));
      const rating = fields.my_rating ? parseInt(fields.my_rating, 10) : null;
      delete fields.my_rating;
      const err = await addSong(v, it, fields, rating);
      if (err) { if (err.body && err.body.field_errors) showErrors(err.body.field_errors); return; }
      closeSheet("edit");
    }
  } catch (err) {
    if (err.body && err.body.field_errors) showErrors(err.body.field_errors);
    else { $("edit-error").hidden = false; $("edit-error").textContent = err.message; }
  } finally { save.disabled = false; }
});

$("edit-cancel").onclick = () => closeSheet("edit");
$("edit-reanalyse").onclick = () => { if (editCtx && editCtx.inCatalog) reanalyse(editCtx.row.song_id); };

async function reanalyse(songId) {
  try {
    const r = await api(`/api/song/${encodeURIComponent(songId)}/reanalyse`, { method: "POST", body: {} });
    toast("Re-analysing… (about a minute)");
    const j = await pollJob(r.job_id);
    const note = (j.steps || []).map((s) => s.note).filter(Boolean).pop() || "";
    toast(j.status === "done" ? `Re-analysed ✓ ${note}` : `⚠️ Re-analyse failed: ${j.error || note}`);
  } catch (e) {
    if (e.body && e.body.field_errors && !$("edit").hidden) showErrors(e.body.field_errors); else fail(e);
  }
}

// --- player ----------------------------------------------------------------------------------------
// Songs play inside the app (an overlay with a YouTube player; ▾ keeps it playing
// in a bar at the bottom). Fallback logic lives in player.js (unit-tested).

const KG = window.KGPlayer;
const safeStorage = () => { try { return window.localStorage; } catch (_) { return null; } };
const embedCache = new KG.EmbedCache(safeStorage());
let ytReady = null;
let playerCtx = null;   // {it, v, karaoke, original, tab, current}

function loadYT() {
  if (!ytReady) ytReady = new Promise((resolve, reject) => {
    if (window.YT && window.YT.Player) return resolve(window.YT);
    const t = setTimeout(() => { ytReady = null; reject(new Error("timeout")); }, KG.READY_TIMEOUT_MS);
    window.onYouTubeIframeAPIReady = () => { clearTimeout(t); resolve(window.YT); };
    const s = el("script", { src: "https://www.youtube.com/iframe_api" });
    s.onerror = () => { clearTimeout(t); ytReady = null; reject(new Error("load")); };
    document.head.append(s);
  });
  return ytReady;
}

// Our own iframe, so the referrer policy and allow list apply from the first load.
function mountYT(id, host, h) {
  const box = $("yt");
  const iframe = el("iframe", { src: KG.embedSrc(id, host, location.origin), title: "YouTube player",
    allow: "autoplay; encrypted-media; fullscreen; picture-in-picture", allowfullscreen: true,
    referrerpolicy: "strict-origin-when-cross-origin", frameborder: "0" });
  fill(box, iframe);
  const p = new window.YT.Player(iframe, { events: {
    onReady: () => { h.onReady(); try { p.playVideo(); } catch (_) { /* iOS may want a tap on the player */ } },
    onError: (e) => h.onError(e.data),
    onStateChange: (e) => h.onStateChange(e.data) } });
  return {
    playVideo: () => p.playVideo && p.playVideo(),
    pauseVideo: () => p.pauseVideo && p.pauseVideo(),
    loadVideo: (vid) => p.loadVideoById(vid),
    destroy: () => { try { p.destroy(); } catch (_) { /* gone */ } fill(box); },
  };
}

const player = new KG.PlayerController({
  cache: embedCache, hosts: new KG.HostStore(safeStorage()), mount: mountYT,
  setTimer: (fn, ms) => setTimeout(fn, ms), clearTimer: (t) => clearTimeout(t),
  onState: onPlayerState,
  onPlayerState: onYTState,   // YouTube's own states: playing / paused / ended (Play all)
});

const FALLBACK_TEXT = {
  timeout: "The player didn't load. Open the video in YouTube instead.",
  load: "The YouTube player couldn't load here. Open the video in YouTube instead.",
  100: "This video isn't available on YouTube any more (removed or private).",
  "no-video": "No video link for this song.",
};

function onPlayerState(state, info) {
  if (!playerCtx) return;
  $("player-loading").hidden = state !== "loading";
  if (state === "fallback") {
    $("player-frame").hidden = true;
    $("player-fallback").hidden = false;
    $("player-fallback-text").textContent = FALLBACK_TEXT[info.reason] || "This video can't play inside the app.";
    $("player-open-big").hidden = !playerCtx.current;
    if (embedCache.has(info.videoId) && playerCtx.v) refresh(playerCtx.v, playerCtx.it);  // the row gets ↗ now
    if (queue && playerCtx.queued) queueSkip(playerCtx.it);
  }
  if (state === "ready") setPlaying(true);
}

function watchUrl(url) {
  const id = KG.videoId(url);
  return id ? `https://www.youtube.com/watch?v=${id}` : url;
}

// Leaves Telegram for the YouTube app or browser; the mini app itself never navigates away.
function openYouTube(url) {
  if (!url) return;
  player.pause();
  if (WA && WA.openLink) WA.openLink(watchUrl(url)); else window.open(watchUrl(url), "_blank", "noopener");
}

function primaryUrl(it) { return it.karaoke_url || it.video_url || ""; }
function blocked(url) { return !!url && embedCache.has(KG.videoId(url)); }

// The song title link used in every list: always opens the in-app player, even for a
// video known not to embed (the player then offers Open in YouTube and Find other tracks).
function titleLink(v, it) {
  return el("a", { class: "title", href: "#", onclick: (e) => {
    e.preventDefault();
    openPlayer(it, v);
  } }, it.title);
}

function openPlayer(it, v, opts = {}) {
  // A tap on a song of the collection being played: jump there in the queue.
  if (queue && !opts.queued) {
    if (queue.v === v && queue.q.jump(it.key || it.song_key)) opts = { queued: true };
    else stopQueue();
  }
  const keepMini = opts.queued && $("player").classList.contains("mini") && !$("player").hidden;
  playerCtx = { it, v, karaoke: it.karaoke_url || "", original: it.video_url || "", queued: !!opts.queued,
    backups: altList(it.karaoke_alt_urls), labels: labelMap(it.karaoke_alt_labels), family: it.family || [] };
  if (tracksCtx && tracksCtx.it !== it) closeTracks();
  renderTabs();
  if (it.catalog_id) loadBackups(playerCtx);   // backups, their names, and the song's versions
  $("player").hidden = false;
  if (!keepMini) {
    $("player").classList.remove("mini");
    document.body.classList.remove("has-mini");
  }
  if (queue) refreshQueue();
  $("player-fs").hidden = !(document.fullscreenEnabled || document.webkitFullscreenEnabled ||
    (WA && WA.requestFullscreen && WA.isVersionAtLeast && WA.isVersionAtLeast("8.0")));
  updateChrome();
  playTab(playerCtx.karaoke ? "karaoke" : "original");
}

const altList = (v) => (Array.isArray(v) ? v : String(v || "").split(";")).map((u) => u.trim()).filter(Boolean);

// karaoke_alt_labels: {video id: label}, from the API as an object or as "id:label;id:label".
function labelMap(v) {
  if (v && typeof v === "object") return Object.assign({}, v);
  const out = {};
  for (const p of String(v || "").split(";")) {
    const i = p.indexOf(":");
    if (i > 0) out[p.slice(0, i).trim()] = p.slice(i + 1).trim();
  }
  return out;
}

// Karaoke · Lower key −2 · Backup 1 · Remix · Unplugged · Original: every saved
// track and every version of the song is one tap away, named for what it is.
function renderTabs() {
  const ctx = playerCtx;
  if (!ctx) return;
  const lab = (u) => (ctx.labels || {})[KG.videoId(u)] || "";
  const tabs = [["karaoke", !ctx.karaoke ? "No karaoke" : lab(ctx.karaoke) ? `Karaoke · ${lab(ctx.karaoke)}` : "Karaoke",
    !ctx.karaoke]];
  let n = 0;
  const famVids = new Set((ctx.family || []).map((m) => KG.videoId(m.karaoke_url)).filter(Boolean));
  ctx.backups.forEach((u, i) => {
    if (!famVids.has(KG.videoId(u))) tabs.push([`backup${i}`, lab(u) || `Backup ${++n}`, false]);
  });
  (ctx.family || []).forEach((m, i) => {
    if (m.karaoke_url) tabs.push([`fam${i}`, m.version === "original" ? "Original karaoke" : m.label, false]);
  });
  tabs.push(["original", "Original", false]);
  // Two tracks with one name: "Unplugged", "Unplugged 2".
  const seenNames = {};
  for (const t of tabs) {
    const c = (seenNames[t[1]] = (seenNames[t[1]] || 0) + 1);
    if (c > 1) t[1] = `${t[1]} ${c}`;
  }
  ctx.tabNames = Object.fromEntries(tabs.map(([k, label]) => [k, label]));
  fill($("player-tabset"), tabs.map(([k, label, off]) => el("button", { type: "button", "data-tab": k,
    class: `tab${ctx.tab === k ? " on" : ""}`, disabled: off, onclick: () => { if (playerCtx) playTab(k); } }, label)));
}

async function loadBackups(ctx) {
  try {
    const s = await api(`/api/song/${encodeURIComponent(ctx.it.catalog_id)}`);
    ctx.it.karaoke_alt_urls = altList(s.row.karaoke_alt_urls);
    ctx.it.karaoke_alt_labels = s.track_labels || labelMap(s.row.karaoke_alt_labels);
    ctx.it.family = s.family || [];
    if (ctx !== playerCtx) return;
    ctx.backups = ctx.it.karaoke_alt_urls.slice();
    ctx.labels = labelMap(ctx.it.karaoke_alt_labels);
    ctx.family = ctx.it.family;
    renderTabs();
  } catch (_) { /* the Karaoke and Original tabs still work */ }
}

function tabUrl(ctx, tab) {
  if (tab === "karaoke" || tab === "original") return ctx[tab];
  if (tab.startsWith("backup")) return ctx.backups[+tab.slice(6)] || "";
  if (tab.startsWith("fam")) return ((ctx.family || [])[+tab.slice(3)] || {}).karaoke_url || "";
  return ctx.tryUrl || "";   // "try": a track from 🔄 Find other tracks
}

async function playTab(tab, tryLabel) {
  const ctx = playerCtx;
  ctx.tab = tab;
  for (const b of document.querySelectorAll(".player-tabs .tab")) b.classList.toggle("on", b.dataset.tab === tab);
  $("player-fallback").hidden = true;
  $("player-frame").hidden = false;
  $("player-loading").hidden = false;
  const label = ctx.it.title + (tab === "original" ? " · original" : tab === "try" ? ` · ${tryLabel || "trying"}`
    : (tab.startsWith("backup") || tab.startsWith("fam")) ? ` · ${((ctx.tabNames || {})[tab] || "backup").toLowerCase()}`
    : " · karaoke");
  $("player-title").textContent = label;
  $("mini-title").textContent = label;
  let url = tabUrl(ctx, tab);
  ctx.current = url;
  setOpenButtons(url);
  if (!url && tab === "original") {
    $("player-title").textContent = "Finding the original video…";
    try {
      const r = await api(`/api/original?${qs({ title: ctx.it.title, film: ctx.it.film })}`);
      url = ctx.original = ctx.current = r.url;
    } catch (e) { url = ""; }
    if (ctx !== playerCtx || ctx.tab !== tab) return;
    $("player-title").textContent = label;
    setOpenButtons(url);
  }
  const id = KG.videoId(url);
  if (id && !embedCache.has(id)) {
    // Server-side oEmbed check in parallel: 401/403 = embedding disabled.
    api(`/api/embeddable?${qs({ url })}`).then((r) => {
      if (r.embeddable === false && ctx === playerCtx && ctx.current === url) player.notEmbeddable(id);
    }).catch(() => {});
  }
  try {
    if (id && !embedCache.has(id)) await loadYT();
  } catch (e) {
    if (ctx === playerCtx && ctx.current === url) { player.stop(); onPlayerState("fallback", { reason: e.message, videoId: id }); }
    return;
  }
  if (ctx !== playerCtx || ctx.current !== url) return;
  player.play(url, { reuse: !!ctx.queued });
}

function setOpenButtons(url) {
  $("player-open").disabled = !url;
  $("player-open").onclick = () => openYouTube(url);
  $("player-open-big").onclick = () => openYouTube(url);
}

function closePlayer() {
  closeTracks();
  stopQueue();
  player.stop();   // pauses and removes the player
  playerCtx = null;
  $("player").hidden = true;
  $("player").classList.remove("mini");
  document.body.classList.remove("has-mini");
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  updateChrome();
}

// ▾: keep the song playing in a bar at the bottom while you like or rate.
function minimisePlayer() {
  if (!playerCtx) return;
  if (player.state !== "ready" && !queue) return closePlayer();   // nothing playing: just close
  $("player").classList.add("mini");
  document.body.classList.add("has-mini");
  updateChrome();
}

function expandPlayer() {
  $("player").classList.remove("mini");
  document.body.classList.remove("has-mini");
  updateChrome();
}

$("player-close").onclick = closePlayer;
$("player-tracks").onclick = () => { if ($("tracks").hidden) openTracks(false); else closeTracks(); };
$("player-min").onclick = minimisePlayer;
$("mini-expand").onclick = expandPlayer;
$("mini-close").onclick = closePlayer;
$("player-fs").onclick = () => {
  const f = $("player-frame");
  if (f.requestFullscreen) f.requestFullscreen().catch(() => {});
  else if (f.webkitRequestFullscreen) f.webkitRequestFullscreen();
  else if (WA && WA.requestFullscreen) WA.requestFullscreen();
};
$("player").addEventListener("click", (e) => { if (e.target.id === "player" && !$("player").classList.contains("mini")) closePlayer(); });

// --- 🔄 Find other tracks (spec: Alternate tracks and versions) ------------------------------------
// A sheet under the player: audition other karaoke uploads of the song with
// ⏮ / ⏭, then ✅ Use this track, ➕ Save as backup (or as a new Unplugged/...
// version) or 👎 Bad track. Undo restores the previous main track.

const reanalysing = {};   // song_id -> job_id while its new track is measured
let tracksCtx = null;     // {it, v, key, version, data, filter, idx, extra, error}
const VFILTERS = [["all", "All"], ["same", "Same version"], ["unplugged", "Unplugged"], ["remix", "Remix"],
  ["lower", "Lower key"], ["other", "Other"]];
// Filters that run their own YouTube search ("<title> unplugged karaoke", "... karaoke lower key").
const FILTER_SEARCH = { unplugged: { version: "unplugged" }, remix: { version: "remix" }, lower: { pitch: "lower" } };
const VERSION_SUFFIX = /\s*\((Unplugged|Remix|Reprise|Lo-fi|Female Version|Male Version|Sad Version|Live|Mashup|Cover)\)\s*$/;

const plainTitle = (it) => (it.title || "").replace(VERSION_SUFFIX, "");
const fmtDur = (s) => (s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "");
const fmtViews = (n) => (!n ? "" : n >= 1e6 ? `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)}M views`
  : n >= 1e3 ? `${Math.round(n / 1e3)}K views` : `${n} views`);

function trackKey(it) {
  const vid = KG.videoId(it.karaoke_url) || KG.videoId(it.video_url);
  return it.catalog_id || (/^yt:/.test(it.song_key || "") ? it.song_key : "") || (/^yt:/.test(it.key || "") ? it.key : "")
    || (vid ? `yt:${vid}` : "");
}

function jobBadge(it) {
  return it.catalog_id && reanalysing[it.catalog_id] ? el("span", { class: "badge adding", text: "re-analysing…" }) : null;
}

async function openTracks(refresh, version) {
  const ctx = playerCtx;
  if (!ctx) return;
  const it = ctx.it;
  const key = trackKey(it);
  if (!key) return toast("This song has no YouTube link to start from");
  if (!tracksCtx || tracksCtx.it !== it)
    tracksCtx = { it, v: ctx.v, key, version: version || "", data: null, filter: "all", idx: -1, extra: [], error: "",
      byFilter: {} };
  const t = tracksCtx;
  t.error = "";
  if (refresh) { t.data = null; t.byFilter = {}; }
  if (t.data && FILTER_SEARCH[t.filter]) loadFilter(t, t.filter, false);
  $("tracks").hidden = false;
  $("player").classList.add("tracks-open");
  $("player-tracks").textContent = "▴ Hide other tracks";
  renderTracks();
  try {
    const d = await api(`/api/tracks?${qs({ key, title: it.catalog_id ? "" : plainTitle(it), film: it.film || "",
      version: t.version, refresh: refresh ? "true" : "" })}`);
    if (tracksCtx !== t) return;
    const playing = (trackList()[t.idx] || {}).url;
    t.data = d;
    t.idx = playing ? trackList().findIndex((r) => r.url === playing) : -1;
    if (d.job && d.song.song_id && d.job.kind === "reanalyse" && !reanalysing[d.song.song_id])
      followReanalyse(t.v, t.it, d.song.song_id, d.job.job_id, true);
  } catch (e) {
    if (tracksCtx !== t) return;
    t.error = e.message;
  }
  renderTracks();
}

// The extra search behind a filter chip; its results replace the main list while the chip is on.
async function loadFilter(t, k, refresh) {
  const spec = FILTER_SEARCH[k];
  if (!spec || (t.byFilter[k] && !refresh && !t.byFilter[k].error)) return;
  t.byFilter[k] = { loading: true };
  renderTracks();
  try {
    const it = t.it;
    const d = await api(`/api/tracks?${qs(Object.assign({ key: t.key, title: it.catalog_id ? "" : plainTitle(it),
      film: it.film || "", refresh: refresh ? "true" : "" }, spec))}`);
    if (tracksCtx !== t) return;
    t.byFilter[k] = { data: d };
  } catch (e) {
    if (tracksCtx !== t) return;
    t.byFilter[k] = { error: e.message };
  }
  if (t.filter === k) t.idx = -1;
  renderTracks();
}

function closeTracks() {
  $("tracks").hidden = true;
  $("player").classList.remove("tracks-open");
  $("player-tracks").textContent = "🔄 Find other tracks";
}

function wantedVersion() {
  const d = tracksCtx && tracksCtx.data;
  return d ? (d.wanted_version || d.song.version || "original") : "original";
}

function trackList() {
  const t = tracksCtx;
  if (!t || !t.data) return [];
  const want = wantedVersion();
  const seen = new Set();
  const own = FILTER_SEARCH[t.filter] && t.byFilter[t.filter] && t.byFilter[t.filter].data;
  return [...t.extra, ...t.data.results, ...(own ? own.results : [])].filter((r) => {
    if (seen.has(r.video_id)) return false;
    seen.add(r.video_id);
    if (t.filter === "same") return r.version === want && !r.pitch;
    if (t.filter === "unplugged" || t.filter === "remix") return r.version === t.filter;
    if (t.filter === "lower") return r.pitch === "lower";
    if (t.filter === "other") return r.version !== want && !["unplugged", "remix"].includes(r.version);
    return true;
  });
}

function renderTracks() {
  const t = tracksCtx;
  if (!t) return;
  const d = t.data;
  const list = trackList();
  const pos = t.idx >= 0 ? `${t.idx + 1} of ${list.length}` : (d ? `${list.length} track${list.length === 1 ? "" : "s"}` : "");
  const fs = t.byFilter && t.byFilter[t.filter];
  const body = !d ? (t.error ? el("p", { class: "error", text: t.error }) : el("div", { class: "empty loading" }, "Searching YouTube… "))
    : fs && fs.loading && !list.length ? el("div", { class: "empty loading" }, "Searching YouTube… ")
    : el("div", { class: "tracks-list" }, list.length ? list.map((r, i) => trackRow(r, i, list))
      : el("div", { class: "empty", text: fs && fs.error ? fs.error : "No tracks match this filter" }));
  fill($("tracks"),
    el("div", { class: "tracks-head" },
      el("b", { text: d ? `Tracks · ${d.song.display_title}` : "Karaoke tracks" }),
      el("span", { class: "grow" }),
      fs && fs.loading && list.length ? el("span", { class: "hint small", text: "searching…" }) : null,
      el("button", { type: "button", class: "link small", onclick: () => openTracks(true, t.version) }, "Refresh")),
    el("div", { class: "tracks-filters" }, VFILTERS.map(([k, label]) => el("button", { type: "button",
      class: `chip${t.filter === k ? " on" : ""}`, onclick: () => { t.filter = k; t.idx = -1; renderTracks(); loadFilter(t, k, false); } },
      label))),
    el("div", { class: "tracks-nav" },
      el("button", { type: "button", class: "btn secondary small", disabled: !list.length || t.idx <= 0, onclick: () => stepTrack(-1) }, "⏮ Prev"),
      el("span", { class: "q-pos", text: pos }),
      el("button", { type: "button", class: "btn secondary small", disabled: !list.length || t.idx >= list.length - 1,
        onclick: () => stepTrack(1) }, "⏭ Next")),
    body,
    d ? pasteRow(t) : null,
    d && d.notes && d.notes.length ? el("p", { class: "hint", text: d.notes.join(" · ") }) : null);
  const on = $("tracks").querySelector(".track.on");
  if (on) on.scrollIntoView({ block: "nearest" });
}

function trackRow(r, i, list) {
  const t = tracksCtx;
  const song = t.data.song;
  const want = wantedVersion();
  const inCatalog = !!song.song_id;
  const badges = [];
  if (r.current) badges.push(el("span", { class: "badge ready", text: "▶ current" }));
  if (r.backup) badges.push(el("span", { class: "badge", text: r.saved_label ? `saved: ${r.saved_label}` : "backup" }));
  if (r.pitch) badges.push(el("span", { class: "badge ver", text: r.label }));
  if (r.version !== want) badges.push(el("span", { class: "badge ver", text: r.version_label || r.version }));
  if (r.known_channel) badges.push(el("span", { class: "badge known", text: "✓ known channel" }));
  for (const h of r.hints || []) badges.push(el("span", { class: "badge", text: h }));
  if ((r.sources || []).includes("link")) badges.push(el("span", { class: "badge", text: "pasted" }));
  if (r.embeddable === false || blocked(r.url)) badges.push(el("span", { class: "badge warn", text: "↗ YouTube only" }));
  // A transposed track is the same song: saved as a named backup, even when the title also names a version.
  const asVersion = inCatalog && r.version !== want && r.version !== "original" && !r.pitch;
  const act = (label, fn, cls) => el("button", { type: "button", class: `btn small ${cls || "secondary"}`,
    onclick: (e) => { e.stopPropagation(); fn(r); } }, label);
  // Actions on the selected row (tap a result to play it and act on it).
  const acts = r.current || i !== t.idx ? [] : [
    asVersion ? act(`➕ Save as ${r.version_label} version`, saveAsVersion, "") : act("✅ Use this track", useTrack, ""),
    inCatalog && !r.backup && !asVersion ? act(r.pitch ? `➕ Save as ${r.label}` : "➕ Save as backup", backupTrack) : null,
    act("👎 Bad track", rejectTrack, "secondary bad")];
  return el("div", { class: `track${i === t.idx ? " on" : ""}` },
    el("a", { class: "title", href: "#", onclick: (e) => { e.preventDefault(); auditionTrack(i); } },
      i === t.idx ? "▶ " : "", r.title),
    el("div", { class: "sub", text: [r.channel, fmtDur(r.duration_sec), fmtViews(r.views), r.year].filter(Boolean).join(" · ") }),
    badges.length ? el("div", { class: "badges" }, badges) : null,
    acts.length ? el("div", { class: "track-acts" }, acts) : null);
}

function auditionTrack(i) {
  const t = tracksCtx;
  const list = trackList();
  const r = list[i];
  if (!r || !playerCtx) return;
  t.idx = i;
  playerCtx.tryUrl = r.url;
  playTab(r.current ? "karaoke" : "try", `trying ${i + 1} of ${list.length}${r.channel ? " · " + r.channel : ""}`);
  renderTracks();
}

function stepTrack(dir) {
  const t = tracksCtx;
  const n = trackList().length;
  if (!n) return;
  auditionTrack(Math.max(0, Math.min(n - 1, (t.idx < 0 ? (dir > 0 ? -1 : 1) : t.idx) + dir)));
}

function trackBody(r) {
  const it = tracksCtx.it;
  return { key: tracksCtx.key, url: r.url, title: plainTitle(it), film: it.film || "", channel: r.channel || "",
    duration_sec: r.duration_sec || null, video_title: r.title };
}

// The row and the player pick up the new links (and the Backups tabs).
function applyTrackRow(it, v, row) {
  it.karaoke_url = row.karaoke_url;
  it.karaoke_alt_urls = altList(row.karaoke_alt_urls);
  it.karaoke_alt_labels = labelMap(row.karaoke_alt_labels);
  it.catalog_id = it.catalog_id || row.song_id;
  if (playerCtx && playerCtx.it === it) {
    playerCtx.karaoke = row.karaoke_url;
    playerCtx.backups = it.karaoke_alt_urls.slice();
    playerCtx.labels = labelMap(it.karaoke_alt_labels);
    if (playerCtx.tab === "try" && KG.videoId(playerCtx.tryUrl) === KG.videoId(row.karaoke_url)) playerCtx.tab = "karaoke";
    renderTabs();
  }
  if (v) refresh(v, it);
}

function followReanalyse(v, it, songId, jobId, quiet) {
  reanalysing[songId] = jobId;
  if (v) refresh(v, it);
  pollJob(jobId).then((j) => {
    delete reanalysing[songId];
    const note = (j.steps || []).map((s) => s.note).filter(Boolean).pop() || "";
    if (!quiet || j.status !== "done") toast(j.status === "done" ? `Re-analysed ✓ ${note}` : `⚠️ Re-analyse failed: ${j.error || note}`);
    if (v) refresh(v, it);
  });
}

async function useTrack(r) {
  const t = tracksCtx;
  try {
    const res = await api("/api/tracks/use", { method: "POST", body: trackBody(r) });
    haptic();
    if (res.row) applyTrackRow(t.it, t.v, res.row);
    toast(res.reply, res.undo_token ? () => undoTrack(t, res.undo_token) : null);
    if (res.row && res.job_id) followReanalyse(t.v, t.it, res.row.song_id, res.job_id);
    else if (!res.row && res.job_id && !adding[trackKey(t.it)]) followAdd(t.v, t.it, res.job_id);
    if (res.row) openTracks(false, t.version);
  } catch (e) { fail(e); }
}

async function backupTrack(r) {
  const t = tracksCtx;
  try {
    const res = await api("/api/tracks/backup", { method: "POST", body: trackBody(r) });
    haptic();
    if (res.row) applyTrackRow(t.it, t.v, res.row);
    toast(res.reply, res.undo_token ? () => undoTrack(t, res.undo_token) : null);
    openTracks(false, t.version);
  } catch (e) { fail(e); }
}

async function undoTrack(t, token) {
  try {
    const res = await api("/api/tracks/undo", { method: "POST", body: { token } });
    applyTrackRow(t.it, t.v, res.row);
    toast(res.reply);
    if (tracksCtx === t) openTracks(false, t.version);
  } catch (e) { fail(e); }
}

async function saveAsVersion(r) {
  const t = tracksCtx;
  try {
    const res = await api("/api/tracks/version", { method: "POST", body: Object.assign(trackBody(r), { version: r.version }) });
    haptic();
    toast(res.reply);
    if (res.row) {
      const fam = (t.it.family || []).filter((m) => m.song_id !== res.row.song_id);
      fam.push({ song_id: res.row.song_id, title: res.row.title, version: res.row.version, label: res.row.version_label,
        status: "wishlist", karaoke_url: res.row.karaoke_url });
      t.it.family = fam;
      if (playerCtx && playerCtx.it === t.it) { playerCtx.family = fam; renderTabs(); }  // a new "Remix" tab
      if (t.v) refresh(t.v, t.it);
      if (res.job_id) followReanalyse(null, null, res.row.song_id, res.job_id);
    }
    openTracks(false, t.version);
  } catch (e) { fail(e); }
}

async function rejectTrack(r) {
  const t = tracksCtx;
  const body = { key: t.key, url: r.url, title: plainTitle(t.it) };
  try {
    const res = await api("/api/tracks/reject", { method: "POST", body });
    haptic();
    t.data.results = t.data.results.filter((x) => x.video_id !== r.video_id);
    t.extra = t.extra.filter((x) => x.video_id !== r.video_id);
    t.idx = Math.min(t.idx, trackList().length - 1);
    renderTracks();
    toast(res.reply, async () => {
      try { await api("/api/tracks/unreject", { method: "POST", body }); openTracks(false, t.version); } catch (e) { fail(e); }
    });
  } catch (e) { fail(e); }
}

function pasteRow(t) {
  const input = el("input", { type: "url", placeholder: "Paste a YouTube link", autocomplete: "off", enterkeyhint: "go" });
  const go = async () => {
    const url = input.value.trim();
    if (!url) return;
    try {
      const r = await api("/api/tracks/link", { method: "POST", body: { key: t.key, url, title: plainTitle(t.it) } });
      t.extra = [Object.assign(r.item, { sources: ["link"] }), ...t.extra.filter((x) => x.video_id !== r.item.video_id)];
      t.filter = "all";
      if (!r.same_song) toast("Heads up: that video's title doesn't look like this song");
      auditionTrack(trackList().findIndex((x) => x.video_id === r.item.video_id));
    } catch (e) { fail(e); }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } });
  return el("div", { class: "tracks-paste" }, el("label", { text: "Found one elsewhere?" }),
    el("div", { class: "inline" }, input, el("button", { type: "button", class: "btn secondary", onclick: go }, "Check")));
}

// --- version chips on song rows ---------------------------------------------------------------
// "Unplugged" on a version row; "+1 version" on the base song, or "also:
// Unplugged" on the one version a suggestion list kept. Tap to list them.

function versionChips(v, it) {
  const out = [];
  if (it.version_label) out.push(el("span", { class: "badge ver", text: it.version_label }));
  const also = (it.also || []).length ? it.also : null;
  const fam = also || it.family || [];
  const isBase = !it.version || it.version === "original";
  if (!fam.length || (!also && !isBase)) return out;
  out.push(el("button", { type: "button", class: "badge ver-more", onclick: (e) => { e.stopPropagation(); toggleVersions(v, it, e.currentTarget); } },
    also ? `also: ${also.map((m) => m.label).join(", ")}` : `+${fam.length} version${fam.length === 1 ? "" : "s"}`));
  return out;
}

function toggleVersions(v, it, btn) {
  const row = btn.closest(".item");
  const open = row.querySelector(".versions");
  if (open) return open.remove();
  const fam = (it.also || []).length ? it.also : (it.family || []);
  row.querySelector(".top").after(el("div", { class: "versions" }, fam.map((m) => el("button", { type: "button", class: "link small",
    onclick: () => openPlayer({ title: m.title, film: it.film, catalog_id: m.song_id, song_key: m.song_id,
      karaoke_url: m.karaoke_url, status: m.status, version: m.version,
      version_label: m.version === "original" ? "" : m.label }, v) },
    `▶ ${m.title}`, m.status ? el("span", { class: `badge ${m.status}`, text: m.status }) : null))));
}

// --- Event Planner (spec §5) ---------------------------------------------------------------------

const fmtMin = (sec) => `${Math.round((sec || 0) / 60)} min`;
const eventPath = (id, rest = "") => `/api/events/${encodeURIComponent(id)}${rest}`;
let eventVocab = null;

async function getEventVocab() {
  if (!eventVocab) eventVocab = await api("/api/events/vocab");
  return eventVocab;
}

function statusBadge(status) {
  return el("span", { class: `badge ev-${status}`, text: status });
}

// Events list: Upcoming and Past.
function eventsView() {
  const v = { kind: "events", title: "Events" };
  v.render = async () => {
    fill(v.el, el("h1", { text: "📅 Events" }), el("div", { class: "empty loading" }));
    let r;
    try { r = await api("/api/events"); } catch (e) { if (e.status !== 401) v.el.append(el("div", { class: "notice", text: e.message })); return; }
    const row = (e, past) => el("div", { class: "item ev-row", role: "button", tabindex: 0,
      onclick: () => push(eventView(e.id)) },
      el("div", { class: "top" }, el("div", { class: "title", text: e.name }), statusBadge(e.status)),
      el("div", { class: "sub", text: [e.date, e.time, e.theme.replace(/;/g, ", ")].filter(Boolean).join(" · ") }),
      el("div", { class: "bottom" },
        el("div", { class: "meta", text: `${e.songs} song${e.songs === 1 ? "" : "s"} · ${e.estimated ? "≈ " : ""}${fmtMin(e.total_sec)}` }),
        past ? el("button", { type: "button", class: `btn small${e.needs_feedback ? "" : " secondary"}`,
          onclick: (ev) => { ev.stopPropagation(); push(feedbackView(e.id)); } }, e.needs_feedback ? "Give feedback" : "Feedback") : null));
    fill(v.el,
      el("h1", { text: "📅 Events" }),
      el("button", { class: "btn wide", type: "button", onclick: () => push(eventFormView(null)) }, "＋ New event"),
      el("div", { class: "section-title", text: "Upcoming" }),
      el("div", { class: "list" }, r.upcoming.length ? r.upcoming.map((e) => row(e, false)) : el("div", { class: "empty", text: "Nothing planned yet." })),
      el("div", { class: "section-title", text: "Past" }),
      el("div", { class: "list" }, r.past.length ? r.past.map((e) => row(e, true)) : el("div", { class: "empty", text: "No past events." })),
      doneButton());
  };
  v.onShow = () => v.render();
  return v;
}

// New event / edit details.
function eventFormView(existing) {
  const v = { kind: "event-form", title: existing ? "Event details" : "New event" };
  v.render = async () => {
    let voc;
    try { voc = await getEventVocab(); } catch (e) { return fail(e); }
    const m = existing ? existing.meta : { name: "", date: "", time: "", theme: "", instructions: "",
      duration_min: "", song_count: "", event_type: "", venue: "", audience: "" };
    const inputs = {};
    const err = {};
    const field = (name, label, control) => {
      err[name] = el("div", { class: "error", hidden: true });
      return el("div", { class: "field", "data-field": name }, el("label", { text: label }), control, err[name]);
    };
    const input = (name, attrs = {}) => { const i = el("input", { name, autocomplete: "off", ...attrs }); i.value = m[name] || ""; inputs[name] = i; return i; };
    const themeOn = new Set((m.theme || "").split(";").filter(Boolean));
    const known = new Set([...voc.situations, ...voc.themes]);
    const chips = el("div", { class: "chips" }, [...new Set([...voc.situations, ...voc.themes])].map((t) =>
      el("button", { type: "button", class: `chip${themeOn.has(t) ? " on" : ""}`, onclick: (e) => e.currentTarget.classList.toggle("on") }, t)));
    const freeTheme = el("input", { placeholder: "Other theme (free text)", autocomplete: "off" });
    freeTheme.value = [...themeOn].filter((t) => !known.has(t)).join("; ");
    const type = el("select", { name: "event_type" }, el("option", { value: "" }, "—"),
      voc.event_types.map((t) => el("option", { value: t, selected: m.event_type === t }, t)));
    inputs.event_type = type;
    const instr = el("textarea", { name: "instructions", rows: 3,
      placeholder: "e.g. 45 minutes, mostly 70s–80s, 2 duets, start peppy, end with a singalong, nothing too high" });
    instr.value = m.instructions || "";
    inputs.instructions = instr;
    const save = el("button", { class: "btn wide", type: "submit" }, existing ? "Save" : "Create draft");
    const formErr = el("p", { class: "error", hidden: true });
    const form = el("form", { class: "form-view", novalidate: true, onsubmit: async (e) => {
      e.preventDefault();
      const fields = Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value.trim()]));
      fields.theme = [...chips.querySelectorAll(".chip.on")].map((c) => c.textContent)
        .concat(freeTheme.value.split(/\s*;\s*/).filter(Boolean)).join(";");
      for (const [k, box] of Object.entries(err)) { box.hidden = true; box.closest(".field").classList.remove("bad"); }
      formErr.hidden = true;
      save.disabled = true;
      save.textContent = fields.instructions ? "Reading the instructions…" : "Saving…";
      try {
        const r = existing ? await api(eventPath(existing.id), { method: "PUT", body: { fields } })
          : await api("/api/events", { method: "POST", body: fields });
        haptic();
        if (existing) { pop(); toast("Saved ✓"); }
        else { views.pop().el.remove(); push(eventView(r.id)); toast("Draft saved ✓"); }
      } catch (ex) {
        const fe = ex.body && ex.body.field_errors;
        if (fe) for (const [k, msg] of Object.entries(fe)) {
          const box = err[k];
          if (box) { box.hidden = false; box.textContent = msg; box.closest(".field").classList.add("bad"); }
          else { formErr.hidden = false; formErr.textContent = `${k}: ${msg}`; }
        } else { formErr.hidden = false; formErr.textContent = ex.message; }
      } finally { save.disabled = false; save.textContent = existing ? "Save" : "Create draft"; }
    } },
      field("name", "Name", input("name", { placeholder: "Diwali 2026" })),
      el("div", { class: "two" }, field("date", "Date", input("date", { type: "date" })),
        field("time", "Time", input("time", { type: "time" }))),
      field("event_type", "Kind of event", type),
      field("theme", "Theme", el("div", {}, chips, freeTheme)),
      field("instructions", "Instructions", instr),
      el("div", { class: "two" }, field("duration_min", "Duration (min)", input("duration_min", { type: "number", inputmode: "numeric" })),
        field("song_count", "Number of songs", input("song_count", { type: "number", inputmode: "numeric" }))),
      field("venue", "Venue", input("venue")),
      field("audience", "Audience", input("audience", { placeholder: "e.g. friends, 40-55, love classic Bollywood" })),
      formErr, save);
    fill(v.el, el("h1", { text: v.title }), form);
  };
  return v;
}

function energyCurve(values) {
  if (!values.length) return null;
  const w = 120, h = 26, step = values.length > 1 ? w / (values.length - 1) : 0;
  const pts = values.map((e, i) => `${(i * step).toFixed(1)},${(h - 3 - ((e || 3) - 1) / 4 * (h - 6)).toFixed(1)}`).join(" ");
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `-3 0 ${w + 6} ${h}`);
  svg.setAttribute("class", "curve");
  svg.innerHTML = `<polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
  return svg;
}

function summaryBar(sm) {
  const target = sm.target_min ? ` / ${sm.target_min} min` : "";
  const over = sm.target_min && sm.total_sec / 60 > sm.target_min * 1.1;
  const parts = [el("b", { class: over ? "over" : "", text: `${sm.estimated ? "≈ " : ""}${fmtMin(sm.total_sec)}${target}` }),
    el("span", { text: `${sm.songs}${sm.song_count ? "/" + sm.song_count : ""} songs` }),
    el("span", { text: `${sm.duets}${sm.duets_wanted ? "/" + sm.duets_wanted : ""} duet${sm.duets === 1 && !sm.duets_wanted ? "" : "s"}` })];
  return el("div", { class: "ev-summary" }, ...parts, energyCurve(sm.energy));
}

// Event page: playlist + suggestions + YouTube ideas.
function eventView(id) {
  const v = { kind: "event", id, title: "Event", data: null, sugPage: 0, ideasPage: 0, ideasOpen: false };
  v.event = { id, name: "this event" };
  v.render = () => loadEvent(v);
  v.onShow = () => loadEvent(v, true);
  return v;
}

async function loadEvent(v, keepScroll) {
  const y = window.scrollY;
  if (!v.data) fill(v.el, el("h1", { text: "Event" }), el("div", { class: "empty loading" }));
  try { v.data = await api(eventPath(v.id)); } catch (e) {
    if (e.status !== 401) fill(v.el, el("div", { class: "notice", text: e.message }));
    return;
  }
  v.title = v.data.meta.name;
  v.event = { id: v.id, name: v.data.meta.name };
  updateChrome();
  renderEvent(v);
  if (keepScroll) window.scrollTo(0, y);
}

function asItem(it) {
  it.song_key = it.song_key || it.key;
  return it;
}

function eventRow(v, it, kind) {
  asItem(it);
  it._render = (vv, x) => eventRow(vv, x, kind);
  const editableEv = v.data.editable;
  // The status badge already says practicing/wishlist: show only the other warnings.
  const warn = (it.warnings || []).filter((w) => !(it.status && w.startsWith(it.status)))
    .map((w) => el("span", { class: "badge warn", text: w }));
  const badge = adding[it.song_key] ? el("span", { class: "badge adding", text: "adding…" })
    : it.catalog_id && it.status ? el("span", { class: `badge ${it.status}`, text: it.status })
      : !it.catalog_id ? el("span", { class: "badge", text: it.karaoke === "none" ? "no karaoke track" : "outside" }) : null;
  const why = el("div", { class: "why", hidden: true, text: it.reasons || "" });
  const acts = [];
  if (kind !== "playlist" && editableEv)
    acts.push(el("button", { type: "button", class: "add", title: "Add to playlist", "aria-label": "Add",
      onclick: () => addSuggestion(v, it, kind) }, "＋"));
  acts.push(el("button", { type: "button", class: "rate", "aria-label": "Rating", onclick: () => openRating(v, it) },
    it.my_rating ? `⭐${it.my_rating}` : "☆"));
  acts.push(el("button", { type: "button", title: "Similar", "aria-label": "Similar", onclick: () => push(similarView({
    seed: it.catalog_id || it.title, url: it.catalog_id ? "" : (it.video_url || ""), title: it.title,
    karaoke: it.catalog_id ? "" : (it.karaoke_url || ""), event: editableEv ? v.event : null })) }, "↪"));
  acts.push(el("button", { type: "button", title: "Edit", "aria-label": "Edit", onclick: () => openEdit(v, it) }, "✎"));
  acts.push(saveButton(v, it));
  if (it.reasons) acts.push(el("button", { type: "button", title: "Why", "aria-label": "Why", onclick: () => { why.hidden = !why.hidden; } }, "ⓘ"));
  if (editableEv) acts.push(el("button", { type: "button", class: "x", title: kind === "playlist" ? "Remove" : "Not for this event",
    "aria-label": kind === "playlist" ? "Remove" : "Not for this event", onclick: () => dismiss(v, it, kind) }, "✕"));
  const row = el("div", { class: `item${kind === "playlist" ? " pl" : ""}`, "data-key": it.key || it.song_key },
    el("div", { class: "top" },
      kind === "playlist" && editableEv ? el("span", { class: "handle", title: "Drag to reorder", "aria-label": "Drag to reorder" }, "≡") : null,
      kind === "playlist" ? el("span", { class: "num", text: `${v.data.playlist.indexOf(it) + 1}.` }) : null,
      titleLink(v, it), badge, jobBadge(it), versionChips(v, it)),
    el("div", { class: "sub", text: [it.film, it.year, singers(it.singers), it.duration_sec ? fmtMin(+it.duration_sec).replace(" min", "′") : ""].filter(Boolean).join(" · ") }),
    warn.length ? el("div", { class: "warns" }, warn) : null,
    why,
    el("div", { class: "bottom" },
      el("div", { class: "meta" }, energyBar(it.energy), it.tempo_class ? el("span", { text: it.tempo_class }) : null,
        it.voice_type && it.voice_type.startsWith("duet") ? el("span", { text: "duet" }) : null),
      el("div", { class: "actions" }, acts)));
  it.el = row;
  return row;
}

function renderEvent(v) {
  const d = v.data;
  const m = d.meta;
  const sub = [m.date, m.time, m.theme.replace(/;/g, ", "), m.event_type].filter(Boolean).join(" · ");
  const chips = el("div", { class: "chips ev-chips" }, d.chips.map((c) => el("span", { class: "chip on" }, c.label,
    d.editable ? el("button", { type: "button", class: "chip-x", "aria-label": `Remove ${c.label}`,
      onclick: () => removeChip(v, c.id) }, "×") : null)));
  const list = el("div", { class: "list playlist" }, d.playlist.length ? d.playlist.map((it) => eventRow(v, it, "playlist"))
    : el("div", { class: "empty", text: "Empty. Add songs from the suggestions below, the search box, or ↪ Similar." }));
  if (d.editable && d.playlist.length > 1) makeSortable(list, (from, to) => moveSong(v, from, to));
  const search = el("input", { type: "search", placeholder: "Add from catalog: search a title", autocomplete: "off" });
  const results = el("div", { class: "list results", hidden: true });
  let timer = null;
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = search.value.trim();
      if (q.length < 2) { results.hidden = true; return; }
      try {
        const r = await api(`/api/search?${qs({ q })}`);
        const inList = new Set(d.playlist.map((x) => x.catalog_id || x.key));
        fill(results, ...(r.rows.length ? r.rows.map((row) => el("div", { class: "item" },
          el("div", { class: "top" }, el("div", { class: "title", text: row.title }),
            inList.has(row.song_id) ? el("span", { class: "badge", text: "in playlist" })
              : el("button", { type: "button", class: "btn small", onclick: async () => {
                await addSuggestion(v, { song_key: row.song_id, title: row.title }, "search");
                search.value = ""; results.hidden = true; } }, "＋ Add")),
          el("div", { class: "sub", text: [row.film, row.year, singers(row.singers)].filter(Boolean).join(" · ") })))
          : [el("div", { class: "empty", text: "No catalog match." })]));
        results.hidden = false;
      } catch (e) { if (e.status !== 401) fail(e); }
    }, 300);
  });
  const sugBox = el("div", { class: "list" }, el("div", { class: "empty loading" }));
  const ideasBox = el("div", { class: "list" }, el("div", { class: "empty loading" }, "Collecting YouTube Mixes… "));
  const ideas = el("details", { class: "ideas", open: v.ideasOpen || null },
    el("summary", { class: "section-title" }, "YouTube ideas (outside catalog)"), ideasBox);
  ideas.addEventListener("toggle", () => { v.ideasOpen = ideas.open; if (ideas.open) loadIdeas(v, ideasBox, v.ideasPage); });
  const buttons = [];
  if (d.editable && d.playlist.length > 2) buttons.push(el("button", { class: "btn secondary", type: "button", onclick: () => autoOrder(v) }, "⇅ Auto-order"));
  if (d.status === "draft") buttons.push(el("button", { class: "btn", type: "button", onclick: () => createEvent(v) }, "✓ Create"));
  if (d.past || d.status === "performed") buttons.push(el("button", { class: "btn", type: "button", onclick: () => push(feedbackView(v.id)) }, "Feedback"));
  fill(v.el,
    el("h1", { text: m.name }),
    el("div", { class: "seed-sub" }, sub, " ", statusBadge(d.status),
      d.editable ? el("button", { type: "button", class: "link", onclick: () => push(eventFormView(d)) }, "✎ Details") : null),
    m.instructions ? el("p", { class: "hint ev-instr", text: `“${m.instructions}”` }) : null,
    d.chips.length || m.instructions ? el("div", { class: "ev-chip-row" }, chips,
      d.editable && m.instructions ? el("button", { type: "button", class: "link", onclick: () => reparse(v) }, "↻ Re-read") : null) : null,
    summaryBar(d.summary),
    el("div", { class: "section-title" }, `Playlist${d.editable && d.playlist.length > 1 ? " · drag ≡ to reorder" : ""}`),
    list,
    buttons.length ? el("div", { class: "pager" }, buttons) : null,
    d.editable ? el("div", { class: "section-title", text: "Suggestions" }) : null,
    d.editable ? el("div", { class: "search" }, search) : null,
    d.editable ? results : null,
    d.editable ? sugBox : null,
    d.editable ? ideas : null,
    doneButton());
  if (d.editable) loadSuggestions(v, sugBox, 0);
  if (d.editable && v.ideasOpen) loadIdeas(v, ideasBox, v.ideasPage);
}

async function loadSuggestions(v, box, page) {
  v.sugPage = page;
  try {
    const r = await api(eventPath(v.id, `/suggestions?${qs({ page })}`));
    v.suggestions = r.items;
    fill(box, ...(r.items.length ? r.items.map((it) => eventRow(v, it, "suggestion")) : [el("div", { class: "empty", text: "No more catalog suggestions." })]),
      el("div", { class: "pager" },
        el("button", { class: "btn secondary", type: "button", disabled: page === 0, onclick: () => loadSuggestions(v, box, page - 1) }, "‹ Back"),
        el("button", { class: "btn secondary", type: "button", disabled: r.end, onclick: () => loadSuggestions(v, box, page + 1) }, "More ›")));
  } catch (e) { if (e.status !== 401) fill(box, el("div", { class: "empty", text: e.message })); }
}

async function loadIdeas(v, box, page) {
  v.ideasPage = page;
  fill(box, el("div", { class: "empty loading" }, "Collecting YouTube Mixes… "));
  for (let i = 0; i < 6; i++) {
    let r;
    try { r = await api(eventPath(v.id, `/ideas?${qs({ page })}`)); } catch (e) {
      if (e.status !== 401) fill(box, el("div", { class: "empty", text: e.message }));
      return;
    }
    if (r.status === "loading") continue;
    fill(box, ...(r.items.length ? r.items.map((it) => eventRow(v, it, "idea"))
      : [el("div", { class: "empty", text: r.note || (r.status === "error" ? "YouTube Mix unavailable right now" : "No more ideas.") })]),
      el("div", { class: "pager" },
        el("button", { class: "btn secondary", type: "button", disabled: page === 0, onclick: () => loadIdeas(v, box, page - 1) }, "‹ Back"),
        el("button", { class: "btn secondary", type: "button", disabled: r.end, onclick: () => loadIdeas(v, box, page + 1) }, "More ›")));
    return;
  }
}

async function evAction(v, fn, okText) {
  try {
    const r = await fn();
    if (r && r.id) { v.data = r; renderEventKeepScroll(v); }
    if (okText) toast(okText);
    haptic();
    return r;
  } catch (e) { fail(e); return null; }
}

function renderEventKeepScroll(v) {
  const y = window.scrollY;
  renderEvent(v);
  window.scrollTo(0, y);
}

function addSuggestion(v, it, kind) {
  return evAction(v, () => api(eventPath(v.id, "/songs"), { method: "POST", body: {
    song_key: it.catalog_id || it.song_key, title: it.title, film: it.film || "",
    karaoke_url: it.karaoke_url || "", video_url: it.video_url || "" } }), `Added ${it.title} ✓`);
}

async function dismiss(v, it, kind) {
  if (kind === "playlist") {
    const r = await evAction(v, () => api(eventPath(v.id, `/songs/${encodeURIComponent(it.key)}`), { method: "DELETE" }),
      null);
    if (r) toast(`Removed ${it.title}`, () => addSuggestion(v, it, "undo"));
    return;
  }
  try {
    await api(eventPath(v.id, "/hide"), { method: "POST", body: { song_key: it.catalog_id || it.song_key } });
    it.el.remove();
    toast(`Not for ${v.data.meta.name}`);
  } catch (e) { fail(e); }
}

function moveSong(v, from, to) {
  const keys = v.data.playlist.map((x) => x.key);
  const [k] = keys.splice(from, 1);
  keys.splice(to, 0, k);
  evAction(v, () => api(eventPath(v.id, "/order"), { method: "PUT", body: { keys } }));
}

function autoOrder(v) {
  const before = v.data.playlist.map((x) => x.key);
  evAction(v, () => api(eventPath(v.id, "/autoorder"), { method: "POST", body: {} })).then((r) => {
    if (r) toast("Ordered by the energy arc ✓", () => evAction(v, () => api(eventPath(v.id, "/order"), { method: "PUT", body: { keys: before } })));
  });
}

function removeChip(v, chip) {
  evAction(v, () => api(eventPath(v.id, "/chips/remove"), { method: "POST", body: { chip } }));
}

function reparse(v) {
  toast("Reading the instructions…");
  evAction(v, () => api(eventPath(v.id, "/parse"), { method: "POST", body: {} }), "Instructions re-read ✓");
}

async function createEvent(v) {
  const outside = v.data.playlist.filter((x) => !x.catalog_id && x.key.startsWith("yt:"));
  if (outside.length && await confirmBox(`${outside.length} song${outside.length === 1 ? " is" : "s are"} outside your catalog. Add ${outside.length === 1 ? "it" : "them"} to the catalog first, so feedback can be tracked?`)) {
    for (const it of outside) await addSong(v, asItem(it), { title: it.title, karaoke_url: it.karaoke_url }, null);
  }
  const r = await evAction(v, () => api(eventPath(v.id, "/create"), { method: "POST", body: {} }));
  if (r) toast(r.sent ? "Planned ✓ (sent to the chat)" : "Planned ✓");
}

// Drag to reorder (pointer events, so it works with touch inside Telegram).
function makeSortable(list, onDrop) {
  list.addEventListener("pointerdown", (e) => {
    const handle = e.target.closest(".handle");
    if (!handle) return;
    e.preventDefault();
    const rows = [...list.querySelectorAll(":scope > .item")];
    const row = handle.closest(".item");
    const from = rows.indexOf(row);
    const rects = rows.map((r) => r.getBoundingClientRect());
    const startY = e.clientY;
    let to = from;
    row.classList.add("dragging");
    handle.setPointerCapture(e.pointerId);
    const move = (ev) => {
      const dy = ev.clientY - startY;
      row.style.transform = `translateY(${dy}px)`;
      const mid = rects[from].top + rects[from].height / 2 + dy;
      to = rects.findIndex((r) => mid < r.bottom);
      if (to < 0) to = rows.length - 1;
      rows.forEach((r, i) => {
        if (r === row) return;
        let shift = 0;
        if (from < to && i > from && i <= to) shift = -rects[from].height;
        if (from > to && i < from && i >= to) shift = rects[from].height;
        r.style.transform = shift ? `translateY(${shift}px)` : "";
      });
    };
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      handle.removeEventListener("pointercancel", up);
      rows.forEach((r) => { r.style.transform = ""; });
      row.classList.remove("dragging");
      if (to !== from) { haptic("medium"); onDrop(from, to); }
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up);
  });
}

// Feedback after the event.
function feedbackView(id) {
  const v = { kind: "feedback", id, title: "Feedback", data: null };
  v.render = async () => {
    fill(v.el, el("h1", { text: "Feedback" }), el("div", { class: "empty loading" }));
    if (!v.id) {
      try { v.id = (await api("/api/events/latest-past")).id; } catch (e) { return; }
      if (!v.id) { fill(v.el, el("div", { class: "notice", text: "No past event yet." })); return; }
    }
    try { v.data = await api(eventPath(v.id)); } catch (e) {
      if (e.status !== 401) fill(v.el, el("div", { class: "notice", text: e.message }));
      return;
    }
    v.title = `Feedback · ${v.data.meta.name}`;
    updateChrome();
    renderFeedback(v);
  };
  return v;
}

function saveFeedback(v, body, quiet) {
  return api(eventPath(v.id, "/feedback"), { method: "PUT", body }).then((r) => {
    v.data = r;
    if (!quiet) toast("Saved ✓");
    return r;
  }).catch((e) => { fail(e); return null; });
}

function feedbackRow(v, it, n) {
  asItem(it);
  it._render = (vv, x) => feedbackRow(vv, x, n);
  const outcome = el("div", { class: "seg" }, ["standout", "good", "weak"].map((o) => el("button", {
    type: "button", class: `seg-b ${o}${it.outcome === o ? " on" : ""}`, disabled: it.skipped || null,
    onclick: async () => { it.outcome = it.outcome === o ? "" : o; refresh(v, it); haptic(); await saveFeedback(v, { song_key: it.key, outcome: it.outcome }, true); } },
  { standout: "🌟 Standout", good: "👍 Good", weak: "😐 Weak" }[o])));
  const skip = el("label", { class: "skip" }, el("input", { type: "checkbox", checked: it.skipped || null,
    onchange: async (e) => { it.skipped = e.target.checked; if (it.skipped) it.outcome = ""; refresh(v, it); await saveFeedback(v, { song_key: it.key, skipped: it.skipped, outcome: it.outcome }, true); } }), " Skipped");
  const comment = el("input", { type: "text", placeholder: "How did it go?", autocomplete: "off" });
  comment.value = it.comment || "";
  let t = null;
  comment.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { it.comment = comment.value; saveFeedback(v, { song_key: it.key, comment: comment.value }, true); }, 800); });
  const row = el("div", { class: `item fb${it.skipped ? " skipped" : ""}` },
    el("div", { class: "top" }, el("span", { class: "num", text: `${n}.` }),
      titleLink(v, it),
      el("button", { type: "button", class: "rate", onclick: () => openRating(v, it) }, it.my_rating ? `⭐${it.my_rating}` : "☆"),
      saveButton(v, it, "small")),
    el("div", { class: "sub", text: [it.film, it.year, singers(it.singers)].filter(Boolean).join(" · ") }),
    outcome, el("div", { class: "fb-line" }, comment, skip));
  it.el = row;
  return row;
}

function renderFeedback(v) {
  const d = v.data;
  const area = (key, label, placeholder) => {
    const ta = el("textarea", { rows: 3, placeholder });
    ta.value = (d[key] || []).join("\n");
    let t = null;
    ta.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => saveFeedback(v, { [key]: ta.value.split("\n") }, true), 1000); });
    return el("div", { class: "field" }, el("label", { text: label }), ta);
  };
  const finish = el("button", { class: "btn wide", type: "button", onclick: async () => {
    finish.disabled = true;
    try {
      const r = await api(eventPath(v.id, "/finish"), { method: "POST", body: {} });
      v.data = r;
      renderFeedback(v);
      toast(r.text || "Feedback saved ✓");
      haptic("heavy");
    } catch (e) { fail(e); } finally { finish.disabled = false; }
  } }, d.status === "performed" ? "Save feedback again" : "Finish feedback");
  fill(v.el,
    el("h1", { text: d.meta.name }),
    el("div", { class: "seed-sub" }, [d.meta.date, d.meta.time].filter(Boolean).join(" · "), " ", statusBadge(d.status)),
    el("div", { class: "section-title", text: "Songs, in running order" }),
    el("div", { class: "list" }, d.playlist.length ? d.playlist.map((it, i) => feedbackRow(v, it, i + 1)) : el("div", { class: "empty", text: "No songs in this event." })),
    el("div", { class: "form-view" },
      area("requests", "Audience requests (one per line, added to your wishlist)", "e.g. Yeh Dosti"),
      area("notes", "Overall notes", "What worked, what to change")),
    el("p", { class: "hint", style: "margin:0 16px", text: "Finish updates times performed, crowd score and last performed, links songs that went well back to back, and sends one line to the chat. You can change feedback later and finish again." }),
    finish,
    doneButton());
}


// --- Daily challenge ---------------------------------------------------------------------------------

function challengeView(day) {
  const v = { kind: "challenge", title: "Challenge", day, data: null };
  v.render = () => loadChallenge(v, v.day);
  v.onShow = () => { if (v.data) loadChallenge(v, v.data.date, true); };   // back from ↪ Similar
  v.onItemChange = () => updateProgress(v);
  return v;
}

async function loadChallenge(v, day, keepScroll) {
  const y = window.scrollY;
  if (!v.data) fill(v.el, el("h1", { text: "🎤 Challenge" }), el("div", { class: "empty loading" }));
  let r;
  try { r = await api(`/api/challenge?${qs({ date: day })}`); } catch (e) {
    if (e.status !== 401) fill(v.el, el("h1", { text: "🎤 Challenge" }), el("div", { class: "notice", text: e.message }));
    return;
  }
  v.data = r;
  v.day = r.date;
  renderChallenge(v);
  if (keepScroll) window.scrollTo(0, y);
}

function updateProgress(v) {
  const items = v.data.items;
  const rated = items.filter((x) => x.rated).length;
  v.data.progress.rated = rated;
  if (v.bar) {
    v.bar.querySelector(".fill").style.width = `${items.length ? (100 * rated / items.length) : 0}%`;
    v.bar.querySelector(".label").textContent = `Rated ${rated} of ${items.length}`;
  }
}

function renderChallenge(v) {
  const d = v.data;
  if (d.empty) {
    fill(v.el, el("h1", { text: "🎤 Challenge" }),
      el("div", { class: "notice" }, "No challenge yet. The bot sends one every morning.",
        el("button", { class: "btn wide", type: "button", onclick: async (e) => {
          e.target.disabled = true; e.target.textContent = "Picking songs…";
          try { v.data = await api("/api/challenge/build", { method: "POST", body: {} }); renderChallenge(v); }
          catch (ex) { fail(ex); e.target.disabled = false; e.target.textContent = "Build today's challenge"; }
        } }, "Build today's challenge")),
      doneButton());
    return;
  }
  const i = d.dates.indexOf(d.date);
  const older = i >= 0 && i + 1 < d.dates.length ? d.dates[i + 1] : "";
  const newer = i > 0 ? d.dates[i - 1] : "";
  const dt = new Date(`${d.date}T12:00:00`);
  const label = dt.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
  for (const it of d.items) {
    it.hideLike = it.section === "catalog";   // ♥ needs a seed: only YouTube picks have one
    it._render = renderItem;
  }
  const section = (name, title) => {
    const items = d.items.filter((x) => x.section === name);
    return [el("div", { class: "section-title", text: title }),
      el("div", { class: "list" }, items.length ? items.map((it) => renderItem(v, it))
        : el("div", { class: "empty", text: name === "youtube" ? "No YouTube picks today (like or rate songs 8-10 to seed them)." : "Nothing to practise." }))];
  };
  v.bar = el("div", { class: "progress" }, el("div", { class: "track" }, el("div", { class: "fill" })), el("span", { class: "label" }));
  fill(v.el,
    el("h1", { text: "🎤 Challenge" }),
    el("div", { class: "datebar" },
      el("button", { type: "button", class: "icon", disabled: !older, "aria-label": "Previous day", onclick: () => loadChallenge(v, older) }, "‹"),
      el("b", { text: label }),
      el("button", { type: "button", class: "icon", disabled: !newer, "aria-label": "Next day", onclick: () => loadChallenge(v, newer) }, "›")),
    v.bar,
    ...section("catalog", "Practise from your catalog"),
    ...section("youtube", "New for you (YouTube)"),
    d.seeds && d.seeds.length ? el("p", { class: "hint", style: "margin:8px 16px", text: `YouTube picks seeded from: ${d.seeds.join(", ")}` }) : null,
    doneButton());
  updateProgress(v);
}

// --- Collections (spec §5B) -------------------------------------------------------------------------
// 📁 on every song row opens a sheet of tick boxes; the Collections tab lists
// them; a collection page plays, reorders, notes, and turns into an event.

const colls = { list: [], membership: {}, loaded: null };
const collPath = (id, rest = "") => `/api/collections/${encodeURIComponent(id)}${rest}`;
const EMOJIS = ["🎤", "🚗", "📚", "🌧️", "🎉", "💃", "🌙", "☀️", "💔", "❤️", "🔥", "🎂", "🪔", "🙏", "☕", "🎸", "🌊", "🏖️", "🕺", "🎶"];
const collLabel = (c) => `${c.emoji ? c.emoji + " " : ""}${c.name}`;
const songCount = (n) => `${n} song${n === 1 ? "" : "s"}`;

function applyOverview(r) {
  if (r && r.collections) colls.list = r.collections;
  if (r && r.membership) colls.membership = r.membership;
}

function loadColls(force) {
  if (!colls.loaded || force) {
    colls.loaded = api("/api/collections").then((r) => { applyOverview(r); return r; })
      .catch((e) => { colls.loaded = null; throw e; });
  }
  return colls.loaded;
}

function itemKeys(it) { return [...new Set([it.catalog_id, it.song_key, it.key].filter(Boolean))]; }
function songKey(it) { return it.catalog_id || it.song_key || it.key; }

// Active collections this song is in, in tab order.
function memberOf(it) {
  const ids = new Set(itemKeys(it).flatMap((k) => colls.membership[k] || []));
  return colls.list.filter((c) => !c.archived && ids.has(c.id));
}

function saveButton(v, it, cls) {
  const inAny = memberOf(it).length > 0;
  return el("button", { type: "button", class: `save${inAny ? " on" : ""}${cls ? " " + cls : ""}`, title: "Save to collection",
    "aria-label": inAny ? "In a collection: change" : "Save to collection", onclick: () => openCollect(v, it) }, "📁");
}

// Tiny 📁 badge with the collection emoji(s), on Similar and Challenge rows.
function collBadge(it) {
  const cs = memberOf(it);
  if (!cs.length) return null;
  return el("span", { class: "badge coll", title: cs.map(collLabel).join(", ") }, "📁", cs.map((c) => c.emoji || "•").join(""));
}

function addedFrom(v, it) {
  if (it.pinned) return "pinned";
  return { similar: "similar", challenge: "challenge", event: "event", feedback: "event" }[v && v.kind] || "catalog";
}

let collectCtx = null;

async function openCollect(v, it) {
  collectCtx = { v, it };
  $("collect-sub").textContent = it.title;
  fill($("collect-list"), el("div", { class: "empty loading" }));
  fill($("collect-new"));
  $("collect").hidden = false;
  updateChrome();
  try { await loadColls(true); } catch (e) { fail(e); }
  if (collectCtx && collectCtx.it === it) renderCollect();
}

function renderCollect() {
  const { v, it } = collectCtx;
  const inIds = new Set(memberOf(it).map((c) => c.id));
  const active = colls.list.filter((c) => !c.archived);
  fill($("collect-list"), active.length ? active.map((c) => el("label", { class: "ck-row" },
    el("input", { type: "checkbox", checked: inIds.has(c.id) || null,
      onchange: (e) => toggleCollect(v, it, c, e.target.checked) }),
    el("span", { class: "ck-emoji", text: c.emoji || "📁" }),
    el("span", { class: "ck-name", text: c.name }),
    el("span", { class: "ck-count", text: String(c.count) })))
    : [el("div", { class: "empty", text: "No collections yet." })]);
  fill($("collect-new"), el("button", { type: "button", class: "btn secondary new-coll", onclick: () => {
    fill($("collect-new"), collectionForm({ name: "", emoji: "" }, "Create and save", async (fields) => {
      const r = await api("/api/collections", { method: "POST", body: fields });
      applyOverview(r);
      const c = colls.list.find((x) => x.id === r.created);
      await toggleCollect(v, it, c, true);
    }));
  } }, "＋ New collection"));
}

$("collect-close").onclick = () => closeSheet("collect");
$("collect").addEventListener("click", (e) => { if (e.target.id === "collect") closeSheet("collect"); });

// Saves (or removes) straight away, with Undo in the toast.
async function toggleCollect(v, it, c, on, restore) {
  haptic();
  try {
    if (on) {
      const r = await api(collPath(c.id, "/items"), { method: "POST", body: Object.assign({
        song_key: songKey(it), added_from: addedFrom(v, it), title: it.title, film: it.film || "",
        karaoke_url: it.karaoke_url || "", video_url: it.video_url || "" }, restore || {}) });
      applyOverview(r);
      if (r.added) c.count += 1;
      if (r.job_id) followAdd(v, it, r.job_id);
      if (!restore) toast(`Saved to ${c.name} ✓`, () => toggleCollect(v, it, c, false));
    } else {
      const keys = itemKeys(it).filter((k) => (colls.membership[k] || []).includes(c.id));
      let removed = null;
      for (const k of keys) {
        const r = await api(collPath(c.id, `/items/${encodeURIComponent(k)}`), { method: "DELETE" });
        applyOverview(r);
        removed = r.removed;
      }
      c.count = Math.max(0, c.count - keys.length);
      if (!restore && removed) toast(`Removed from ${c.name}`, () => toggleCollect(v, it, c, true, {
        position: removed.position, note: removed.note, added_on: removed.added_on, added_from: removed.added_from }));
    }
  } catch (e) { fail(e); }
  refresh(v, it);
  if (!$("collect").hidden && collectCtx && collectCtx.it === it) renderCollect();
  if (v && v.kind === "collection") loadCollection(v, true);
}

// An outside song saved to a collection is being added to the catalog.
function followAdd(v, it, jobId) {
  const key = it.song_key || it.key;
  adding[key] = jobId;
  refresh(v, it);
  pollJob(jobId).then(async (j) => {
    delete adding[key];
    if (j.status === "done") {
      it.catalog_id = j.song_id;
      it.status = it.status || "wishlist";
      toast(`Added to catalog ✓ ${it.title}`);
    } else toast(`⚠️ Add failed: ${j.error || "unknown error"} (still saved)`);
    try { await loadColls(true); } catch (_) { /* keep the old map */ }
    refresh(v, it);
    if (v && v.kind === "collection" && !v.closed) loadCollection(v, true);
  });
}

// Name + emoji picker, used by the save sheet and the Collections tab.
function collectionForm(m, submitLabel, onSubmit) {
  let emoji = m.emoji || "";
  const name = el("input", { type: "text", placeholder: "Name, e.g. Rainy evening", maxlength: 60, autocomplete: "off" });
  name.value = m.name || "";
  const custom = el("input", { type: "text", class: "emoji-in", placeholder: "or type one", maxlength: 16, autocomplete: "off" });
  const picks = el("div", { class: "emoji-pick" }, EMOJIS.map((e) => el("button", { type: "button", class: e === emoji ? "on" : "",
    onclick: () => { emoji = emoji === e ? "" : e; custom.value = ""; mark(); } }, e)));
  const mark = () => { for (const b of picks.children) b.classList.toggle("on", b.textContent === emoji); };
  custom.addEventListener("input", () => { emoji = custom.value.trim(); mark(); });
  if (emoji && !EMOJIS.includes(emoji)) custom.value = emoji;
  const err = el("p", { class: "error", hidden: true });
  const save = el("button", { class: "btn wide-in", type: "submit" }, submitLabel);
  return el("form", { class: "coll-form", novalidate: true, onsubmit: async (e) => {
    e.preventDefault();
    err.hidden = true;
    save.disabled = true;
    try { await onSubmit({ name: name.value.trim(), emoji }); }
    catch (ex) {
      const fe = ex.body && ex.body.field_errors;
      err.hidden = false;
      err.textContent = fe ? Object.entries(fe).map(([k, msg]) => `${k}: ${msg}`).join(" · ") : ex.message;
    } finally { save.disabled = false; }
  } }, el("div", { class: "field" }, el("label", { text: "Name" }), name),
  el("div", { class: "field" }, el("label", { text: "Emoji" }), picks, custom), err, save);
}

function openCollEdit(title, form) {
  $("coll-edit-title").textContent = title;
  fill($("coll-edit-body"), form);
  $("coll-edit").hidden = false;
  updateChrome();
}
$("coll-edit-close").onclick = () => closeSheet("coll-edit");
$("coll-edit").addEventListener("click", (e) => { if (e.target.id === "coll-edit") closeSheet("coll-edit"); });

// The Collections tab.
function collectionsView() {
  const v = { kind: "collections", title: "Collections" };
  v.render = async () => {
    if (!v.drawn) fill(v.el, el("h1", { text: "📁 Collections" }), el("div", { class: "empty loading" }));
    try { await loadColls(true); } catch (e) { if (e.status !== 401) fill(v.el, el("div", { class: "notice", text: e.message })); return; }
    v.drawn = true;
    const active = colls.list.filter((c) => !c.archived);
    const archived = colls.list.filter((c) => c.archived);
    const row = (c, sortable) => el("div", { class: "item coll-row", "data-key": c.id, role: "button", tabindex: 0,
      onclick: (e) => { if (!e.target.closest(".handle")) push(collectionView(c.id)); } },
      el("div", { class: "top" },
        sortable ? el("span", { class: "handle", title: "Drag to reorder", "aria-label": "Drag to reorder" }, "≡") : null,
        el("span", { class: "coll-emoji", text: c.emoji || "📁" }),
        el("div", { class: "title", text: c.name }),
        el("span", { class: "sub", text: `${songCount(c.count)}${c.count ? ` · ${c.estimated ? "≈ " : ""}${fmtMin(c.total_sec)}` : ""}` })));
    const list = el("div", { class: "list playlist" }, active.length ? active.map((c) => row(c, active.length > 1))
      : el("div", { class: "empty", text: "No collections. Make one below." }));
    if (active.length > 1) makeSortable(list, async (from, to) => {
      const ids = active.map((c) => c.id);
      const [id] = ids.splice(from, 1);
      ids.splice(to, 0, id);
      try { applyOverview(await api("/api/collections/order", { method: "PUT", body: { ids: ids.concat(archived.map((c) => c.id)) } })); }
      catch (e) { fail(e); }
      v.render();
    });
    fill(v.el,
      el("h1", { text: "📁 Collections" }),
      el("p", { class: "hint", style: "margin:0 16px 8px", text: "Tap 📁 on any song to save it here. Drag ≡ to reorder." }),
      list,
      el("button", { class: "btn wide", type: "button", onclick: () => openCollEdit("New collection",
        collectionForm({ name: "", emoji: "" }, "Create", async (fields) => {
          applyOverview(await api("/api/collections", { method: "POST", body: fields }));
          closeSheet("coll-edit");
          toast(`Created ${collLabel(fields)} ✓`);
          v.render();
        })) }, "＋ New collection"),
      archived.length ? el("details", { class: "ideas" }, el("summary", { class: "section-title" }, `Archived (${archived.length})`),
        el("div", { class: "list" }, archived.map((c) => row(c, false)))) : null,
      doneButton());
  };
  v.onShow = () => v.render();
  return v;
}

// One collection.
function collectionView(id) {
  const v = { kind: "collection", id, title: "Collection", data: null, sort: "my" };
  v.render = () => loadCollection(v);
  v.onShow = () => loadCollection(v, true);
  return v;
}

async function loadCollection(v, keepScroll) {
  const y = window.scrollY;
  if (!v.data) fill(v.el, el("h1", { text: "📁" }), el("div", { class: "empty loading" }));
  let r;
  try { r = await api(collPath(v.id, `?${qs({ sort: v.sort })}`)); } catch (e) {
    if (e.status !== 401) fill(v.el, el("div", { class: "notice", text: e.message }));
    return;
  }
  if (v.closed) return;
  v.data = r;
  applyOverview({ membership: r.membership });
  v.title = collLabel(r.collection);
  updateChrome();
  renderCollection(v);
  if (keepScroll) window.scrollTo(0, y);
  for (const it of r.items) if (it.job_id && !adding[it.key]) followAdd(v, it, it.job_id);
}

function collRow(v, it, n) {
  it._render = (vv, x) => collRow(vv, x, n);
  const mine = v.sort === "my";
  const inQueue = queue && queue.v === v;
  const playing = inQueue && queue.q.current() && queue.q.current().key === it.key;
  const skipped = inQueue && queue.q.skipped.has(it.key);
  const badge = adding[it.key] ? el("span", { class: "badge adding", text: "adding…" })
    : it.catalog_id && it.status ? el("span", { class: `badge ${it.status}`, text: it.status })
      : !it.catalog_id ? el("span", { class: "badge", text: "outside" }) : null;
  const note = el("button", { type: "button", class: `note${it.note ? "" : " empty"}`, onclick: () => editNote(v, it, note) },
    it.note ? `📝 ${it.note}` : "＋ note");
  const row = el("div", { class: `item pl${playing ? " playing" : ""}`, "data-key": it.key },
    el("div", { class: "top" },
      mine ? el("span", { class: "handle", title: "Drag to reorder", "aria-label": "Drag to reorder" }, "≡") : null,
      el("span", { class: "num", text: playing ? "▶" : `${n}.` }),
      titleLink(v, it), badge, jobBadge(it), versionChips(v, it)),
    el("div", { class: "sub", text: [it.film, it.year, singers(it.singers), it.duration_sec ? fmtMin(+it.duration_sec).replace(" min", "′") : ""].filter(Boolean).join(" · ") }),
    skipped ? el("button", { type: "button", class: "badge warn skip-yt", onclick: () => openYouTube(primaryUrl(it)) }, "Skipped · ↗ open in YouTube") : null,
    note,
    el("div", { class: "bottom" },
      el("div", { class: "meta" }, energyBar(it.energy), it.tempo_class ? el("span", { text: it.tempo_class }) : null),
      el("div", { class: "actions" },
        el("button", { type: "button", class: "rate", "aria-label": "Rating", onclick: () => openRating(v, it) }, it.my_rating ? `⭐${it.my_rating}` : "☆"),
        el("button", { type: "button", title: "Similar", "aria-label": "Similar", onclick: () => push(similarView({
          seed: it.catalog_id || it.title, url: it.catalog_id ? "" : (it.video_url || ""), title: it.title,
          karaoke: it.catalog_id ? "" : (it.karaoke_url || "") })) }, "↪"),
        el("button", { type: "button", title: "Edit", "aria-label": "Edit", onclick: () => openEdit(v, it) }, "✎"),
        saveButton(v, it),
        el("button", { type: "button", class: "x", title: "Remove from this collection", "aria-label": "Remove",
          onclick: () => removeFromColl(v, it) }, "✕"))));
  swipeToRemove(row, () => removeFromColl(v, it));
  it.el = row;
  return row;
}

function editNote(v, it, btn) {
  const input = el("input", { type: "text", class: "note-in", maxlength: 200, placeholder: "Short note (key, who sings, …)", autocomplete: "off" });
  input.value = it.note || "";
  let finished = false;
  const save = async () => {
    if (finished) return;
    finished = true;
    const note = input.value.trim();
    if (note !== (it.note || "")) {
      try {
        const r = await api(collPath(v.id, `/items/${encodeURIComponent(it.key)}/note`), { method: "PUT", body: { note } });
        it.note = r.note;
        toast("Note saved ✓");
      } catch (e) { fail(e); }
    }
    refresh(v, it);
  };
  input.addEventListener("blur", save);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); save(); }
    if (e.key === "Escape") { finished = true; refresh(v, it); }
  });
  btn.replaceWith(input);
  input.focus();
}

// Swipe a row left to take it out of the collection.
function swipeToRemove(row, onSwipe) {
  let sx = 0, sy = 0, dx = 0, on = false, pid = null;
  row.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button, input, .handle")) return;
    sx = e.clientX; sy = e.clientY; dx = 0; on = true; pid = e.pointerId;
  });
  row.addEventListener("pointermove", (e) => {
    if (!on || e.pointerId !== pid) return;
    dx = e.clientX - sx;
    if (Math.abs(e.clientY - sy) > 24 && Math.abs(dx) < 24) { on = false; row.style.transform = ""; return; }
    if (dx < -8) { row.classList.add("swiping"); row.style.transform = `translateX(${Math.max(dx, -160)}px)`; }
  });
  const end = () => {
    if (!on) return;
    on = false;
    row.style.transform = "";
    if (row.classList.contains("swiping")) {
      setTimeout(() => row.classList.remove("swiping"), 0);   // swallow the click that follows
      if (dx < -90) { haptic("medium"); onSwipe(); }
    }
  };
  row.addEventListener("pointerup", end);
  row.addEventListener("pointercancel", () => { on = false; row.style.transform = ""; row.classList.remove("swiping"); });
  row.addEventListener("click", (e) => { if (row.classList.contains("swiping")) { e.preventDefault(); e.stopPropagation(); } }, true);
}

async function removeFromColl(v, it) {
  let r;
  try { r = await api(collPath(v.id, `/items/${encodeURIComponent(it.key)}`), { method: "DELETE" }); } catch (e) { return fail(e); }
  applyOverview(r);
  const was = r.removed;
  await loadCollection(v, true);
  toast(`Removed ${it.title}`, async () => {
    try {
      applyOverview(await api(collPath(v.id, "/items"), { method: "POST", body: { song_key: was.song_key,
        added_from: was.added_from, note: was.note, position: was.position, added_on: was.added_on, title: it.title,
        film: it.film || "", karaoke_url: it.karaoke_url || "", video_url: it.video_url || "" } }));
      loadCollection(v, true);
    } catch (e) { fail(e); }
  });
}

async function moveInColl(v, from, to) {
  const keys = v.data.items.map((x) => x.key);
  const [k] = keys.splice(from, 1);
  keys.splice(to, 0, k);
  try {
    v.data = await api(collPath(v.id, "/order"), { method: "PUT", body: { keys } });
    const y = window.scrollY;
    renderCollection(v);
    window.scrollTo(0, y);
  } catch (e) { fail(e); loadCollection(v, true); }
}

function renderCollection(v) {
  const d = v.data;
  const c = d.collection;
  const sorts = [["my", "My order"], ["rating", "Rating"], ["energy", "Energy"], ["recent", "Recently added"]];
  const list = el("div", { class: "list playlist" }, d.items.length ? d.items.map((it, i) => collRow(v, it, i + 1))
    : el("div", { class: "empty", text: "Empty. Tap 📁 on any song (Similar, Challenge, events) to save it here." }));
  if (v.sort === "my" && d.items.length > 1) makeSortable(list, (from, to) => moveInColl(v, from, to));
  const has = d.items.length > 0;
  fill(v.el,
    el("h1", { text: collLabel(c) }),
    el("div", { class: "seed-sub" }, `${songCount(c.count)}${has ? ` · ${d.estimated ? "≈ " : ""}${fmtMin(d.total_sec)}` : ""} `,
      c.archived ? el("span", { class: "badge", text: "archived" }) : null, " ",
      el("button", { type: "button", class: "link", onclick: () => editCollection(v) }, "✎ Edit")),
    c.description ? el("p", { class: "hint", style: "margin:0 16px 6px", text: c.description }) : null,
    el("div", { class: "pager" },
      el("button", { class: "btn", type: "button", disabled: !has, onclick: () => playAll(v) }, "▶ Play all"),
      el("button", { class: "btn secondary", type: "button", disabled: !has, onclick: () => turnIntoEvent(v) }, "📅 Turn into event")),
    el("div", { class: "pager" },
      el("button", { class: "btn secondary", type: "button", disabled: !has, onclick: () => copyColl(v, false) }, "📋 Copy as text"),
      el("button", { class: "btn secondary", type: "button", disabled: !has, onclick: () => copyColl(v, true) }, "↗ Share")),
    has ? el("div", { class: "chips sortbar" }, sorts.map(([k, label]) => el("button", { type: "button",
      class: `chip${v.sort === k ? " on" : ""}`, onclick: () => { v.sort = k; loadCollection(v, true); } }, label))) : null,
    el("div", { class: "section-title" }, v.sort === "my" && d.items.length > 1 ? "Songs · drag ≡ to reorder, swipe ← to remove" : "Songs"),
    list,
    el("div", { class: "pager" },
      el("button", { class: "btn secondary", type: "button", onclick: () => archiveCollection(v, !c.archived) }, c.archived ? "Unarchive" : "🗄 Archive"),
      el("button", { class: "btn secondary danger", type: "button", onclick: () => deleteCollection(v) }, "🗑 Delete")),
    doneButton());
}

function editCollection(v) {
  openCollEdit("Edit collection", collectionForm(v.data.collection, "Save", async (fields) => {
    applyOverview(await api(collPath(v.id), { method: "PUT", body: { fields } }));
    closeSheet("coll-edit");
    toast("Saved ✓");
    loadCollection(v, true);
  }));
}

async function archiveCollection(v, archived) {
  const name = v.data.collection.name;
  try { applyOverview(await api(collPath(v.id), { method: "PUT", body: { fields: { archived } } })); } catch (e) { return fail(e); }
  if (!archived) { toast(`${name} is back ✓`); loadCollection(v, true); return; }
  pop();
  toast(`Archived ${name}`, () => api(collPath(v.id), { method: "PUT", body: { fields: { archived: false } } })
    .then((r) => { applyOverview(r); const top = topView(); if (top && top.kind === "collections") top.render(); }).catch(fail));
}

async function deleteCollection(v) {
  const c = v.data.collection;
  if (!(await confirmBox(`Delete the collection "${c.name}"? Only the list goes; its ${songCount(c.count)} stay in your catalog.`))) return;
  try {
    applyOverview(await api(collPath(v.id), { method: "DELETE" }));
    pop();
    toast(`Deleted ${c.name}`);
  } catch (e) { fail(e); }
}

async function turnIntoEvent(v) {
  const c = v.data.collection;
  if (!(await confirmBox(`Create an Event Planner draft "${c.name}" with these ${songCount(c.count)}, in this order? The collection stays as it is.`))) return;
  try {
    const r = await api(collPath(v.id, "/event"), { method: "POST", body: {} });
    haptic();
    push(eventView(r.event_id));
    toast(`Event draft created ✓ dated ${r.date}: change it in ✎ Details`);
  } catch (e) { fail(e); }
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (_) { /* older WebView */ }
  const ta = el("textarea", { style: "position:fixed;top:-1000px;opacity:0" });
  ta.value = text;
  document.body.append(ta);
  ta.select();
  let copied = false;
  try { copied = document.execCommand("copy"); } catch (_) { /* no luck */ }
  ta.remove();
  return copied;
}

async function copyColl(v, share) {
  let r;
  try { r = await api(collPath(v.id, "/text")); } catch (e) { return fail(e); }
  if (share) {
    // Telegram's own share picker (choose a chat); the text goes in as the message.
    const link = `https://t.me/share/url?url=${encodeURIComponent(r.text)}`;
    if (WA && WA.openTelegramLink) { WA.openTelegramLink(link); return; }
    if (navigator.share) { navigator.share({ text: r.text }).catch(() => {}); return; }
  }
  toast(await copyText(r.text) ? "Copied ✓ Paste it in any chat" : "⚠️ Couldn't copy here");
}

// --- Play all ------------------------------------------------------------------------------------
// The queue logic (order, skipping) is KG.PlayQueue in player.js (unit-tested).

let queue = null;      // {q: KG.PlayQueue, v}
let isPlaying = false;

function playAll(v) {
  const items = v.data.items.map((it) => ({ key: it.key, url: primaryUrl(it), it }));
  stopQueue();
  const q = new KG.PlayQueue(items, (id) => embedCache.has(id));
  queue = { q, v };
  document.body.classList.add("queue");
  const first = q.start(0);
  if (!first) { stopQueue(); toast("None of these can play inside the app"); return; }
  if (q.skipped.size) toast(`Skipping ${songCount(q.skipped.size)} that can't play here`);
  openPlayer(first.it, v, { queued: true });
}

function queueGo(dir) {
  if (!queue) return;
  const nx = dir > 0 ? queue.q.next() : queue.q.prev();
  if (!nx) {
    const cur = queue.q.current();
    if (dir > 0 && cur && queue.q.skipped.has(cur.key)) closePlayer();   // the last song couldn't play: stop
    else refreshQueue();
    if (dir > 0) toast("End of the collection");
    return;
  }
  openPlayer(nx.it, queue.v, { queued: true });
}

// A queued song couldn't play: mark it, then move on.
function queueSkip(it) {
  queue.q.markBlocked(it.key);
  refreshQueue();
  const cur = playerCtx;
  toast(`Can't play "${it.title}" here: skipped`);
  setTimeout(() => { if (queue && playerCtx === cur) queueGo(1); }, 1500);
}

function onYTState(st) {
  if (st === 1) setPlaying(true);            // playing
  else if (st === 2) setPlaying(false);      // paused
  else if (st === 0) {                       // ended
    setPlaying(false);
    if (queue && playerCtx && playerCtx.queued) queueGo(1);
  }
}

function setPlaying(on) {
  isPlaying = on;
  for (const b of document.querySelectorAll(".q-toggle")) b.textContent = on ? "⏸" : "▶";
}

function refreshQueue() {
  if (!queue) return;
  const { at, of } = queue.q.position();
  for (const b of document.querySelectorAll(".q-prev")) b.disabled = !queue.q.hasPrev;
  for (const b of document.querySelectorAll(".q-next")) b.disabled = !queue.q.hasNext;
  for (const s of document.querySelectorAll(".q-pos")) s.textContent = `${at} of ${of}`;
  const v = queue.v;
  if (v && v.data && !v.closed) for (const it of v.data.items) refresh(v, it);
}

function stopQueue() {
  if (!queue) return;
  const v = queue.v;
  queue = null;
  document.body.classList.remove("queue");
  if (v && v.data && !v.closed) for (const it of v.data.items) refresh(v, it);
}

for (const b of document.querySelectorAll(".q-prev")) b.onclick = () => queueGo(-1);
for (const b of document.querySelectorAll(".q-next")) b.onclick = () => queueGo(1);
for (const b of document.querySelectorAll(".q-toggle")) b.onclick = () => { if (isPlaying) player.pause(); else player.resume(); };

// --- boot -------------------------------------------------------------------------------------------

async function boot() {
  if (WA) {
    document.documentElement.setAttribute("data-tg", "");
    WA.ready();
    WA.expand();
    if (WA.BackButton) WA.BackButton.onClick(onBack);
    // Vertical swipes scroll lists and drag playlist rows instead of closing the app.
    try { if (WA.disableVerticalSwipes && WA.isVersionAtLeast("7.7")) WA.disableVerticalSwipes(); } catch (_) { /* old client */ }
  }
  // Best effort: a summary line when Telegram hides or closes the app without Done.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") { player.pause(); closeSession(true); }
  });
  try { if (WA && WA.onEvent) WA.onEvent("deactivated", () => player.pause()); } catch (_) { /* old client */ }
  window.addEventListener("pagehide", () => closeSession(true));

  push(homeView());
  try { await loadColls(); } catch (_) { /* rows show an empty 📁 until it loads */ }
  const code = new URLSearchParams(location.search).get("start") || (WA && WA.initDataUnsafe && WA.initDataUnsafe.start_param) || "";
  if (!code) return;
  try {
    const s = await api(`/api/start/${encodeURIComponent(code)}`);
    if (s.view === "similar") push(similarView({ seed: s.seed, url: s.url, title: s.seed || "YouTube link" }));
    else if (s.view === "events") push(eventsView());
    else if (s.view === "challenge") push(challengeView(s.seed || ""));
    else if (s.view === "new_event") push(eventFormView(null));
    else if (s.view === "event") { push(eventsView()); push(eventView(s.seed)); }
    else if (s.view === "feedback") { push(eventsView()); push(feedbackView(s.seed)); }
    else if (s.view === "collections") push(collectionsView());
    else if (s.view === "collection") { push(collectionsView()); push(collectionView(s.seed)); }
    else if (s.view === "tracks") {
      const [ref, version] = (s.seed || "").split("#");
      const r = await api(`/api/tracks/resolve?${qs({ ref })}`);
      openPlayer(r.item, topView());
      openTracks(false, version || "");
    }
  } catch (e) { if (e.status !== 401) toast(e.message); }
}

boot();
