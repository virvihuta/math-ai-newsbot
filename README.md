# Math & AI newsbot

Finds new math results and big AI news every day and shows them on a small website you can add
to your phone's home screen: a digest of the 5 best stories at about 06:15 (Rome time), with at
least 2 math and 2 AI stories when there are enough good ones, plus at most 2 breaking-news
alerts a day.

Each story is a compact card: a **Math** or **AI** tag (or both), a plain headline of about 10
words that says what the thing is, and a badge when it applies: **big**, **math related** (AI
news with a math angle) or **unverified**. Tap a card to open it:

- **one line** on what happened
- the **primary source** (the paper or the official post, not the coverage)
- **why it matters** to a math and AI audience
- a **reel hook** and a "Here's the crazy part." line, in the reel structure
- **red flags**: preprint, self-reported benchmarks, a famous problem claimed by one author, hype wording, no primary source found, a link that didn't load
- a **Copy hook** button
- a **Copy for Claude** button (alert cards have it too): it copies the story (headline, tag,
  date, summary, why it matters, sources, badges and red flags) together with a ready prompt.
  Paste it into a new Claude chat and Claude checks the story against its sources first, then
  writes a 30 to 45 second reel script in your structure, or tells you the story is too weak
  for a reel.

The page shows alerts at the top as red cards, then today's top 5, then past days (closed until
you tap them). The **All / Math / AI** buttons at the top filter every section, and the page
remembers your choice.

Runs free on GitHub Actions and GitHub Pages. The only cost is the Anthropic API, about $2.50 a month.

## How it works

```
arXiv (all math except math.GM, cs.AI, cs.LG) ─┐
Quanta Magazine ───────────────────────────────┤
Hacker News (Algolia API) ─────────────────────┤
r/math (best effort, usually blocked) ─────────┼─► skip already-sent ─► merge duplicates
AI lab blogs: Anthropic, OpenAI, Google        │      (an HN post about a paper or a lab post
  DeepMind, Meta AI, Mistral ──────────────────┤       becomes one story)
Hugging Face Daily Papers (20+ upvotes) ───────┘
        │
        ▼
Claude Haiku 5.5 reads ~2,000 titles, scores the promising ones (1-10) and tags each
Math or AI, "big", and "math related" (AI with a math angle: proofs, Lean, math benchmarks)
        │
        ▼
code ranks: score × area weight (analysis, number theory, combinatorics, logic,
linear algebra get ×1.25-1.3) + Hacker News points + Hugging Face upvotes + Quanta coverage
+ number of sources + a bonus for math-related AI. AI-only stories under 7/10 are dropped,
so small product updates and minor papers never reach the digest.
        │
        ▼
find the primary source behind news links ─► rule-based red flags
        │
        ▼
Claude Sonnet 5.5 ranks up to 8 and writes each one up, with a ~10-word headline
(it refers to stories and links by number only, so it can't invent a URL)
        │
        ▼
code keeps the best 5, with at least 2 Math and 2 AI when the ranking has them
        │
        ▼
check every primary link loads
        │
        ▼
save to data/days/<date>.json ─► commit ─► redeploy the site on GitHub Pages
```

If the model is unavailable (no key, API down, credit ran out), the bot still saves a plain
version built from the source text and the rules, and the page says so above the stories.

**Alerts** run every 30 minutes but cost nothing on most runs. Only a story with 250+ points on
Hacker News (or climbing 60+ points an hour), a new Quanta article, or a lab blog post from the
last 3 hours gets scored by the model. It must score 8+/10 (Quanta: 9+), and a lab post must
also be marked "big" (a major model release or result). Meta AI is digest-only, because reading
its blog takes several page loads. Same cap and quiet hours: at most 2 a day, none from 23:00
to 07:00; the digest catches those.

## Setup (about 10 minutes)

The repo must stay **public**: that gives unlimited Actions minutes and free GitHub Pages.
It also means the site and everything in `data/` are public. They hold only the stories and
hooks, never the API key.

1. **Turn on GitHub Pages.** In the repo: *Settings → Pages → Build and deployment → Source*,
   choose **GitHub Actions**. Nothing else to fill in.

