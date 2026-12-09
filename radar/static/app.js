// Radar Mini App. All text from the server is set with textContent (never innerHTML),
// because titles and excerpts come from the web.
"use strict";
const tg = window.Telegram ? window.Telegram.WebApp : null;
if (tg) { tg.ready(); tg.expand(); }
const initData = tg ? tg.initData : "";
const params = new URLSearchParams(location.search);
const digestParam = params.get("d");
const main = document.getElementById("main");
let tab = "today";

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}
function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.style.display = "block";
  clearTimeout(toast.h); toast.h = setTimeout(() => { t.style.display = "none"; }, 1800);
}
function haptic(kind) { try { tg && tg.HapticFeedback.impactOccurred(kind || "light"); } catch (e) {} }
async function api(path, body) {
  const opt = { headers: { "X-Telegram-Init-Data": initData } };
  if (body) { opt.method = "POST"; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  const j = await r.json().catch(() => ({}));
  if (!r.ok || j.success === false) throw new Error(j.error || ("HTTP " + r.status));
  return j;
}
function openLink(url) {
  if (!/^https?:\/\//i.test(url)) return;
  if (tg) tg.openLink(url); else window.open(url, "_blank", "noopener");
}

// ------------------------------------------------------------------ cards
function card(it, opts) {
  const c = el("div", "card");
  const meta = el("div", "meta");
  if (it.n) meta.appendChild(el("span", null, "#" + it.n));
  meta.appendChild(el("span", null, it.source));
  if (it.tag) meta.appendChild(el("span", "tag", it.tag));
  if (it.mentions > 1) meta.appendChild(el("span", null, "· on " + it.mentions + " sources"));
  if (opts.showScore) meta.appendChild(el("span", null, "· score " + it.prescore));
  c.appendChild(meta);

  const a = el("a", "title", it.title);
  a.href = "#";
  a.addEventListener("click", (e) => { e.preventDefault(); openLink(it.url); });
  c.appendChild(a);
  if (it.why) c.appendChild(el("div", "why", it.why));
  else if (it.excerpt) c.appendChild(el("div", "excerpt", it.excerpt));

  const row = el("div", "row");
  const up = el("button", "btn up" + (it.feedback === 1 ? " on" : ""), "👍");
  const down = el("button", "btn down" + (it.feedback === -1 ? " on" : ""), "👎");
  async function vote(v) {
    const verdict = it.feedback === v ? "clear" : (v === 1 ? "up" : "down");
    try {
      await api("/api/feedback", { id: it.id, verdict });
      it.feedback = verdict === "clear" ? 0 : v;
      up.classList.toggle("on", it.feedback === 1); down.classList.toggle("on", it.feedback === -1);
      haptic();
    } catch (e) { toast(e.message); }
  }
  up.addEventListener("click", () => vote(1));
  down.addEventListener("click", () => vote(-1));
  row.appendChild(up); row.appendChild(down);

  const read = el("button", "btn", "Read");
  read.addEventListener("click", () => openReader(it));
  row.appendChild(read);

  const save = el("button", "btn" + (it.saved ? " done" : ""), it.saved ? "Saved" : "Save");
  save.addEventListener("click", async () => {
    if (it.saved) return;
    try { await api("/api/save", { id: it.id }); it.saved = true; save.textContent = "Saved"; save.classList.add("done"); toast("Added to reading list"); }
    catch (e) { toast(e.message); }
  });
  row.appendChild(save);

  const idea = el("button", "btn" + (it.idea ? " done" : ""), it.idea ? "Idea ✓" : "Idea");
  idea.addEventListener("click", () => {
    if (c.querySelector("textarea")) return;
    const box = el("textarea"); box.rows = 2; box.placeholder = "Post angle (optional: blank uses the why line)";
    const ok = el("button", "btn primary", "Add to ideas");
    ok.addEventListener("click", async () => {
      try { await api("/api/idea", { id: it.id, angle: box.value }); it.idea = true; idea.textContent = "Idea ✓"; idea.classList.add("done"); box.remove(); ok.remove(); toast("Added to ideas"); }
      catch (e) { toast(e.message); }
    });
    c.appendChild(box); c.appendChild(ok); box.focus();
  });
  row.appendChild(idea);
  c.appendChild(row);
  return c;
}

// ------------------------------------------------------------------ reader
async function openReader(it) {
  const r = document.getElementById("reader");
  r.replaceChildren(el("div", "note", "Loading…"));
  r.style.display = "block"; r.scrollTop = 0;
  if (tg) { tg.BackButton.show(); tg.BackButton.onClick(closeReader); }
  try {
    const j = await api("/api/item?id=" + it.id);
    const text = (j.item.content || "").replace(/^<untrusted[^>]*>\n?/, "").replace(/\n?<\/untrusted>$/, "");
    r.replaceChildren();
    r.appendChild(el("div", "meta", it.source));
    r.appendChild(el("h2", null, it.title));
    r.appendChild(el("pre", null, text || "(no text: open the original)"));
  } catch (e) { r.replaceChildren(el("div", "note", e.message)); }
  const bar = el("div", "bar");
  const back = el("button", "btn", "← Back"); back.addEventListener("click", closeReader);
  const orig = el("button", "btn primary", "Open original"); orig.addEventListener("click", () => openLink(it.url));
  bar.appendChild(back); bar.appendChild(orig); r.appendChild(bar);
}
function closeReader() {
  document.getElementById("reader").style.display = "none";
  if (tg) { tg.BackButton.hide(); tg.BackButton.offClick(closeReader); }
}

// ------------------------------------------------------------------ tabs
async function showToday() {
  const j = await api("/api/today" + (digestParam ? "?d=" + encodeURIComponent(digestParam) : ""));
  main.replaceChildren();
  if (!j.digest) { main.appendChild(el("div", "empty", "No digest yet. Say “digest now” in the chat.")); return; }
  main.appendChild(el("div", "note", (j.digest.mode === "weekly" ? "Weekly digest · " : "Digest · ") + j.digest.day +
    " · 👍/👎 teaches the ranking"));
  j.items.forEach((it) => main.appendChild(card(it, {})));
  if (j.digest.post_angle) {
    const a = el("div", "angle"); a.appendChild(el("b", null, "Post angle of the day")); a.appendChild(document.createTextNode(j.digest.post_angle));
    main.appendChild(a);
  }
}
async function showWeek() {
  const j = await api("/api/week");
  main.replaceChildren();
  main.appendChild(el("div", "note", "Shortlisted this week but not in a digest. Rate a few: it trains tomorrow's pick."));
  if (!j.items.length) main.appendChild(el("div", "empty", "Nothing waiting."));
  j.items.forEach((it) => main.appendChild(card(it, { showScore: true })));
  if (j.cfps && j.cfps.length) {
    main.appendChild(el("h3", null, "CFPs closing soon"));
    j.cfps.forEach((c) => {
      const k = el("div", "card");
      const a = el("a", "title", c.name); a.href = "#";
      a.addEventListener("click", (e) => { e.preventDefault(); openLink(c.url); });
      k.appendChild(a); k.appendChild(el("div", "meta", "closes " + c.cfp_end + (c.where ? " · " + c.where : "")));
      main.appendChild(k);
    });
  }
}
async function showInterests() {
  const j = await api("/api/interests");
  main.replaceChildren();
  main.appendChild(el("div", "note", "▲ moves a topic up a tier, ▼ down. The number after a topic is what your 👍/👎 taught it."));
  const add = el("div", "card");
  const inp = el("input"); inp.type = "text"; inp.placeholder = "Add a topic, e.g. durable execution";
  const row = el("div", "row");
  const more = el("button", "btn primary", "More of this"); const less = el("button", "btn", "Less of this");
  async function addTopic(action) {
    if (!inp.value.trim()) return;
    try { const r = await api("/api/interest", { action, topic: inp.value.trim() }); toast(r.topic + " → " + r.now); showInterests(); }
    catch (e) { toast(e.message); }
  }
  more.addEventListener("click", () => addTopic("more")); less.addEventListener("click", () => addTopic("less"));
  row.appendChild(more); row.appendChild(less); add.appendChild(inp); add.appendChild(row); main.appendChild(add);

  j.tiers.forEach((t) => {
    main.appendChild(el("h3", null, t.name + " (" + (t.weight > 0 ? "+" : "") + t.weight + ")"));
    const box = el("div");
    t.terms.forEach((term) => {
      const r = el("div", "term");
      const name = el("span", null, term.name);
      if (term.learned) name.appendChild(el("span", "l", (term.learned > 0 ? "+" : "") + term.learned));
      const btns = el("div", "row");
      const u = el("button", "btn", "▲"), d = el("button", "btn", "▼");
      u.addEventListener("click", async () => { try { await api("/api/interest", { action: "more", topic: term.name }); showInterests(); } catch (e) { toast(e.message); } });
      d.addEventListener("click", async () => { try { await api("/api/interest", { action: "less", topic: term.name }); showInterests(); } catch (e) { toast(e.message); } });
      btns.appendChild(u); btns.appendChild(d); r.appendChild(name); r.appendChild(btns); box.appendChild(r);
    });
    main.appendChild(box);
  });
  main.appendChild(el("h3", null, "Sources (weight + learned)"));
  const sb = el("div");
  j.sources.forEach((s) => {
    const r = el("div", "term"); const n = el("span", null, s.name);
    n.appendChild(el("span", "l", s.weight + (s.learned ? (s.learned > 0 ? " +" : " ") + s.learned : "")));
    r.appendChild(n); sb.appendChild(r);
  });
  main.appendChild(sb);
}

async function show(name) {
  tab = name;
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  main.replaceChildren(el("div", "empty", "Loading…"));
  try {
    if (name === "today") await showToday();
    else if (name === "week") await showWeek();
    else await showInterests();
  } catch (e) {
    main.replaceChildren(el("div", "empty", e.message === "open Radar from the Telegram button"
      ? "Open Radar from the button in the Telegram chat." : "Couldn't load: " + e.message));
  }
  window.scrollTo(0, 0);
}
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => show(b.dataset.tab)));
show("today");
