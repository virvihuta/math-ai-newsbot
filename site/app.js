"use strict";

// Reads data/index.json and data/days/<date>.json (written by the bot) and renders them.
// All story text comes from the web and a model, so it is only ever set with textContent.

const TZ = "Europe/Rome";
const PAST_PAGE = 14;            // past days shown before "Show older days"
const STALE_MS = 5 * 60 * 1000;  // reload when the app comes back after this long

const $ = (id) => document.getElementById(id);
const dayCache = new Map();
let pastDays = [];
let pastShown = 0;
let lastLoad = 0;
let updatedAt = null;            // when new results last arrived (data/index.json "updated")
let filter = "all";              // all | math | ai
let claudeTemplate = null;       // prompts/copy_for_claude.txt, loaded ahead so copying needs no wait
try { filter = localStorage.getItem("filter") || "all"; } catch { /* private mode */ }

// --- small helpers ------------------------------------------------------------

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function safeUrl(u) {
  try {
    const url = new URL(u);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

function host(u) {
  try { return new URL(u).hostname.replace(/^www\./, ""); } catch { return ""; }
}

function extLink(url, text, cls) {
  const href = safeUrl(url);
  if (!href) return el("span", { class: cls }, text);
  return el("a", { href, class: cls, target: "_blank", rel: "noopener noreferrer" }, text);
}

function romeToday() {
  // en-CA formats as YYYY-MM-DD
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" })
    .format(new Date());
}

function fmtDay(isoDate) {
  const [y, m, d] = isoDate.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d, 12))
    .toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
}

function fmtTime(isoDateTime) {
  return new Date(isoDateTime).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TZ });
}

function plural(n, word, many = `${word}s`) {
  return `${n} ${n === 1 ? word : many}`;
}

function ago(ms) {
  const min = Math.round(ms / 60000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  const h = Math.floor(min / 60);
  if (h < 24) return `${h} h ago`;
  return `${plural(Math.floor(h / 24), "day")} ago`;
}

function showUpdated() {
  const box = $("updated");
  if (!updatedAt) {
    box.textContent = "No runs yet";
    return;
  }
  const date = updatedAt.slice(0, 10);
  const age = Date.now() - new Date(updatedAt).getTime();
  const day = date === romeToday() ? "today" : fmtDay(date);
  box.textContent = `Last updated ${day} ${fmtTime(updatedAt)} · ${ago(age)}`;
  box.classList.toggle("stale", age > 26 * 3600 * 1000);  // no new digest for over a day
}

async function getJSON(path) {
  const r = await fetch(path, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.json();
}

async function loadDay(date) {
  if (!dayCache.has(date)) dayCache.set(date, getJSON(`data/days/${date}.json`));
  try {
    return await dayCache.get(date);
  } catch (err) {
    dayCache.delete(date);
    throw err;
  }
}

function toast(text) {
  const t = $("toast");
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), 1800);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = el("textarea", { readonly: "" });
    Object.assign(ta.style, { position: "fixed", top: "0", opacity: "0" }); // CSSOM, allowed by the CSP
    ta.value = text;
    document.body.append(ta);
    ta.select();
    ta.setSelectionRange(0, text.length);
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    ta.remove();
    return ok;
  }
}

// --- one story ------------------------------------------------------------------
// Stories saved before 22 Dec 2026 have no headline, tags or badges: fall back gracefully.

function topicsOf(s) {
  if (Array.isArray(s.topics) && s.topics.length) return s.topics.filter((t) => t === "math" || t === "ai");
  return (s.areas || []).some((a) => a === "AI" || a === "machine learning") ? ["ai"] : ["math"];
}

function badgesOf(s) {
  if (Array.isArray(s.badges)) return s.badges;
  return s.hype_risk === "high" ? ["unverified"] : [];
}