2. **Create an Anthropic API key** at [platform.claude.com](https://platform.claude.com) →
   *API keys*. While you're there, set a monthly spend limit (e.g. $5) under *Limits*, so a bug
   can never cost more than that.

3. **Add it as the one secret.** *Settings → Secrets and variables → Actions → New repository
   secret*, name `ANTHROPIC_API_KEY`. It never appears in the code, the logs or the site.

4. **Run it once.** *Actions → Daily digest → Run workflow*, tick **force**, run. After 2–3
   minutes the *website* job shows the link to your site:
   `https://<your-username>.github.io/math-ai-newsbot/`. After that it runs by itself.

5. **Put it on your phone.** Open the link in Safari (iPhone) or Chrome (Android), then
   *Share → Add to Home Screen* (Chrome: *⋮ → Add to Home screen*). It opens full screen
   like an app, refreshes when you come back to it, and shows the last digest it loaded when
   you're offline.

If the "Save the results" step fails with a permission error, go to *Settings → Actions →
General → Workflow permissions* and choose **Read and write permissions**.

## Where the results are

- `data/days/2026-12-22.json`: everything from one day (Rome time): the digest and any alerts.
  A forced re-run on the same day is added, not overwritten. Kept forever; about 20 KB a day.
- `data/index.json`: the list of days, for the page.
- `data/status.json`: the last crash of each workflow, if any; the next good run clears it.
- `state/state.json`: story ids already shown, so nothing repeats (pruned after 21 days).

The workflows commit these, then redeploy the site. An alerts check that finds nothing
commits and deploys nothing. The page code lives in [`site/`](site/); a change there, or
to the prompt in [`prompts/`](prompts/), redeploys by itself through the *Website* workflow.

## When something breaks

- A crash shows as a red banner at the top of the site, and GitHub emails you about the failed run.
- One source failing doesn't stop the digest; the line under "Today's top 5" says which source
  was unavailable.
- If the site doesn't update, check the *Actions* tab.

## Run it on your laptop

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m newsbot digest --dry-run --force            # print the digest, save nothing
.venv/bin/python -m newsbot digest --dry-run --force --no-llm   # the free rules-only version
.venv/bin/pytest -q                                              # offline tests
```

For the model version locally, set `ANTHROPIC_API_KEY` in your shell first.
`--dry-run` never writes to `data/` or `state/`.

To look at the site locally, build it the way the workflow does and serve it:

```bash
rm -rf _site && mkdir _site && cp -R site/. _site/ && cp -R data _site/data
python3 -m http.server -d _site 8000    # then open http://localhost:8000
```

## Tuning

Everything lives in [`newsbot/config.py`](newsbot/config.py): area weights, alert thresholds,
quiet hours, how many stories, and the models. The writing rules and hook style are in
[`newsbot/prompts.py`](newsbot/prompts.py).

### The Copy for Claude prompt

The instructions the **Copy for Claude** button copies are in
[`prompts/copy_for_claude.txt`](prompts/copy_for_claude.txt), a plain text file. Edit it on
GitHub (open the file, click the pencil, commit) or on your laptop and push. The site picks up
the new text in about a minute; tap ↻ if your phone still copies the old one.

- `{{story}}` is where the story's details go. Move it anywhere; if you delete it, the story
  goes at the top.
- Lines starting with `#` are notes for you and are left out of the copy.

## Cost

At November 2026 prices, a digest costs about $0.005 for Haiku plus about $0.07 for Sonnet;
alerts cost nearly nothing. Each run prints its token use and an estimated cost in the Actions
log, and the site shows each digest's cost under its heading.

## Known limits (v1)

- **GitHub can start scheduled runs late or skip them** when it's busy, sometimes by hours.
  The digest gets eight tries each morning (every 30 minutes from 06:17 Rome time) and runs
  on the first one that starts, so it usually still arrives early. The time at the top of the
  page shows when it last changed. Alerts can still arrive late or be missed; fixing that
  needs an outside scheduler, which would mean another account.
- **r/math** answers with 404 or 429 to automated readers right now. The bot tries every
  morning and skips it quietly.
- **Anthropic and Meta AI have no feed.** The bot reads Anthropic's sitemap and Meta's blog
  page instead, so a redesign of either site can break them; the run then lists them as
  unavailable and carries on. Anthropic's model launch pages carry no date at all, so the bot
  remembers when it first saw each Anthropic page (in `state/state.json`) and treats a page as
  new for 36 hours after that.
- Coming next: Mastodon and Bluesky accounts as the free stand-in for X.
