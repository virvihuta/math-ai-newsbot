"use strict";

// Builds the text the "Copy for Claude" button copies: the story's details, put into the
// prompt from prompts/copy_for_claude.txt. Kept apart from app.js so the tests can run it in Node.

(function (root) {
  const TZ = "Europe/Rome";

  function fmtDate(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: TZ });
  }

  function isWebUrl(u) {
    try {
      const p = new URL(u).protocol;
      return p === "https:" || p === "http:";
    } catch {
      return false;
    }
  }

  // opts: topics (["math", "ai"]), badges, foundAt (when the bot found it, for older stories)
  function storyBlock(s, opts = {}) {
    const topics = opts.topics || s.topics || [];
    const badges = opts.badges || s.badges || [];
    const flags = Array.isArray(s.flags) ? s.flags : [];
    const primary = s.primary || {};
    const links = (s.links || []).filter((l) => isWebUrl(l.url));

    const published = s.published && fmtDate(s.published);
    const found = opts.foundAt && fmtDate(opts.foundAt);
    const when = published || (found ? `not recorded (my bot found it on ${found})` : "not recorded");

    const lines = ["THE STORY"];
    lines.push(`Headline: ${s.headline || s.title || ""}`);
    lines.push(`Tag: ${topics.map((t) => (t === "ai" ? "AI" : "Math")).join(" + ") || "Math"}`);
    lines.push(`Published: ${when}`);
    if (s.title && s.title !== s.headline) lines.push(`Original title: ${s.title}`);
    if (s.one_liner) lines.push(`What happened: ${s.one_liner}`);
    if (s.why_it_matters) lines.push(`Why it matters: ${s.why_it_matters}`);
    if (isWebUrl(primary.url)) {
      lines.push(`Primary source: ${primary.url}${primary.is_paper ? "" : " (news coverage, no paper found)"}`);
    } else {
      lines.push("Primary source: none found");
    }
    if (links.length) {
      lines.push("Other sources:", ...links.map((l) => `- ${l.label}: ${l.url}`));
    } else {
      lines.push("Other sources: none");
    }
    lines.push(`Badges: ${badges.length ? badges.join(", ") : "none"}`);
    if (flags.length) {
      lines.push("Red flags:", ...flags.map((f) => `- ${f}`));
    } else {
      lines.push("Red flags: none found automatically");
    }
    const rating = [s.verification_label, s.hype_risk ? `hype risk ${s.hype_risk}` : null].filter(Boolean);
    if (rating.length) lines.push(`Bot's rating: ${rating.join(", ")}`);
    return lines.join("\n");
  }

  // Drops the # note lines and extra blank lines from the prompt file.
  function cleanTemplate(text) {
    return String(text || "")
      .replace(/\r\n?/g, "\n")
      .split("\n")
      .filter((line) => !line.trimStart().startsWith("#"))
      .join("\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  function claudePrompt(template, s, opts) {
    const story = storyBlock(s, opts);
    const t = cleanTemplate(template);
    if (!t) return story;
    // A function as the replacement, so "$&" and similar in story text stay as they are.
    return t.includes("{{story}}") ? t.replace("{{story}}", () => story) : `${story}\n\n${t}`;
  }

  const api = { storyBlock, cleanTemplate, claudePrompt };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.CopyForClaude = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