// getText runs inside the tap, with no waiting before the copy: phones only allow
// copying straight from a tap. It returns [text, toast message].
function copyButton(label, getText, cls = "copy") {
  const btn = el("button", { class: cls, type: "button" }, label);
  btn.addEventListener("click", async (e) => {
    e.stopPropagation();
    const [text, message] = getText();
    const ok = await copyText(text || "");
    btn.textContent = ok ? "Copied ✓" : "Copy failed";
    btn.classList.toggle("done", ok);
    if (ok) toast(message);
    setTimeout(() => { btn.textContent = label; btn.classList.remove("done"); }, 1800);
  });
  return btn;
}

function claudeButton(s, foundAt) {
  return copyButton("Copy for Claude", () => {
    const opts = { topics: topicsOf(s), badges: badgesOf(s), foundAt };
    if (claudeTemplate == null) {
      return [CopyForClaude.storyBlock(s, opts), "Copied the story only: the prompt didn't load. Tap ↻"];
    }
    return [CopyForClaude.claudePrompt(claudeTemplate, s, opts), "Copied for Claude: paste it in a new chat"];
  }, "copy alt");
}

async function loadClaudeTemplate() {
  try {
    const r = await fetch("prompts/copy_for_claude.txt", { cache: "no-cache" });
    if (r.ok) claudeTemplate = await r.text();
  } catch { /* offline: keep the copy we have, if any */ }
}

function storyCard(s, { alertLabel, foundAt } = {}) {
  const topics = topicsOf(s);
  const flags = Array.isArray(s.flags) ? s.flags : [];
  const card = el("details", { class: alertLabel ? "story alert" : "story", "data-topics": topics.join(" ") });

  // The closed card: tag, badges, headline. Enough to know what it is.
  card.append(el("summary", {},
    el("div", { class: "chips" },
      alertLabel ? el("span", { class: "breaking" }, alertLabel) : null,
      topics.map((t) => el("span", { class: `topic ${t}` }, t === "ai" ? "AI" : "Math")),
      badgesOf(s).map((b) => el("span", { class: `badge ${b.replace(/\s+/g, "-")}` }, b))),
    el("p", { class: "headline" }, s.headline || s.title)));

  // The open card: everything needed to decide and to film.
  const isPaper = s.primary && s.primary.is_paper;
  const url = s.primary && s.primary.url;
  const risk = ["low", "medium", "high"].includes(s.hype_risk) ? s.hype_risk : "medium";
  const links = (s.links || []).filter((l) => safeUrl(l.url));

  card.append(el("div", { class: "details" },
    s.one_liner ? el("p", { class: "one-liner" }, s.one_liner) : null,

    el("div", { class: "block" },
      el("p", { class: "label" }, "Why it matters"),
      el("p", {}, s.why_it_matters)),

    el("div", { class: "block source" },
      el("p", { class: "label" }, isPaper ? "Primary source" : "Source: coverage only, no paper found"),
      el("p", {}, extLink(url, `${host(url) || "link"} ↗`)),
      el("p", { class: "orig-title" }, s.title)),

    el("div", { class: "block hook" },
      el("p", { class: "label" }, "Reel hook"),
      el("p", { class: "hook-line" }, s.hook),
      s.crazy_part ? el("p", { class: "crazy" }, el("strong", {}, "Here's the crazy part. "), s.crazy_part) : null,
      el("div", { class: "actions" },
        copyButton("Copy hook", () => [s.hook, "Hook copied"]),
        claudeButton(s, foundAt))),

    flags.length
      ? el("div", { class: "block redflags" },
        el("p", { class: "label" }, `⚠ Red flags: check before posting`),
        el("ul", {}, flags.map((f) => el("li", {}, f))),
        el("p", { class: "verdict" }, `${s.verification_label || "Unrated"} · hype risk: ${risk}`))
      : el("div", { class: "block noflags" },
        `No automatic red flags. ${s.verification_label || ""} · hype risk: ${risk}. Still read the source.`),

    links.length ? el("div", { class: "more-links" }, links.map((l) => extLink(l.url, `${l.label} ↗`))) : null,
    el("p", { class: "byline" },
      `${(s.sources || []).join(" + ")} · written by ${s.written_by === "rules" ? "rules (no model)" : s.written_by}`)));
  return card;
}

