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
let flagIds = 0;
let updatedAt = null;            // when new results last arrived (data/index.json "updated")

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

// --- one story ----------------------------------------------------------------

function storyCard(s, { rank, alertLabel } = {}) {
  const flags = Array.isArray(s.flags) ? s.flags : [];
  const flagsId = `flags-${++flagIds}`;
  const card = el("article", { class: alertLabel ? "story alert" : "story" });

  if (alertLabel) card.append(el("p", { class: "alert-time" }, alertLabel));

  card.append(el("div", { class: "story-head" },
    rank ? el("span", { class: "rank", "aria-label": `Story ${rank}` }, rank) : null,
    el("h3", {}, extLink(s.primary && s.primary.url, s.title))));

  const risk = ["low", "medium", "high"].includes(s.hype_risk) ? s.hype_risk : "medium";
  card.append(el("ul", { class: "tags" },
    flags.length ? el("li", {}, el("a", { class: "tag flags", href: `#${flagsId}` }, `⚠ ${plural(flags.length, "red flag")}`)) : null,
    el("li", { class: `tag risk-${risk}` }, `hype risk: ${risk}`),
    s.verification_label ? el("li", { class: "tag" }, s.verification_label) : null,
    ...(s.areas || []).slice(0, 2).map((a) => el("li", { class: "tag" }, a))));

  card.append(el("p", { class: "one-liner" }, s.one_liner));

  card.append(el("div", { class: "block" },
    el("p", { class: "label" }, "Why it matters"),
    el("p", {}, s.why_it_matters)));

  const isPaper = s.primary && s.primary.is_paper;
  const url = s.primary && s.primary.url;
  card.append(el("div", { class: "block source" },
    el("p", { class: "label" }, isPaper ? "Primary source" : "Source"),
    el("p", {},
      extLink(url, `${host(url) || "link"} ↗`),
      " ",
      el("span", { class: isPaper ? "kind" : "kind coverage" }, isPaper ? "" : "coverage only, no paper found"))));

  const copyBtn = el("button", { class: "copy", type: "button" }, "Copy hook");
  copyBtn.addEventListener("click", async () => {
    const ok = await copyText(s.hook || "");
    copyBtn.textContent = ok ? "Copied ✓" : "Copy failed";
    copyBtn.classList.toggle("done", ok);
    if (ok) toast("Hook copied");
    setTimeout(() => { copyBtn.textContent = "Copy hook"; copyBtn.classList.remove("done"); }, 1800);
  });
  card.append(el("div", { class: "block hook" },
    el("p", { class: "label" }, "Reel hook"),
    el("p", { class: "hook-line" }, s.hook),
    s.crazy_part ? el("p", { class: "crazy" }, el("strong", {}, "Here's the crazy part. "), s.crazy_part) : null,
    copyBtn));

  if (flags.length) {
    card.append(el("div", { class: "block redflags", id: flagsId },
      el("p", { class: "label" }, "⚠ Red flags: check before posting"),
      el("ul", {}, flags.map((f) => el("li", {}, f)))));
  } else {
    card.append(el("div", { class: "block noflags" }, "No automatic red flags. Still read the source before posting."));
  }

  const links = (s.links || []).filter((l) => safeUrl(l.url));
  if (links.length) {
    card.append(el("div", { class: "more-links" }, links.map((l) => extLink(l.url, `${l.label} ↗`))));
  }
  card.append(el("p", { class: "byline" },
    `${(s.sources || []).join(" + ")} · written by ${s.written_by === "rules" ? "rules (no model)" : s.written_by}`));
  return card;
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

function digestStories(run) {
  if (!run.stories || !run.stories.length) {
    return [el("p", { class: "empty" }, "Quiet day: nothing worth a reel.")];
  }
  return run.stories.map((s, i) => storyCard(s, { rank: i + 1 }));
}

function earlierRuns(digests) {
  // A forced re-run on the same day adds a run; the newest is shown first.
  return digests.slice(0, -1).reverse().map((run) => el("details", { class: "earlier" },
    el("summary", {}, `Earlier run at ${fmtTime(run.at)} (${plural(run.stories.length, "story", "stories")})`),
    digestStories(run)));
}

function alertCards(day, today) {
  return (day.alerts || []).slice().reverse().map((a) => storyCard(a.story, {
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
  const counts = [info.has_digest ? plural(info.stories, "story", "stories") : "no digest", info.alerts ? plural(info.alerts, "alert") : null]
    .filter(Boolean).join(" · ");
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
      if (day.alerts.length) parts.push(el("h4", {}, "Alerts"), ...alertCards(day, ""));
      if (day.digests.length) {
        const latest = day.digests[day.digests.length - 1];
        parts.push(el("h4", {}, "Top stories"), modelBanner(latest), ...digestStories(latest), ...earlierRuns(day.digests));
      }
      body.replaceChildren(...parts.filter(Boolean));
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
  $("alerts").replaceChildren(...(alerts.length ? alerts : [el("p", { class: "empty" }, "No breaking news today.")]));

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
    $("today").replaceChildren(...[modelBanner(latest), ...digestStories(latest), ...earlierRuns(top.digests)].filter(Boolean));
  }

  // Past days: everything not already shown above
  pastDays = days.filter((d) => d.date !== today && d.date !== topDate);
  pastShown = 0;
  $("past").replaceChildren();
  if (!pastDays.length) $("past").append(el("p", { class: "empty" }, "Nothing yet. Older digests collect here."));
  showMorePast();
  lastLoad = Date.now();
}

async function refresh() {
  const btn = $("refresh");
  btn.classList.add("spinning");
  dayCache.clear();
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
setInterval(showUpdated, 60 * 1000);
$("more").addEventListener("click", showMorePast);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && Date.now() - lastLoad > STALE_MS) refresh();
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch((err) => console.warn("service worker:", err));
}

refresh();