function storyList(cards, emptyText) {
  return el("div", { class: "stories" }, cards.length ? cards : el("p", { class: "empty" }, emptyText));
}

// --- the Math / AI filter -------------------------------------------------------

function applyFilter() {
  for (const b of document.querySelectorAll(".filters button")) {
    b.setAttribute("aria-pressed", String(b.dataset.filter === filter));
  }
  for (const card of document.querySelectorAll(".story")) {
    card.hidden = filter !== "all" && !card.dataset.topics.split(" ").includes(filter);
  }
  for (const list of document.querySelectorAll(".stories")) {
    const cards = [...list.querySelectorAll(":scope > .story")];
    let note = list.querySelector(":scope > .filter-empty");
    if (!cards.length) continue;
    if (cards.every((c) => c.hidden)) {
      if (!note) list.append(note = el("p", { class: "empty filter-empty" }));
      note.textContent = `No ${filter === "ai" ? "AI" : "math"} stories here.`;
      note.hidden = false;
    } else if (note) {
      note.hidden = true;
    }
  }
}

function setFilter(value) {
  filter = value;
  try { localStorage.setItem("filter", value); } catch { /* private mode */ }
  applyFilter();
}

// --- runs ---------------------------------------------------------------------------

function metaLine(run, prefix) {
  const m = run.meta || {};
  const scanned = Object.values(m.scanned || {}).reduce((a, b) => a + b, 0);
  const parts = [prefix];
  if (scanned) parts.push(`scanned ${scanned.toLocaleString("en-GB")} items`);
  if (m.unavailable && m.unavailable.length) parts.push(`unavailable: ${m.unavailable.join(", ")}`);
  if (m.cost_usd) parts.push(`model cost $${m.cost_usd.toFixed(3)}`);
  return parts.join(" · ");
}

function modelBanner(run) {
  const problem = run.meta && run.meta.model_problem;
  if (!problem) return null;
  return el("div", { class: "banner" },
    el("strong", {}, "No model used"),
    `${problem}. This is the free rules-only version: hooks are placeholders.`);
}

function digestList(run) {
  return storyList((run.stories || []).map((s) => storyCard(s, { foundAt: run.at })), "Quiet day: nothing worth a reel.");
}

function earlierRuns(digests) {
  // A forced re-run on the same day adds a run; the newest is shown first.
  return digests.slice(0, -1).reverse().map((run) => el("details", { class: "earlier" },
    el("summary", {}, `Earlier run at ${fmtTime(run.at)} (${plural(run.stories.length, "story", "stories")})`),
    digestList(run)));
}

function alertCards(day, today) {
  return (day.alerts || []).slice().reverse().map((a) => storyCard(a.story, {
    foundAt: a.at,
    alertLabel: `Breaking · ${day.date === today ? "" : fmtDay(day.date) + " · "}${fmtTime(a.at)}`,
  }));
}

// --- sections -----------------------------------------------------------------------

function renderProblems(status) {
  const box = $("problems");
  box.replaceChildren();
  const names = { digest: "daily digest", alert: "alerts check" };
  for (const [mode, p] of Object.entries((status && status.problems) || {})) {
    box.append(el("div", { class: "banner bad" },
      el("strong", {}, `The ${names[mode] || mode} failed (${fmtDay(p.at.slice(0, 10))}, ${fmtTime(p.at)})`),
      `${p.message}. Details are in the GitHub Actions log.`));
  }
}

function renderPastDay(info) {
  const body = el("div", { class: "day-body" });
  const counts = [info.has_digest ? plural(info.stories, "story", "stories") : "no digest",
    info.alerts ? plural(info.alerts, "alert") : null].filter(Boolean).join(" · ");
  const details = el("details", { class: "day" },
    el("summary", {}, el("span", {}, fmtDay(info.date)), el("span", { class: "count" }, counts)),
    body);
  let loaded = false;
  details.addEventListener("toggle", async () => {
    if (!details.open || loaded) return;
    body.replaceChildren(el("p", { class: "empty" }, "Loading…"));
    try {
      const day = await loadDay(info.date);
      loaded = true;
      const parts = [];
      if (day.alerts.length) parts.push(el("h4", {}, "Alerts"), storyList(alertCards(day, ""), ""));
      if (day.digests.length) {
        const latest = day.digests[day.digests.length - 1];
        parts.push(el("h4", {}, "Top stories"), modelBanner(latest), digestList(latest), ...earlierRuns(day.digests));
      }
      body.replaceChildren(...parts.filter(Boolean));
      applyFilter();
    } catch {
      body.replaceChildren(el("p", { class: "empty" }, "Couldn't load this day. Try again when you're online."));
    }
  });
  return details;
}

function showMorePast() {
  const next = pastDays.slice(pastShown, pastShown + PAST_PAGE);
  $("past").append(...next.map(renderPastDay));
  pastShown += next.length;
  $("more").hidden = pastShown >= pastDays.length;
}

async function render() {
  const [index, status] = await Promise.all([
    getJSON("data/index.json"),
    getJSON("data/status.json").catch(() => ({ problems: {} })),
  ]);
  const today = romeToday();
  const days = index.days || [];
  const topInfo = days.find((d) => d.has_digest);
  const topDate = topInfo ? topInfo.date : null;
  const hasToday = days.some((d) => d.date === today);

  const [todayFile, topFile] = await Promise.all([
    hasToday ? loadDay(today) : null,
    topDate && topDate !== today ? loadDay(topDate) : null,
  ]);
  const top = topDate === today ? todayFile : topFile;

  renderProblems(status);
  updatedAt = index.updated || null;
  showUpdated();

  // Alerts: today's, plus those from the day of the digest shown below if that isn't today.
  const alerts = [
    ...(todayFile ? alertCards(todayFile, today) : []),
    ...(topFile ? alertCards(topFile, today) : []),
  ];
  $("alerts").replaceChildren(storyList(alerts, "No breaking news today."));

  // Top 5
  if (!top) {
    $("today-title").textContent = "Today's top 5";
    $("today-meta").textContent = "";
    $("today").replaceChildren(el("p", { class: "empty" },
      "No digest yet. It arrives every morning around 06:15 (Rome time), or run the Daily digest workflow."));
  } else {
    const latest = top.digests[top.digests.length - 1];
    const isToday = top.date === today;
    $("today-title").textContent = isToday ? "Today's top 5" : `Latest top 5 · ${fmtDay(top.date)}`;
    $("today-meta").textContent = metaLine(latest, `${fmtDay(top.date)}, ${fmtTime(latest.at)}`) +
      (isToday ? "" : " · today's digest arrives around 06:15");
    $("today").replaceChildren(...[modelBanner(latest), digestList(latest), ...earlierRuns(top.digests)].filter(Boolean));
  }

  // Past days: everything not already shown above, collapsed
  pastDays = days.filter((d) => d.date !== today && d.date !== topDate);
  pastShown = 0;
  $("past").replaceChildren();
  if (!pastDays.length) $("past").append(el("p", { class: "empty" }, "Nothing yet. Older digests collect here."));
  showMorePast();
  applyFilter();
  lastLoad = Date.now();
}

async function refresh() {
  const btn = $("refresh");
  btn.classList.add("spinning");
  dayCache.clear();
  loadClaudeTemplate();
  try {
    await render();
  } catch (err) {
    console.error(err);
    $("problems").replaceChildren(el("div", { class: "banner bad" },
      el("strong", {}, "Couldn't load the digest"),
      "Check your connection and tap ↻ to try again."));
    if (!lastLoad) $("updated").textContent = "Offline";
  } finally {
    btn.classList.remove("spinning");
  }
}

$("refresh").addEventListener("click", refresh);
$("more").addEventListener("click", showMorePast);
for (const b of document.querySelectorAll(".filters button")) {
  b.addEventListener("click", () => setFilter(b.dataset.filter));
}
setInterval(showUpdated, 60 * 1000);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && Date.now() - lastLoad > STALE_MS) refresh();
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch((err) => console.warn("service worker:", err));
}

applyFilter();
refresh();
